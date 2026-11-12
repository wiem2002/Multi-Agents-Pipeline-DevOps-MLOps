"""Catalogue de runners : GitHub-hosted (prix fixes) + VMs Azure auto-hébergées (Azure Retail Prices API, avec cache).

GitHub : docs.github.com > "Actions runner pricing" (tarifs depuis le 1er janv. 2026) - À VÉRIFIER avant publication.
Azure  : https://prices.azure.com/api/retail/prices (publique, sans clé).
Auto-hébergé : coût par minute OCCUPÉE = prix_horaire / 60 / utilisation (+ frais éventuels). Une VM coûte aussi quand elle est inactive,
d'où le paramètre `utilization` (0.5 = la VM travaille la moitié du temps)."""
from __future__ import annotations
import json, time, warnings
from dataclasses import dataclass
from pathlib import Path
import httpx


@dataclass(frozen=True)
class Runner:
    name: str
    os: str
    arch: str
    cores: int
    ram_gb: int
    price_per_min: float          # par minute facturée (GitHub) ou par minute OCCUPÉE (auto-hébergé)
    hosting: str = "github"       # github | azure
    rounding: str = "minute"      # minute (GitHub) | second (cloud)
    interruptible: bool = False   # VM Spot


GITHUB_CATALOG: dict[str, Runner] = {r.name: r for r in [
    Runner("linux_1_core",      "linux", "x64",   1,  4, 0.002),
    Runner("linux_2_core",      "linux", "x64",   2,  7, 0.006),   # ubuntu-latest (défaut)
    Runner("linux_4_core",      "linux", "x64",   4, 16, 0.012),
    Runner("linux_8_core",      "linux", "x64",   8, 32, 0.022),
    Runner("linux_16_core",     "linux", "x64",  16, 64, 0.042),
    Runner("linux_32_core",     "linux", "x64",  32, 128, 0.082),
    Runner("linux_2_core_arm",  "linux", "arm64", 2,  8, 0.005),
    Runner("linux_4_core_arm",  "linux", "arm64", 4, 16, 0.008),
    Runner("linux_8_core_arm",  "linux", "arm64", 8, 32, 0.014),
    Runner("linux_16_core_arm", "linux", "arm64", 16, 64, 0.026),
    Runner("linux_32_core_arm", "linux", "arm64", 32, 128, 0.050),
    Runner("windows_2_core",    "windows", "x64", 2,  7, 0.012),   # windows-latest ($0.012/min)
    Runner("windows_4_core",    "windows", "x64", 4, 16, 0.024),
    Runner("windows_8_core",    "windows", "x64", 8, 32, 0.044),
    Runner("macos_3_core",      "macos", "x64",   3, 14, 0.064),   # macos-13 ($0.064/min)
    Runner("macos_4_core_arm",  "macos", "arm64", 4, 14, 0.064),   # macos-latest M1/M2 ($0.064/min)
]}
CATALOG = GITHUB_CATALOG          # compatibilité
try:
    from assumptions import get_assumption_value
    DEFAULT_RUNNER = str(get_assumption_value("m2_finops", "default_runner", "linux_2_core"))
except Exception:
    DEFAULT_RUNNER = "linux_2_core"

# SKUs Azure candidats pour des runners CI (vCPU, RAM Go) : usage général (D) et calcul (F)
AZURE_SKUS = {"Standard_D2s_v5": (2, 8), "Standard_D4s_v5": (4, 16), "Standard_D8s_v5": (8, 32),
              "Standard_F2s_v2": (2, 4), "Standard_F4s_v2": (4, 8), "Standard_F8s_v2": (8, 16)}
AZURE_URL = "https://prices.azure.com/api/retail/prices"


_PKG_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_PRICING_CACHE = _PKG_DIR / "data" / "cache" / "pricing_azure.json"


def _azure_query(sku: str, region: str) -> list[dict]:
    flt = (f"serviceName eq 'Virtual Machines' and armRegionName eq '{region}' "
           f"and priceType eq 'Consumption' and armSkuName eq '{sku}'")
    items, url, params = [], AZURE_URL, {"$filter": flt, "currencyCode": "USD"}
    while url:
        r = httpx.get(url, params=params, timeout=2.0)
        r.raise_for_status()
        data = r.json()
        items += data.get("Items", [])
        url, params = data.get("NextPageLink"), None       # NextPageLink contient déjà les paramètres
    return items


def fetch_azure_hourly(region: str, ttl_h: float = 24, cache: str = "data/cache/pricing_azure.json") -> dict:
    """{ 'Standard_D2s_v5|ondemand': prix/h, '...|spot': prix/h } - lit le cache s'il est récent."""
    path = Path(cache)
    if not path.exists() and DEFAULT_PRICING_CACHE.exists():
        path = DEFAULT_PRICING_CACHE
    if path.exists():
        try:
            c = json.loads(path.read_text(encoding="utf-8"))
            if c.get("region") == region and time.time() - c.get("fetched_at", 0) < ttl_h * 3600 * 30: # 30 jours de grâce offline
                return c.get("prices", {})
        except Exception:
            pass
    prices: dict[str, float] = {}
    for sku in AZURE_SKUS:
        for it in _azure_query(sku, region):
            text = f"{it.get('productName','')} {it.get('skuName','')} {it.get('meterName','')}"
            if "Windows" in text or "Low Priority" in text or it.get("unitOfMeasure") != "1 Hour":
                continue
            key = f"{sku}|{'spot' if 'Spot' in it.get('meterName','') else 'ondemand'}"
            p = float(it["retailPrice"])
            if p > 0:
                prices[key] = min(p, prices.get(key, p))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"region": region, "fetched_at": time.time(), "prices": prices}, indent=1))
    return prices


def load_catalog(cfg: dict) -> dict[str, Runner]:
    cat = dict(GITHUB_CATALOG)
    if "azure" in cfg.get("providers", []):
        try:
            prices = fetch_azure_hourly(cfg["azure_region"], cfg["price_cache_ttl_h"])
        except Exception as e:                                   # pas de réseau : on garde GitHub seul
            warnings.warn(f"Prix Azure indisponibles ({e}) : catalogue GitHub uniquement.")
            prices = {}
        for key, hourly in prices.items():
            sku, kind = key.split("|")
            spot = kind == "spot"
            if spot and not cfg.get("include_spot", True):
                continue
            cores, ram = AZURE_SKUS[sku]
            per_min = hourly / 60 / cfg["utilization"] + cfg["self_hosted_fee_per_min"]
            name = f"azure_{sku.replace('Standard_', '').lower()}{'_spot' if spot else ''}"
            cat[name] = Runner(name, "linux", "x64", cores, ram, per_min, "azure", "second", spot)
    return cat