"""Fixtures partagées de la Phase 2 (D1 : porte d'autorisation + idempotence).

Les imports de modules de production (``a5.store``, ``a5.executor``...) sont
**paresseux** : un module encore absent (phase RED) ne doit pas casser la
collecte des tests de la Phase 1.

Dossiers de test : ``a5_tmp`` crée un dossier unique sous
``data/runtime/pytest`` (dans D:\\A5) et ne le supprime jamais (D-026 §6).
N'utiliser ni ``tmp_path`` ni ``tmp_path_factory`` (rien hors de D:\\A5).
"""

from __future__ import annotations

import itertools
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW, Fixture, load_fixture
from a5.schemas import (
    ApprovedAction,
    RecoveryVerdict,
    TargetState,
    parse_approved_action,
)

_UNSET: Any = object()
"""Sentinelle : « argument non fourni » (distincte de ``None``, qui est une valeur valide)."""

_RUNTIME_ROOT = Path(__file__).resolve().parents[1] / "data" / "runtime" / "pytest"
AUDIT_FILE_NAME = "bo05_audit.jsonl"


@pytest.fixture
def a5_tmp() -> Path:
    """Dossier de travail unique (``uuid4().hex``) sous ``data/runtime/pytest`` ; jamais supprimé."""
    path = _RUNTIME_ROOT / uuid.uuid4().hex
    path.mkdir(parents=True, exist_ok=False)
    return path


@pytest.fixture
def clock() -> FakeClock:
    """Horloge déterministe positionnée sur ``FIXTURE_NOW``."""
    return FakeClock(FIXTURE_NOW)


class StaticVerifier:
    """Vérificateur de test : renvoie toujours le verdict demandé (stub, hors ``src``)."""

    def __init__(self, verdict: RecoveryVerdict, evidence_ids: tuple[str, ...] = ()) -> None:
        self.verdict = verdict
        self.evidence_ids = evidence_ids
        self.seen: list[tuple[Any, TargetState]] = []

    def verify(self, action: Any, after: TargetState) -> Any:
        from a5.verifier import VerificationOutcome

        self.seen.append((action, after))
        return VerificationOutcome(verdict=self.verdict, evidence_ids=self.evidence_ids)


WRONG_DIGEST = "sha256:" + "d" * 64
"""Digest bien formé mais qui ne correspond à aucune révision des fixtures."""


@pytest.fixture
def digest_of() -> Callable[[str], str]:
    """Digest d'une révision, lu dans ``live_state.revision_digests`` de ``AUTH_VALID`` (jamais codé en dur)."""

    def _digest(revision: str) -> str:
        digest = load_fixture("AUTH_VALID").live_state.revision_digests[revision]
        assert digest != WRONG_DIGEST
        return digest

    return _digest


@pytest.fixture
def make_action() -> Callable[..., ApprovedAction]:
    """Fabrique d'``ApprovedAction`` : part d'une fixture, applique ``overrides``, retire ``drop``."""

    def _make(name: str = "AUTH_VALID", *, drop: tuple[str, ...] = (), **overrides: Any) -> ApprovedAction:
        # exclude_defaults : un champ optionnel propre à un type (ex. rollback_digest) ne doit pas
        # suivre l'action quand un test change son action_type.
        raw = load_fixture(name).approved_action.model_dump(mode="json", exclude_defaults=True)
        for key in drop:
            raw.pop(key)
        raw.update(overrides)
        return parse_approved_action(raw)

    return _make


