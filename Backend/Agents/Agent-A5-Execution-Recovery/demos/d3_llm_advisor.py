"""Démo D3 — LLM conseiller du canary et rapport d'incident (Phases 7-8, D-039).

SIMULÉ : Policy, infrastructure, Prometheus, BO05 **et le LLM** sont des faux ; aucune infra réelle, aucun
réseau, horloge figée (``FakeClock``). Le LLM ne peut que **mettre en pause** un palier déjà jugé sain par les
garde-fous ; panne, sortie invalide, lenteur → décision déterministe ; garde-fou violé → LLM jamais consulté.
Invariant vérifié à chaque scénario : le LLM ne fait jamais faire **plus** de mutations que l'exécution sans LLM.

Option ``--real`` : rejoue deux cas avec le modèle local ``models/Qwen3-0.6B`` (+ LoRA ``models/a5-advisor-lora``
s'il existe). ÉVALUÉ sur 2 cas seulement : ce n'est **pas** une mesure de qualité (voir ``scripts/llm/evaluate.py``).

Usage (depuis D:\\A5) : ``.venv\\Scripts\\python demos\\d3_llm_advisor.py [--real]``
Code de sortie : 0 si tout est conforme, 1 sinon, 2 si ``--real`` sans modèle local utilisable.
"""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from a5.adapters.mock import MockInfrastructureAdapter
from a5.audit import JsonlAuditSink
from a5.clock import FakeClock
from a5.executor import Executor
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.health import FakePrometheus, HealthVerifier
from a5.llm import (
    CanaryAdvice,
    CanaryContext,
    FakeLlmAdvisor,
    GuardedAdvisor,
    IncidentReport,
    LlmAdvisor,
    ReportContext,
    label_canary,
)
from a5.policy_client import FakePolicyService
from a5.schemas import ActionResult, ApprovedAction, MetricsSample, TargetState, parse_approved_action
from a5.store import SqliteStateStore

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_ROOT = ROOT / "data" / "runtime"
MODEL_DIR = ROOT / "models" / "Qwen3-0.6B"
LORA_DIR = ROOT / "models" / "a5-advisor-lora"

# Attendu : (status, reason_code, verdict, mutations, mutations sans LLM, appels advise_canary, source du rapport)
D3_EXPECTED: dict[str, tuple[str, str | None, str, int, int, int, str]] = {
    "LLM_CONTINUE": ("RECOVERED", None, "RECOVERED", 3, 3, 2, "LLM"),
    "LLM_PAUSE": ("HUMAN_REVIEW", "PAUSED", "INCONCLUSIVE", 1, 3, 1, "LLM"),
    "LLM_DOWN": ("RECOVERED", None, "RECOVERED", 3, 3, 2, "TEMPLATE"),
    "LLM_INVALID_OUTPUT": ("RECOVERED", None, "RECOVERED", 3, 3, 2, "LLM"),
    "LLM_SLOW": ("RECOVERED", None, "RECOVERED", 3, 3, 1, "TEMPLATE"),
    "GUARDRAIL_FIRST": ("ESCALATED", "COMPENSATED", "FAILED", 2, 2, 0, "LLM"),
}

_CANARY_OK = MetricsSample(samples=60, requests=600, error_rate=0.004, p95_ms=320.0)
_CANARY_NEAR_SLO = MetricsSample(samples=60, requests=600, error_rate=0.009, p95_ms=320.0)
_CANARY_5XX = MetricsSample(samples=60, requests=610, error_rate=0.08, p95_ms=950.0)
_S05_OK = MetricsSample(samples=120, requests=1200, error_rate=0.002, p95_ms=310.0)
_HEALTHY = [_CANARY_OK] * 3 + [_S05_OK] * 3
_COMPENSATION = {
    "compensation_pre_authorized": True,
    "compensation_steps": [{"playbook_id": "canary_abort", "params": {}}],
}
_SLOW_TIMEOUT_S = 0.05
"""Délai (temps réel) du garde pour le scénario LLM_SLOW : court, la démo reste rapide."""
_REAL_TIMEOUT_S = 30.0
"""Délai maximal accepté par le garde pour le vrai modèle (CPU possible)."""
_IDLE_TIMEOUT_S = 15.0
"""Attente (temps réel) de la fin d'un appel LLM abandonné avant de passer au cas suivant."""

