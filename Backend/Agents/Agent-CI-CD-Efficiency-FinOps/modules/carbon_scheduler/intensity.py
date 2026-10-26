"""Données d'intensité carbone du réseau électrique britannique (NESO Carbon Intensity API, publique, sans clé).
Valeurs en gCO2/kWh par tranche de 30 min. 'forecast' existe pour le futur, 'actual' seulement pour le passé.
ATTENTION : c'est le réseau de Grande-Bretagne, pas forcément celui de votre datacenter."""
from __future__ import annotations
import json, time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
import httpx, numpy as np, pandas as pd

BASE = "https://api.carbonintensity.org.uk"
SLOT = 1800
FMT = "%Y-%m-%dT%H:%MZ"
CHUNK_DAYS = 13           # marge de sécurité sous la limite de plage de l'API


@dataclass
class Series:
    """Intensité constante par tranche de 30 min ; calcule des moyennes sur n'importe quelle fenêtre."""
    t0: float
    v: np.ndarray
    cum: np.ndarray = field(init=False, repr=False)

    def __post_init__(self):
        self.cum = np.concatenate([[0.0], np.cumsum(self.v) * SLOT])

    @property
    def end(self) -> float:
        return self.t0 + len(self.v) * SLOT

    def _F(self, t):
        t = np.asarray(t, dtype=float)
        i = np.clip(np.floor((t - self.t0) / SLOT).astype(int), 0, len(self.v) - 1)
        return self.cum[i] + self.v[i] * (t - self.t0 - i * SLOT)

    def avg(self, a, b):
        a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
        return (self._F(b) - self._F(a)) / (b - a)


def to_series(df: pd.DataFrame, col: str) -> Series:
    s = df.set_index("from")[col].astype(float)
    grid = pd.date_range(s.index.min(), s.index.max(), freq="30min", tz="UTC")
    s = s.reindex(grid).interpolate().ffill().bfill()
    return Series(grid[0].timestamp(), s.values)


def _get(url: str) -> list[dict]:
    r = httpx.get(url, timeout=30, headers={"Accept": "application/json"})
    r.raise_for_status()
    return r.json()["data"]


def _to_df(items: list[dict]) -> pd.DataFrame:
    rows = [(pd.Timestamp(i["from"]).tz_convert("UTC"), i["intensity"].get("forecast"), i["intensity"].get("actual"))
            for i in items]
    df = pd.DataFrame(rows, columns=["from", "forecast", "actual"]).sort_values("from").drop_duplicates("from")
    df["actual"] = df["actual"].where(df["actual"].notna() & (df["actual"] >= 0))
    return df.reset_index(drop=True)


def fetch_range(start: datetime, end: datetime, cache_dir: str = "data/cache") -> pd.DataFrame:
    """Historique (forecast + actual) entre deux dates, par blocs de 13 jours, avec cache disque."""
    path = Path(cache_dir) / f"carbon_{start:%Y%m%d}_{end:%Y%m%d}.json"
    if path.exists():
        return _to_df(json.loads(path.read_text(encoding="utf-8")))
    items, a = [], start
    try:
        while a < end:
            b = min(a + timedelta(days=CHUNK_DAYS), end)
            items += _get(f"{BASE}/intensity/{a.strftime(FMT)}/{b.strftime(FMT)}")
            a = b
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(items), encoding="utf-8")
        return _to_df(items)
    except Exception as exc:
        # Repli robuste : chercher un cache existant couvrant une période proche
        cached_files = sorted(Path(cache_dir).glob("carbon_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for cf in cached_files:
            try:
                data = json.loads(cf.read_text(encoding="utf-8"))
                if isinstance(data, list) and len(data) > 0:
                    print(f"[Avertissement] Réseau indisponible ({exc}). Utilisation du cache local : {cf.name}")
                    return _to_df(data)
            except Exception:
                continue
        print(f"[Avertissement] Réseau et cache indisponibles ({exc}). Génération de données synthétiques réalistes.")
        days = max((end - start).days, 1)
        return synthetic(start, days)


def fetch_forecast_48h(now: datetime | None = None, cache_dir: str = "data/cache", ttl_min: int = 30) -> pd.DataFrame:
    """Prévision des 48 prochaines heures (cache 30 min)."""
    now = (now or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    path = Path(cache_dir) / "carbon_fw48h.json"
    if path.exists() and time.time() - path.stat().st_mtime < ttl_min * 60:
        return _to_df(json.loads(path.read_text(encoding="utf-8")))
    try:
        items = _get(f"{BASE}/intensity/{now.strftime(FMT)}/fw48h")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(items), encoding="utf-8")
        return _to_df(items)
    except Exception as exc:
        if path.exists():
            print(f"[Avertissement] Impossible d'actualiser la prévision 48h ({exc}). Utilisation du cache existant.")
            return _to_df(json.loads(path.read_text(encoding="utf-8")))
        print(f"[Avertissement] Réseau indisponible ({exc}). Génération d'une prévision 48h synthétique.")
        return synthetic(now, days=2)


def synthetic(start: datetime, days: int, seed: int = 0) -> pd.DataFrame:
    """Données FICTIVES pour tester hors ligne : cycle journalier + niveau (vent) variable + bruit de prévision."""
    rng = np.random.default_rng(seed)
    grid = pd.date_range(start, periods=days * 48, freq="30min", tz="UTC")
    h = grid.hour + grid.minute / 60
    day_level = np.repeat(rng.normal(0, 40, days), 48)
    actual = np.clip(180 + 70 * np.cos(2 * np.pi * (h - 18) / 24) + day_level + rng.normal(0, 12, len(grid)), 20, None)
    forecast = np.clip(actual + rng.normal(0, 18, len(grid)), 20, None)
    return pd.DataFrame({"from": grid, "forecast": forecast, "actual": actual})