@dataclass
class Env:
    """Environnement d'exécution complet pour un scénario."""

    executor: Any
    infra: Any
    store: Any
    policy: Any
    sink: Any
    action: ApprovedAction
    clock: FakeClock
    fixture: Fixture
    db_path: Path
    audit_dir: Path
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def audit_file(self) -> Path:
        return self.audit_dir / AUDIT_FILE_NAME

    def audit_lines(self) -> list[str]:
        """Lignes publiées dans le faux BO05 (liste vide si rien n'a été publié)."""
        if not self.audit_file.exists():
            return []
        return [ln for ln in self.audit_file.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def execute(self) -> Any:
        return self.executor.execute(self.action)


@pytest.fixture
def make_env(a5_tmp: Path, clock: FakeClock, make_action: Callable[..., ApprovedAction]):
    """Fabrique ``make_env(fixture_name, **overrides)`` -> ``Env`` (stores fermés au teardown).

    Paramètres nommés : ``policy_mode``, ``audit_available``, ``verdict`` / ``verifier``
    (défaut : ``NoTelemetryVerifier``), ``policy``, ``infra``, ``live``, ``db_path``,
    ``sink``, ``owner``, ``fail_before``, ``fail_after``, ``drop``, ``health``,
    ``metrics``. Tout autre argument nommé est un override de champ de l'``ApprovedAction``.

    ``health=True`` branche le vrai S05 : ``HealthVerifier(FakePrometheus(metrics), clock)``,
    exposé dans ``env.extras["prometheus"]``. ``metrics`` vaut par défaut ``fixture.metrics``
    (``None`` est une valeur valide : source sans fenêtre). Import paresseux de ``a5.health``.
    """
    from a5.adapters.mock import MockInfrastructureAdapter
    from a5.audit import JsonlAuditSink
    from a5.executor import Executor
    from a5.policy_client import FakePolicyService
    from a5.store import SqliteStateStore
    from a5.verifier import NoTelemetryVerifier

    counter = itertools.count(1)
    stores: list[Any] = []

    def _make(
        fixture_name: str = "AUTH_VALID",
        *,
        policy_mode: str | None = None,
        audit_available: bool | None = None,
        verdict: RecoveryVerdict | None = None,
        verifier: Any = None,
        policy: Any = None,
        infra: Any = None,
        live: TargetState | None = None,
        db_path: Path | None = None,
        sink: Any = None,
        owner: str = "a5-worker-1",
        fail_before: Exception | None = None,
        fail_after: Exception | None = None,
        drop: tuple[str, ...] = (),
        health: bool = False,
        metrics: Any = _UNSET,
        **overrides: Any,
    ) -> Env:
        n = next(counter)
        fixture = load_fixture(fixture_name)
        action = make_action(fixture_name, drop=drop, **overrides)
        if infra is None:
            infra = MockInfrastructureAdapter(
                live or fixture.live_state, fail_before=fail_before, fail_after=fail_after
            )
        if policy is None:
            policy = FakePolicyService(mode=policy_mode or fixture.policy)
        audit_dir = a5_tmp / f"audit-{n}"
        audit_dir.mkdir()
        if sink is None:
            available = fixture.audit_available if audit_available is None else audit_available
            sink = JsonlAuditSink(audit_dir, available=available)
        path = db_path or (a5_tmp / f"state-{n}.db")
        store = SqliteStateStore(path)
        stores.append(store)
        extras: dict[str, Any] = {}
        if health:
            if verifier is not None or verdict is not None:
                raise ValueError("health=True est exclusif de verifier / verdict")
            from a5.health import FakePrometheus, HealthVerifier  # paresseux : module absent en phase RED

            prometheus = FakePrometheus(fixture.metrics if metrics is _UNSET else metrics)
            verifier = HealthVerifier(prometheus, clock)
            extras["prometheus"] = prometheus
        if verifier is None:
            verifier = StaticVerifier(verdict) if verdict is not None else NoTelemetryVerifier()
        executor = Executor(
            policy=policy,
            infra=infra,
            store=store,
            audit=sink,
            clock=clock,
            verifier=verifier,
            owner=owner,
        )
        return Env(
            executor=executor,
            infra=infra,
            store=store,
            policy=policy,
            sink=sink,
            action=action,
            clock=clock,
            fixture=fixture,
            db_path=path,
            audit_dir=audit_dir,
            extras={"verifier": verifier, **extras},
        )

    try:
        yield _make
    finally:
        for s in stores:
            s.close()


@pytest.fixture
def store(a5_tmp: Path):
    """``SqliteStateStore`` neuf sur un fichier unique, fermé au teardown."""
    from a5.store import SqliteStateStore

    s = SqliteStateStore(a5_tmp / "store.db")
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def run_concurrently():
    """Lance des callables dans des threads synchronisés par une barrière.

    Capture les exceptions des threads, échoue si un thread ne se termine pas
    dans ``timeout`` secondes, renvoie les résultats dans l'ordre des callables.
    """

    def _run(funcs: list[Callable[[], Any]], timeout: float = 30.0) -> list[Any]:
        barrier = threading.Barrier(len(funcs), timeout=timeout)
        results: list[Any] = [None] * len(funcs)
        errors: list[BaseException] = []

        def _worker(i: int, fn: Callable[[], Any]) -> None:
            try:
                barrier.wait()
                results[i] = fn()
            except BaseException as exc:  # noqa: BLE001 - capturé pour être réaffirmé
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i, fn), daemon=True) for i, fn in enumerate(funcs)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=timeout)
        assert not any(t.is_alive() for t in threads), "thread bloqué (timeout)"
        assert errors == [], f"exceptions dans les threads : {errors!r}"
        return results

    return _run