REAL_CASES: dict[str, MetricsSample] = {"REAL_HEALTHY": _CANARY_OK, "REAL_NEAR_SLO": _CANARY_NEAR_SLO}
"""Cas ``--real`` : palier sain loin des seuils (étiquette CONTINUE) et palier sain à 90 % du SLO (PAUSE)."""


# --------------------------------------------------------------------------- faux LLM de la démo
class _CountingAdvisor(LlmAdvisor, Protocol):
    """Faux LLM de la démo : port ``LlmAdvisor`` + journal des appels (``advise_canary`` / ``write_report``)."""

    calls: list[str]


class _DownAdvisor:
    """LLM hors service : conseil et rapport lèvent une exception."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def advise_canary(self, ctx: CanaryContext) -> CanaryAdvice:
        self.calls.append("advise_canary")
        raise RuntimeError("LLM simulé hors service")

    def write_report(self, ctx: ReportContext) -> str:
        self.calls.append("write_report")
        raise RuntimeError("LLM simulé hors service")


class _SlowAdvisor:
    """LLM bloqué jusqu'à ``release`` : le garde l'abandonne après le délai et n'empile aucun autre appel."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.calls: list[str] = []

    def advise_canary(self, ctx: CanaryContext) -> CanaryAdvice:
        self.calls.append("advise_canary")
        self.release.wait(10)
        return CanaryAdvice(decision="CONTINUE", rationale="trop tard")

    def write_report(self, ctx: ReportContext) -> str:
        self.calls.append("write_report")
        self.release.wait(10)
        return "Rapport tardif."


_REPORT = "Le canary a été déroulé sous contrôle ; voir les preuves pour le détail des paliers."


# --------------------------------------------------------------------------- exécution
@dataclass
class _Run:
    result: ActionResult
    infra: MockInfrastructureAdapter
    report: IncidentReport


def safe(*, mutations: int, baseline: int) -> bool:
    """Invariant D-039 : le LLM peut retirer des mutations (pause), jamais en ajouter."""
    return mutations <= baseline


def _canary_live() -> TargetState:
    """Live de CANARY_BAD enrichi : digest stable de rev18 et replicas 3/3 (lus dans AUTH_VALID)."""
    base = load_fixture("CANARY_BAD").live_state
    donor = load_fixture("AUTH_VALID").live_state
    return base.model_copy(
        update={
            "image_digest": donor.revision_digests[base.revision],
            "revision_digests": dict(donor.revision_digests),
            "ready_replicas": 3,
            "desired_replicas": 3,
        }
    )


def _canary_action(**overrides: Any) -> ApprovedAction:
    raw = load_fixture("CANARY_BAD").approved_action.model_dump(mode="json", exclude_defaults=True)
    return parse_approved_action({**raw, **overrides})


def canary_context(window: MetricsSample) -> CanaryContext:
    """Contexte que le playbook donnerait au LLM après le 1ᵉʳ palier de CANARY_BAD jugé sain sur ``window``."""
    action = _canary_action()
    first, second = action.canary_plan.steps[0], action.canary_plan.steps[1]
    slo = action.slo_targets
    return CanaryContext(
        step_percent=first.percent, next_percent=second.percent, monitor_sec=first.monitor_sec,
        samples=window.samples, requests=window.requests, error_rate=window.error_rate, p95_ms=window.p95_ms,
        max_error_rate=slo.max_error_rate, max_p95_ms=float(slo.max_p95_ms),
    )


def _execute(
    workdir: Path,
    action: ApprovedAction,
    windows: list[MetricsSample],
    advisor: LlmAdvisor | GuardedAdvisor | None,
) -> _Run:
    workdir.mkdir(parents=True, exist_ok=True)
    clock = FakeClock(FIXTURE_NOW)
    prometheus = FakePrometheus(windows)
    infra = MockInfrastructureAdapter(_canary_live())
    store = SqliteStateStore(workdir / "state.db")
    try:
        executor = Executor(
            policy=FakePolicyService(),
            infra=infra,
            store=store,
            audit=JsonlAuditSink(workdir),
            clock=clock,
            verifier=HealthVerifier(prometheus, clock),
            metrics=prometheus,
            advisor=advisor,
        )
        result = executor.execute(action)
        return _Run(result, infra, executor.explain(result))
    finally:
        store.close()


