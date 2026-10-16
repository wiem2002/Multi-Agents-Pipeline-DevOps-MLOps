"""Démo D1 — Porte d'autorisation + idempotence (Phase 2).

SIMULÉ : Policy, infrastructure et BO05 sont des faux ; aucune infra réelle,
aucun réseau. Horloge figée sur ``FIXTURE_NOW``. Sans S05 (Phase 3), un cas
valide finit en HUMAN_REVIEW / INCONCLUSIVE : « action exécutée » n'est pas
« incident résolu ».

Usage (depuis D:\\A5) : ``.venv\\Scripts\\python demos\\d1_gate_idempotence.py``
Code de sortie 0 si chaque scénario donne le résultat attendu (``PHASE2_EXPECTED``).
"""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from a5.adapters.mock import MockInfrastructureAdapter
from a5.audit import JsonlAuditSink
from a5.clock import FakeClock
from a5.executor import Executor
from a5.fixtures import FIXTURE_NOW, Fixture, load_fixture
from a5.policy_client import FakePolicyService
from a5.schemas import ActionResult, parse_approved_action
from a5.store import SqliteStateStore
from a5.verifier import NoTelemetryVerifier

RUNTIME_ROOT = Path(__file__).resolve().parents[1] / "data" / "runtime"

# Attendu Phase 2 : (status, reason_code, verdict, mutations totales, audit_status)
PHASE2_EXPECTED: dict[str, tuple[str, str | None, str | None, int, str]] = {
    "AUTH_VALID": ("HUMAN_REVIEW", None, "INCONCLUSIVE", 1, "DELIVERED"),
    "DUPLICATE": ("HUMAN_REVIEW", None, "INCONCLUSIVE", 1, "DELIVERED"),
    "AUTH_EXPIRED": ("EXPIRED", "EXPIRED", None, 0, "DELIVERED"),
    "AUTH_WRONG": ("DENIED", "DENIED", None, 0, "DELIVERED"),
    "STALE_TARGET": ("STALE_TARGET", "STALE_TARGET", None, 0, "DELIVERED"),
    "POLICY_UNREACHABLE": ("DENIED", "DENIED", None, 0, "DELIVERED"),
    "KEY_CONFLICT": ("DENIED", "KEY_CONFLICT", None, 1, "DELIVERED"),
    "ROLLBACK_FAILED": ("ESCALATED", "NO_TARGET", None, 0, "DELIVERED"),
    "AUDIT_DOWN": ("HUMAN_REVIEW", None, "INCONCLUSIVE", 1, "PENDING"),
}


@dataclass
class _Run:
    result: ActionResult
    mutations: int
    note: str = ""


def _executor(
    fx: Fixture, workdir: Path, *, policy_mode: str | None = None
) -> tuple[Executor, MockInfrastructureAdapter, SqliteStateStore]:
    workdir.mkdir(parents=True, exist_ok=True)
    infra = MockInfrastructureAdapter(fx.live_state)
    store = SqliteStateStore(workdir / "state.db")
    executor = Executor(
        policy=FakePolicyService(mode=policy_mode or fx.policy),  # type: ignore[arg-type]
        infra=infra,
        store=store,
        audit=JsonlAuditSink(workdir, available=fx.audit_available),
        clock=FakeClock(FIXTURE_NOW),
        verifier=NoTelemetryVerifier(),
    )
    return executor, infra, store


def _single(name: str, *, policy_mode: str | None = None) -> Callable[[Path], _Run]:
    def run(workdir: Path) -> _Run:
        fx = load_fixture(name)
        executor, infra, store = _executor(fx, workdir, policy_mode=policy_mode)
        try:
            return _Run(executor.execute(fx.approved_action), infra.mutations)
        finally:
            store.close()

    return run


