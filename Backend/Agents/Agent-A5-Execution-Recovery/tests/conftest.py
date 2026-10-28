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
        self.state_seen: list[tuple[Any, TargetState, str, str | None]] = []

    def verify(self, action: Any, after: TargetState) -> Any:
        from a5.verifier import VerificationOutcome

        self.seen.append((action, after))
        return VerificationOutcome(verdict=self.verdict, evidence_ids=self.evidence_ids)

    def verify_state(self, action: Any, after: TargetState, *, expected_revision: str, expected_digest: str | None) -> Any:
        """Port ``StateVerifier`` (Phase 4) : enregistre l'état attendu dans ``state_seen``."""
        from a5.verifier import VerificationOutcome

        self.state_seen.append((action, after, expected_revision, expected_digest))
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

    Phase 4 (canary) : avec ``health=True`` l'``Executor`` reçoit aussi ``metrics=prometheus``, la
    **même** ``FakePrometheus`` que S05. Ordre de consommation des fenêtres sur cette source
    partagée : le canary lit **une** fenêtre par palier franchi (arrêt à la première non saine),
    puis S05 en lit trois (une de plus par vérification de compensation). La liste ``metrics``
    d'un test canary est donc ``[fenêtres canary..., fenêtres S05...]``.

    ``canary_metrics=<fenêtres>`` donne à l'``Executor`` une source **dédiée**
    (``env.extras["canary_prometheus"]``), indépendante de S05 (``env.extras["prometheus"]``) ;
    elle fonctionne aussi sans ``health`` (vérificateur de test + canary).

    Phase 5 (S07) : ``rng=`` (source de jitter, ex. ``FixedJitter``) et ``retry_policy=`` sont passés
    à l'``Executor`` en mots-clés **uniquement s'ils sont fournis** (jamais comme overrides d'action).
    Phase 6b (B03) : ``circuit=`` est transmis à l'``Executor`` **uniquement s'il est fourni**. ``True`` ou un
    ``dict`` (``threshold=``, ``window_s=``, ``cooldown_s=``) construit ``CircuitBreaker(store, clock, **dict)`` sur le
    store de l'env ; un objet est transmis tel quel. Le coupe-circuit est exposé dans ``env.extras["circuit"]``.

    Phase 6c (B01) : ``ci=`` (ex. ``MockCiAdapter``) est transmis à l'``Executor`` **uniquement s'il est fourni**
    et exposé dans ``env.extras["ci"]``.

    Phase 7 (D-039) : ``advisor=`` (LLM conseiller) est transmis à l'``Executor`` **uniquement s'il est fourni**
    et exposé dans ``env.extras["advisor"]``.

    Avec ``max_duration_s=120`` (défaut des fixtures) le budget de retry est nul (D-032) : les tests
    de retry de bout en bout surchargent ``max_duration_s`` (ex. 300).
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
        canary_metrics: Any = _UNSET,
        rng: Any = _UNSET,
        retry_policy: Any = _UNSET,
        circuit: Any = _UNSET,
        ci: Any = _UNSET,
        advisor: Any = _UNSET,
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
        executor_metrics = extras.get("prometheus")
        if canary_metrics is not _UNSET:
            from a5.health import FakePrometheus  # paresseux

            executor_metrics = FakePrometheus(canary_metrics)
            extras["canary_prometheus"] = executor_metrics
        extra_kwargs: dict[str, Any] = {"metrics": executor_metrics} if executor_metrics is not None else {}
        if rng is not _UNSET:
            extra_kwargs["rng"] = rng
        if retry_policy is not _UNSET:
            extra_kwargs["retry_policy"] = retry_policy
        if circuit is not _UNSET:
            if circuit is True or isinstance(circuit, dict):
                from a5.circuit import CircuitBreaker  # paresseux : module absent en phase RED

                circuit = CircuitBreaker(store, clock, **(circuit if isinstance(circuit, dict) else {}))
            extra_kwargs["circuit"] = circuit
            extras["circuit"] = circuit
        if ci is not _UNSET:
            # Phase 6c (B01) : faux service CI, transmis seulement s'il est fourni.
            extra_kwargs["ci"] = ci
            extras["ci"] = ci
        if advisor is not _UNSET:
            # Phase 7 (D-039) : LLM conseiller (ex. FakeLlmAdvisor), transmis seulement s'il est fourni.
            extra_kwargs["advisor"] = advisor
            extras["advisor"] = advisor
        executor = Executor(
            policy=policy,
            infra=infra,
            store=store,
            audit=sink,
            clock=clock,
            verifier=verifier,
            owner=owner,
            **extra_kwargs,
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


# --------------------------------------------------------------------------
# Phase 4 : live canary enrichi (scénarios construits depuis CANARY_BAD, D-031 §5)
# --------------------------------------------------------------------------
def build_canary_live() -> TargetState:
    """État live de ``CANARY_BAD`` enrichi : digest stable et table des digests de rev18 lus dans ``AUTH_VALID``.

    Replicas 3/3. Aucune valeur codée en dur : la source est la fixture JSON.
    """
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


@pytest.fixture
def canary_live() -> TargetState:
    """``build_canary_live()`` : rev18 stable, digest connu, 3/3 prêts, aucun canary en cours."""
    return build_canary_live()


@pytest.fixture
def make_canary_env(make_env: Callable[..., Env], canary_live: TargetState) -> Callable[..., Env]:
    """``make_canary_env(**kw)`` -> ``Env`` sur ``CANARY_BAD`` + live enrichi + S05 réel (``health=True``).

    ``kw`` est transmis à ``make_env`` (``metrics=``, ``canary_metrics=``, ``infra=``, overrides...).
    Les fenêtres par défaut sont celles de ``CANARY_BAD`` (saine, 0,08, 0,09).
    """

    def _make(fixture_name: str = "CANARY_BAD", **kw: Any) -> Env:
        kw.setdefault("health", kw.get("verifier") is None and kw.get("verdict") is None)
        if "infra" not in kw:
            kw.setdefault("live", canary_live)
        return make_env(fixture_name, **kw)

    return _make


# --------------------------------------------------------------------------
# Phase 5 : jitter déterministe (S07) et action DEPLOY_IMAGE (S08)
# --------------------------------------------------------------------------
class FixedJitter:
    """Source de jitter déterministe (port ``JitterSource``) : renvoie toujours ``value`` (dans [0, 1))."""

    def __init__(self, value: float = 0.0) -> None:
        self.value = value
        self.draws = 0

    def random(self) -> float:
        self.draws += 1
        return self.value


NEW_DIGEST = "sha256:" + "e" * 64
"""Digest d'une image neuve : bien formé, absent des révisions de ``AUTH_VALID``."""

DEPLOY_DROP = ("rollback_revision", "rollback_digest")
"""Champs propres au rollback, retirés d'une action DEPLOY_IMAGE dérivée de ``AUTH_VALID``."""


def deploy_overrides(**extra: Any) -> dict[str, Any]:
    """Overrides ``AUTH_VALID`` -> DEPLOY_IMAGE : digest neuf, ``target.revision='rev19'``, UID du live, playbook ``deploy_image``."""
    fixture = load_fixture("AUTH_VALID")
    target = fixture.approved_action.target.model_dump(mode="json")
    target["revision"] = "rev19"
    base: dict[str, Any] = {
        "action_type": "DEPLOY_IMAGE",
        "playbook_id": "deploy_image",
        "image_digest": NEW_DIGEST,
        "target": target,
        "expected_uid": fixture.live_state.uid,
    }
    return {**base, **extra}


@pytest.fixture
def make_deploy_action(make_action: Callable[..., ApprovedAction]) -> Callable[..., ApprovedAction]:
    """``make_deploy_action(**overrides)`` -> ``DeployImageAction`` dérivée de ``AUTH_VALID`` (sans champs de rollback)."""

    def _make(**overrides: Any) -> ApprovedAction:
        return make_action("AUTH_VALID", drop=DEPLOY_DROP, **deploy_overrides(**overrides))

    return _make


@pytest.fixture
def make_deploy_env(make_env: Callable[..., Env]) -> Callable[..., Env]:
    """``make_deploy_env(**kw)`` -> ``Env`` sur ``AUTH_VALID`` avec une action DEPLOY_IMAGE ; ``kw`` va à ``make_env``."""

    def _make(**kw: Any) -> Env:
        # Les clés de make_env (infra, health, verdict...) passent telles quelles ; les autres écrasent l'action.
        return make_env("AUTH_VALID", drop=DEPLOY_DROP, **{**deploy_overrides(), **kw})

    return _make


# --------------------------------------------------------------------------
# Phase 5d : saga RESTORE_CONFIG (S09)
# --------------------------------------------------------------------------
CONFIG_TARGET = "sha256:" + "c" * 64
"""Config à appliquer (épinglée par l'approbation)."""

CONFIG_EXPECTED = "sha256:" + "b" * 64
"""Config live attendue avant l'étape 1 (et config restaurée par ``config_revert``)."""

CONFIG_OTHER = "sha256:" + "e" * 64
"""Config d'un tiers : ni la cible ni l'attendue."""

RESTORE_DROP = ("rollback_revision", "rollback_digest")
"""Champs propres au rollback, retirés d'une action RESTORE_CONFIG dérivée de ``AUTH_VALID``."""

CONFIG_REVERT_STEP: dict[str, Any] = {"playbook_id": "config_revert", "params": {}}
"""Étape de compensation allowlistée de la saga (préautorisable, jamais action principale)."""

RESTORE_COMP: dict[str, Any] = {
    "compensation_pre_authorized": True,
    "compensation_steps": [CONFIG_REVERT_STEP],
}


def restore_overrides(*, comp: bool = False, **extra: Any) -> dict[str, Any]:
    """Overrides ``AUTH_VALID`` -> RESTORE_CONFIG (``target.revision = expected_current_revision``).

    Digests : ``CONFIG_TARGET`` à appliquer, ``CONFIG_EXPECTED`` attendu ; ``expected_resource_version`` = RV live.
    ``comp=True`` ajoute la compensation ``config_revert`` préautorisée ; ``extra`` écrase tout champ.
    """
    fixture = load_fixture("AUTH_VALID")
    action = fixture.approved_action
    target = action.target.model_dump(mode="json")
    target["revision"] = action.expected_current_revision
    base: dict[str, Any] = {
        "action_type": "RESTORE_CONFIG",
        "playbook_id": "restore_config",
        "config_digest": CONFIG_TARGET,
        "expected_config_digest": CONFIG_EXPECTED,
        "target": target,
        "expected_resource_version": fixture.live_state.resource_version,
    }
    if comp:
        base.update(RESTORE_COMP)
    return {**base, **extra}


def restore_live(**update: Any) -> TargetState:
    """Live de ``AUTH_VALID`` + ``config_digest=CONFIG_EXPECTED`` + ``restart_generation=3`` (champs 5d validés)."""
    raw = load_fixture("AUTH_VALID").live_state.model_dump()
    raw.update({"config_digest": CONFIG_EXPECTED, "restart_generation": 3})
    raw.update(update)
    return TargetState.model_validate(raw)


@pytest.fixture
def make_restore_action(make_action: Callable[..., ApprovedAction]) -> Callable[..., ApprovedAction]:
    """``make_restore_action(comp=False, **overrides)`` -> ``RestoreConfigAction`` dérivée de ``AUTH_VALID``."""

    def _make(*, comp: bool = False, **overrides: Any) -> ApprovedAction:
        return make_action("AUTH_VALID", drop=RESTORE_DROP, **restore_overrides(comp=comp, **overrides))

    return _make


def hooked_config_infra(initial: TargetState | None = None, **kw: Any) -> Any:
    """``MockInfrastructureAdapter`` dont ``apply_config`` / ``restart_rollout`` déclenchent des crochets.

    ``infra.before[(méthode, n)]`` s'exécute avant la n-ième **tentative** (retries compris) de la méthode,
    ``infra.after[(méthode, n)]`` après son retour réussi. Sert à simuler un tiers (``set_live``), à lire le
    journal avant la mutation, à avancer l'horloge, ou à simuler un crash (``BaseException``).
    Import paresseux de ``a5.adapters.mock``.
    """
    from a5.adapters.mock import MockInfrastructureAdapter

    class _Infra(MockInfrastructureAdapter):
        def __init__(self, state: TargetState, **kwargs: Any) -> None:
            super().__init__(state, **kwargs)
            self.before: dict[tuple[str, int], Callable[[], None]] = {}
            self.after: dict[tuple[str, int], Callable[[], None]] = {}
            self._attempts: dict[str, int] = {}

        def _run(self, name: str, fn: Callable[[], Any]) -> Any:
            n = self._attempts[name] = self._attempts.get(name, 0) + 1
            if (name, n) in self.before:
                self.before[(name, n)]()
            result = fn()
            if (name, n) in self.after:
                self.after[(name, n)]()
            return result

        def apply_config(self, *args: Any, **kwargs: Any) -> Any:
            return self._run("apply_config", lambda: super(_Infra, self).apply_config(*args, **kwargs))

        def restart_rollout(self, *args: Any, **kwargs: Any) -> Any:
            return self._run("restart_rollout", lambda: super(_Infra, self).restart_rollout(*args, **kwargs))

    return _Infra(initial if initial is not None else restore_live(), **kw)


# --------------------------------------------------------------------------
# Phase 6c (B01) : action RERUN_CI_JOB
# --------------------------------------------------------------------------
CI_REPO = "acme/prediction-api"
CI_WORKFLOW = "ci.yml"
CI_REF = "main"
CI_RUN_ID = 4242
CI_SHA = "a" * 40

CI_DROP = ("rollback_revision", "rollback_digest")
"""Champs propres au rollback, retirés d'une action RERUN_CI_JOB dérivée de ``AUTH_VALID``."""


def ci_overrides(**extra: Any) -> dict[str, Any]:
    """Overrides ``AUTH_VALID`` -> RERUN_CI_JOB (``target.revision = expected_current_revision``, comme la saga)."""
    fixture = load_fixture("AUTH_VALID")
    action = fixture.approved_action
    target = action.target.model_dump(mode="json")
    target["revision"] = action.expected_current_revision
    base: dict[str, Any] = {
        "action_type": "RERUN_CI_JOB",
        "playbook_id": "rerun_ci_job",
        "target": target,
        "repo": CI_REPO,
        "workflow": CI_WORKFLOW,
        "ref": CI_REF,
        "run_id": CI_RUN_ID,
        "approved_sha": CI_SHA,
    }
    return {**base, **extra}


@pytest.fixture
def make_ci_action(make_action: Callable[..., ApprovedAction]) -> Callable[..., ApprovedAction]:
    """``make_ci_action(**overrides)`` -> ``RerunCiJobAction`` dérivée de ``AUTH_VALID`` (sans champs de rollback)."""

    def _make(**overrides: Any) -> ApprovedAction:
        return make_action("AUTH_VALID", drop=CI_DROP, **ci_overrides(**overrides))

    return _make


@pytest.fixture
def make_restore_env(make_env: Callable[..., Env]) -> Callable[..., Env]:
    """``make_restore_env(comp=False, **kw)`` -> ``Env`` sur ``AUTH_VALID`` avec une action RESTORE_CONFIG.

    Live par défaut : ``restore_live()`` (config ``CONFIG_EXPECTED``, génération 3), sauf si ``infra=`` est fourni.
    Verdict forcé ``RECOVERED`` (``StaticVerifier``) sauf ``verdict=`` / ``verifier=``. ``comp=True`` : compensation
    ``config_revert`` préautorisée. Les autres clés vont à ``make_env`` (ou écrasent un champ de l'action).
    """

    def _make(*, comp: bool = False, **kw: Any) -> Env:
        if "verifier" not in kw:
            kw.setdefault("verdict", RecoveryVerdict.RECOVERED)
        if "infra" not in kw:
            kw.setdefault("live", restore_live())
        return make_env("AUTH_VALID", drop=RESTORE_DROP, **{**restore_overrides(comp=comp), **kw})

    return _make