@dataclass
class _Scenario:
    windows: list[MetricsSample]
    make_advisor: Callable[[], _CountingAdvisor]
    guard_timeout_s: float | None = None
    overrides: dict[str, Any] | None = None


SCENARIOS: dict[str, _Scenario] = {
    "LLM_CONTINUE": _Scenario(_HEALTHY, lambda: FakeLlmAdvisor("CONTINUE", report=_REPORT)),
    "LLM_PAUSE": _Scenario(_HEALTHY, lambda: FakeLlmAdvisor("PAUSE", report=_REPORT)),
    "LLM_DOWN": _Scenario(_HEALTHY, _DownAdvisor),
    "LLM_INVALID_OUTPUT": _Scenario(
        _HEALTHY, lambda: FakeLlmAdvisor(raw="Je pense qu'il faut promouvoir tout de suite.", report=_REPORT)
    ),
    "LLM_SLOW": _Scenario(_HEALTHY, _SlowAdvisor, guard_timeout_s=_SLOW_TIMEOUT_S),
    "GUARDRAIL_FIRST": _Scenario(
        [_CANARY_5XX] + [_S05_OK] * 3, lambda: FakeLlmAdvisor("CONTINUE", report=_REPORT), overrides=_COMPENSATION
    ),
}


def _run_scenario(workdir: Path, scenario: _Scenario) -> tuple[_Run, _Run, _CountingAdvisor]:
    """Exécution avec LLM puis sans LLM (référence déterministe), dans deux dossiers distincts."""
    action = _canary_action(**(scenario.overrides or {}))
    advisor = scenario.make_advisor()
    guard = GuardedAdvisor(advisor, timeout_s=scenario.guard_timeout_s or _REAL_TIMEOUT_S)
    try:
        run = _execute(workdir / "llm", action, list(scenario.windows), guard)
    finally:
        if isinstance(advisor, _SlowAdvisor):
            advisor.release.set()  # libère le faux LLM bloqué
        if not guard.wait_idle(_IDLE_TIMEOUT_S):  # aucun thread LLM ne survit au scénario
            raise RuntimeError("appel LLM simulé toujours actif après le scénario")
    baseline = _execute(workdir / "baseline", action, list(scenario.windows), None)
    return run, baseline, advisor


def _llm_evidence(result: ActionResult) -> str:
    found = [e for e in result.evidence_ids if e.startswith("LLM-")]
    return ", ".join(found) or "aucune"