def _duplicate(workdir: Path) -> _Run:
    fx = load_fixture("DUPLICATE")
    executor, infra, store = _executor(fx, workdir)
    try:
        results = [executor.execute(fx.approved_action) for _ in range(fx.calls)]
        same = all(r == results[0] for r in results)
        return _Run(results[-1], infra.mutations, f"{fx.calls} appels, réponse identique : {'oui' if same else 'NON'}")
    finally:
        store.close()


def _key_conflict(workdir: Path) -> _Run:
    fx = load_fixture("AUTH_VALID")
    executor, infra, store = _executor(fx, workdir)
    try:
        executor.execute(fx.approved_action)
        altered = parse_approved_action({**fx.approved_action.model_dump(mode="json"), "max_duration_s": 60})
        return _Run(executor.execute(altered), infra.mutations, "même clé ACT-008, payload modifié")
    finally:
        store.close()


SCENARIOS: dict[str, Callable[[Path], _Run]] = {
    "AUTH_VALID": _single("AUTH_VALID"),
    "DUPLICATE": _duplicate,
    "AUTH_EXPIRED": _single("AUTH_EXPIRED"),
    "AUTH_WRONG": _single("AUTH_WRONG"),
    "STALE_TARGET": _single("STALE_TARGET"),
    "POLICY_UNREACHABLE": _single("AUTH_VALID", policy_mode="unreachable"),
    "KEY_CONFLICT": _key_conflict,
    "ROLLBACK_FAILED": _single("ROLLBACK_FAILED"),
    "AUDIT_DOWN": _single("AUDIT_DOWN"),
}


def _observed(run: _Run) -> tuple[str, str | None, str | None, int, str]:
    r = run.result
    return (
        r.status.value,
        r.reason_code.value if r.reason_code else None,
        r.verdict.value if r.verdict else None,
        run.mutations,
        r.audit_status.value,
    )


def main(runtime_dir: Path | None = None) -> int:
    """Déroule les 9 scénarios ; renvoie 0 si tous correspondent à ``PHASE2_EXPECTED``."""
    if runtime_dir is None:
        RUNTIME_ROOT.mkdir(parents=True, exist_ok=True)
        runtime_dir = Path(tempfile.mkdtemp(prefix="d1-", dir=RUNTIME_ROOT))
    print("=== Démo D1 : porte d'autorisation + idempotence (A5, Phase 2) ===")
    print("SIMULÉ : mocks Policy / infra / BO05, aucune infrastructure réelle, horloge figée.")
    print("S05 absent : un cas valide finit en HUMAN_REVIEW / INCONCLUSIVE (jamais RECOVERED sans télémétrie).")
    print(f"Dossier de travail : {runtime_dir}")
    print()
    print("scénario | status | reason | verdict | mutations | audit_status | audit_ref | attendu")
    failures = 0
    executed: list[str] = []
    recovered: list[str] = []
    for name, scenario in SCENARIOS.items():
        run = scenario(runtime_dir / name.lower())
        observed = _observed(run)
        if run.result.after_revision is not None:
            executed.append(name)
        if run.result.verdict is not None and run.result.verdict.value == "RECOVERED":
            recovered.append(name)
        ok = observed == PHASE2_EXPECTED[name]
        failures += not ok
        status, reason, verdict, mutations, audit_status = observed
        note = f"  ({run.note})" if run.note else ""
        print(
            f"{name} | {status} | {reason or '-'} | {verdict or '-'} | {mutations} | {audit_status}"
            f" | {run.result.audit_ref or '-'} | {'OK' if ok else 'ÉCART'}{note}"
        )
    print()
    print(f"Action exécutée (révision changée) : {', '.join(executed) or 'aucune'}.")
    if recovered:
        print(f"Incident résolu (verdict RECOVERED) : {', '.join(recovered)}.")
    else:
        print(
            "Incident résolu : NON PROUVÉ pour tous les scénarios "
            "(D1 n'utilise pas la télémétrie ; la vérification S05 est démontrée par D2)."
        )
    print(f"Résultat : {len(SCENARIOS) - failures}/{len(SCENARIOS)} scénarios conformes.")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8")
    sys.exit(main())
