"""Démo D2 — Canary progressif, rollback et vérification du rétablissement (Phases 3-4).

SIMULÉ : Policy, infrastructure, Prometheus et BO05 sont des faux ; aucune infra
réelle, aucun réseau, horloge figée (``FakeClock``, aucune attente réelle).
« Action exécutée » ≠ « incident résolu » : RECOVERED n'est déclaré que si la
vérification S05 (état + 3 fenêtres de télémétrie saines) le prouve.

Usage (depuis D:\\A5) : ``.venv\\Scripts\\python demos\\d2_canary_rollback_verify.py``
Code de sortie 0 si chaque scénario donne le résultat attendu (``D2_EXPECTED``).
"""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from a5.adapters.mock import MockInfrastructureAdapter
from a5.audit import JsonlAuditSink
from a5.clock import FakeClock
from a5.executor import Executor
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.health import FakePrometheus, HealthVerifier
from a5.policy_client import FakePolicyService
from a5.schemas import ActionResult, ApprovedAction, MetricsSample, TargetState, parse_approved_action
from a5.store import SqliteStateStore

RUNTIME_ROOT = Path(__file__).resolve().parents[1] / "data" / "runtime"

# Attendu : (status, reason_code, verdict, mutations, audit_status)
D2_EXPECTED: dict[str, tuple[str, str | None, str, int, str]] = {
    "CANARY_OK": ("RECOVERED", None, "RECOVERED", 3, "DELIVERED"),
    "CANARY_BAD": ("ESCALATED", None, "FAILED", 2, "DELIVERED"),
    "CANARY_BAD_COMPENSATED": ("ESCALATED", "COMPENSATED", "FAILED", 3, "DELIVERED"),
    "CANARY_LOW_VOLUME": ("HUMAN_REVIEW", "PAUSED", "INCONCLUSIVE", 1, "DELIVERED"),
    "ROLLBACK_RECOVERED": ("RECOVERED", None, "RECOVERED", 1, "DELIVERED"),
    "ROLLBACK_PARTIAL_P95": ("HUMAN_REVIEW", None, "PARTIAL", 1, "DELIVERED"),
}

_CANARY_OK = MetricsSample(samples=60, requests=600, error_rate=0.004, p95_ms=320.0)
_CANARY_5XX = MetricsSample(samples=60, requests=610, error_rate=0.08, p95_ms=950.0)
_CANARY_THIN = MetricsSample(samples=5, requests=50, error_rate=0.0, p95_ms=300.0)
_S05_OK = MetricsSample(samples=120, requests=1200, error_rate=0.002, p95_ms=310.0)
_S05_P95 = MetricsSample(samples=120, requests=1200, error_rate=0.002, p95_ms=900.0)
_COMPENSATION = {
    "compensation_pre_authorized": True,
    "compensation_steps": [{"playbook_id": "canary_abort", "params": {}}],
}


@dataclass
class _Run:
    result: ActionResult
    infra: MockInfrastructureAdapter
    windows: list[MetricsSample]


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


def _execute(workdir: Path, action: ApprovedAction, live: TargetState, windows: list[MetricsSample]) -> _Run:
    workdir.mkdir(parents=True, exist_ok=True)
    clock = FakeClock(FIXTURE_NOW)
    prometheus = FakePrometheus(windows)
    infra = MockInfrastructureAdapter(live)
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
        )
        return _Run(executor.execute(action), infra, windows)
    finally:
        store.close()


def _canary(windows: list[MetricsSample], **overrides: Any) -> Callable[[Path], _Run]:
    def run(workdir: Path) -> _Run:
        raw = load_fixture("CANARY_BAD").approved_action.model_dump(mode="json", exclude_defaults=True)
        return _execute(workdir, parse_approved_action({**raw, **overrides}), _canary_live(), windows)

    return run


def _rollback(windows: list[MetricsSample]) -> Callable[[Path], _Run]:
    def run(workdir: Path) -> _Run:
        fx = load_fixture("AUTH_VALID")
        return _execute(workdir, fx.approved_action, fx.live_state, windows)

    return run


SCENARIOS: dict[str, Callable[[Path], _Run]] = {
    "CANARY_OK": _canary([_CANARY_OK] * 3 + [_S05_OK] * 3),
    "CANARY_BAD": _canary(list(load_fixture("CANARY_BAD").metrics or ())),
    "CANARY_BAD_COMPENSATED": _canary([_CANARY_OK, _CANARY_5XX] + [_S05_OK] * 3, **_COMPENSATION),
    "CANARY_LOW_VOLUME": _canary([_CANARY_THIN]),
    "ROLLBACK_RECOVERED": _rollback([_S05_OK] * 3),
    "ROLLBACK_PARTIAL_P95": _rollback([_S05_P95] * 3),
}


def _observed(run: _Run) -> tuple[str, str | None, str, int, str]:
    r = run.result
    return (
        r.status.value,
        r.reason_code.value if r.reason_code else None,
        r.verdict.value if r.verdict else "-",
        run.infra.mutations,
        r.audit_status.value,
    )


def _describe_steps(run: _Run) -> list[str]:
    """Paliers canary appliqués et métriques observées (une fenêtre par palier, dans l'ordre)."""
    lines = []
    steps = [rec for rec in run.infra.mutation_log if rec.method == "set_traffic"]
    for i, rec in enumerate(steps):
        if rec.percent == 0:
            lines.append("    compensation : trafic canary retiré (palier 0 %)")
            continue
        window = run.windows[i] if i < len(run.windows) else None
        metrics = (
            f"erreurs {window.error_rate:.1%}, p95 {window.p95_ms:.0f} ms, {window.requests} requêtes"
            if window
            else "aucune fenêtre"
        )
        lines.append(f"    palier {rec.percent} % : {metrics}")
    return lines


def main(runtime_dir: Path | None = None) -> int:
    """Déroule les 6 scénarios ; renvoie 0 si tous correspondent à ``D2_EXPECTED``."""
    if runtime_dir is None:
        RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
        runtime_dir = Path(tempfile.mkdtemp(prefix="d2-", dir=RUNTIME_ROOT))
    print("=== Démo D2 : canary progressif, rollback et vérification (A5, Phases 3-4) ===")
    print("SIMULÉ : mocks Policy / infra / Prometheus / BO05, aucune infrastructure réelle, horloge figée.")
    print("RECOVERED exige la preuve S05 : état conforme + 3 fenêtres de télémétrie saines.")
    print(f"Dossier de travail : {runtime_dir}")
    print()
    print("scénario | status | reason | verdict | mutations | audit_status | audit_ref | attendu")
    failures = 0
    for name, scenario in SCENARIOS.items():
        run = scenario(runtime_dir / name.lower())
        status, reason, verdict, mutations, audit_status = _observed(run)
        exp_status, exp_reason, exp_verdict, exp_mutations, exp_audit = D2_EXPECTED[name]
        ok = (status, reason, verdict, mutations, audit_status) == (
            exp_status, exp_reason, exp_verdict, exp_mutations, exp_audit,
        )
        failures += not ok
        print(
            f"{name} | {status} | {reason or '-'} | {verdict} | {mutations} | {audit_status}"
            f" | {run.result.audit_ref or '-'} | {'OK' if ok else 'ÉCART'}"
        )
        for line in _describe_steps(run):
            print(line)
    print()
    print(f"Résultat : {len(SCENARIOS) - failures}/{len(SCENARIOS)} scénarios conformes.")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8")
    sys.exit(main())