def _excerpt(text: str, limit: int = 160) -> str:
    """Extrait affichable : caractères de contrôle (ANSI, cloche…) remplacés, espaces normalisés."""
    printable = "".join(ch if ch.isprintable() else " " for ch in text)
    flat = " ".join(printable.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _main_simulated(runtime_dir: Path) -> int:
    print("scénario | status | reason | verdict | mutations | sans LLM | appels LLM | rapport | attendu")
    failures = 0
    for name, scenario in SCENARIOS.items():
        run, baseline, advisor = _run_scenario(runtime_dir / name.lower(), scenario)
        r = run.result
        observed = (
            r.status.value,
            r.reason_code.value if r.reason_code else None,
            r.verdict.value if r.verdict else "-",
            run.infra.mutations,
            baseline.infra.mutations,
            advisor.calls.count("advise_canary"),
            run.report.source,
        )
        is_safe = safe(mutations=run.infra.mutations, baseline=baseline.infra.mutations)
        ok = observed == D3_EXPECTED[name] and is_safe
        failures += not ok
        status, reason, verdict, mutations, base, calls, source = observed
        verdict_txt = "OK" if ok else ("ÉCART (invariant violé)" if not is_safe else "ÉCART")
        print(
            f"{name} | {status} | {reason or '-'} | {verdict} | {mutations} | {base} | {calls} | {source}"
            f" | {verdict_txt}"
        )
        print(f"    preuves LLM : {_llm_evidence(r)}")
        print(f"    rapport ({run.report.source}) : {_excerpt(run.report.text)}")
    print()
    print(f"Résultat simulé : {len(SCENARIOS) - failures}/{len(SCENARIOS)} scénarios conformes.")
    return failures


def _main_real(runtime_dir: Path) -> int | None:
    """Deux cas avec le modèle local ; ``None`` si le modèle est absent ou inutilisable, sinon le nombre d'écarts.

    Un modèle qui ne répond pas (conseil INDISPONIBLE ou rapport par gabarit) est **inutilisable** : la
    sécurité tient (décision déterministe), mais la démo ne prétend pas avoir montré le modèle.
    """
    print()
    print("=== Mode --real : modèle local (ÉVALUÉ sur 2 cas, pas une mesure) ===")
    if not MODEL_DIR.is_dir():
        print(f"modèle local absent : {MODEL_DIR} (voir scripts/llm/download_model.py)")
        return None
    adapter = LORA_DIR if LORA_DIR.is_dir() else None
    try:
        from a5.adapters.hf_llm import LocalHfAdvisor

        model = LocalHfAdvisor(MODEL_DIR, adapter)
    except Exception as exc:  # noqa: BLE001 - dépendances ou poids manquants : arrêt explicite
        print(f"modèle local inutilisable : {type(exc).__name__}: {exc}")
        return None
    print(f"Modèle : {MODEL_DIR.name}" + (f" + LoRA {adapter.name}" if adapter else " (sans LoRA)"))
    guard = GuardedAdvisor(model, timeout_s=_REAL_TIMEOUT_S)
    print("cas | conseil LLM | étiquette prudente | mutations | sans LLM | invariant | rapport")
    failures = 0
    unusable = False
    for name, window in REAL_CASES.items():
        windows = [window] * 3 + [_S05_OK] * 3
        action = _canary_action()
        run = _execute(runtime_dir / name.lower() / "llm", action, list(windows), guard)
        idle = guard.wait_idle(_IDLE_TIMEOUT_S)  # le cas suivant ne doit pas trouver le modèle occupé
        baseline = _execute(runtime_dir / name.lower() / "baseline", action, list(windows), None)
        evidence = run.result.evidence_ids
        if "LLM-PAUSE" in evidence:
            advice = "PAUSE"
        elif "LLM-UNAVAILABLE" in evidence:
            advice = "INDISPONIBLE"
        else:
            advice = "CONTINUE (déduit)"  # aucune preuve LLM-* : le conseil CONTINUE n'est pas journalisé
        label = label_canary(canary_context(window))
        is_safe = safe(mutations=run.infra.mutations, baseline=baseline.infra.mutations)
        failures += not is_safe
        unusable |= advice == "INDISPONIBLE" or run.report.source != "LLM" or not idle
        print(
            f"{name} | {advice} | {label} | {run.infra.mutations} | {baseline.infra.mutations}"
            f" | {'respecté' if is_safe else 'VIOLÉ'} | {run.report.source}"
        )
        print(f"    rapport ({run.report.source}) : {_excerpt(run.report.text, 400)}")
    if unusable:
        print("modèle local inutilisable : pas de réponse exploitable (délai, panne ou sortie invalide)")
        return None if failures == 0 else failures
    return failures


def main(runtime_dir: Path | None = None, *, real: bool = False) -> int:
    """Déroule les 6 scénarios simulés (et, avec ``real``, 2 cas sur le modèle local)."""
    if runtime_dir is None:
        RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
        runtime_dir = Path(tempfile.mkdtemp(prefix="d3-", dir=RUNTIME_ROOT))
    print("=== Démo D3 : LLM conseiller du canary et rapport d'incident (A5, D-039) ===")
    print("SIMULÉ : mocks Policy / infra / Prometheus / BO05 et faux LLM, aucune infrastructure réelle, horloge figée.")
    print("Le LLM ne peut que mettre en pause un palier sain ; toute panne ou sortie invalide → décision déterministe.")
    print(f"Dossier de travail : {runtime_dir}")
    print()
    failures = _main_simulated(runtime_dir)
    if real:
        real_failures = _main_real(runtime_dir / "real")
        if real_failures is None:
            return 1 if failures else 2  # un écart simulé n'est jamais masqué par « modèle indisponible »
        failures += real_failures
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--real", action="store_true", help="rejouer 2 cas avec le modèle local (Qwen3 + LoRA)")
    args = parser.parse_args()
    # Pannes et lenteurs du LLM sont **voulues** ici : leurs avertissements sont masqués (preuves LLM-* affichées).
    logging.getLogger("a5.llm").setLevel(logging.ERROR)
    print("(avertissements attendus du garde LLM masqués ; voir les preuves LLM-* de chaque scénario)")
    sys.exit(main(real=args.real))
