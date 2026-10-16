"""Tests du chargeur de fixtures de démonstration — phase RED."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pydantic
import pytest

from a5.fixtures import (
    FIXTURE_NAMES,
    FIXTURE_NOW,
    Fixture,
    FixtureExpected,
    MetricsSample,
    UnknownFixtureError,
    load_fixture,
)
from a5.schemas import (
    ActionType,
    AuditStatus,
    CanaryRolloutAction,
    OperationStatus,
    ReasonCode,
    RecoveryVerdict,
    RollbackDeploymentAction,
)

FIXTURES_DIR = Path(__file__).parents[1] / "data" / "fixtures"
EXPECTED_NAMES = {
    "AUTH_VALID", "AUTH_EXPIRED", "AUTH_WRONG", "STALE_TARGET", "DUPLICATE",
    "CANARY_BAD", "METRICS_MISSING", "ROLLBACK_FAILED", "AUDIT_DOWN",
}


# --------------------------------------------------------------------------
# Constantes et ensemble de fichiers
# --------------------------------------------------------------------------
def test_fixture_names_exact():
    assert FIXTURE_NAMES == frozenset(EXPECTED_NAMES)


def test_fixture_now_value():
    assert FIXTURE_NOW == datetime(2026, 10, 16, 17, 30, tzinfo=UTC)


def test_fixture_files_match_names():
    assert {p.stem for p in FIXTURES_DIR.glob("*.json")} == EXPECTED_NAMES


@pytest.mark.parametrize("name", sorted(EXPECTED_NAMES))
def test_every_fixture_loads(name):
    fx = load_fixture(name)
    assert isinstance(fx, Fixture)
    assert fx.fixture_id == name


@pytest.mark.parametrize("name", sorted(EXPECTED_NAMES))
def test_every_fixture_shares_now(name):
    assert load_fixture(name).now == FIXTURE_NOW


@pytest.mark.parametrize("name", sorted(EXPECTED_NAMES))
def test_every_fixture_has_basic_invariants(name):
    fx = load_fixture(name)
    assert fx.description
    assert fx.calls >= 1
    assert fx.policy in {"valid", "revoked", "unreachable"}
    assert fx.expected.mutations >= 0


@pytest.mark.parametrize("name", sorted(EXPECTED_NAMES))
def test_loading_is_repeatable(name):
    assert load_fixture(name) == load_fixture(name)


def test_load_with_explicit_base_dir():
    assert load_fixture("AUTH_VALID", base_dir=FIXTURES_DIR).fixture_id == "AUTH_VALID"


# --------------------------------------------------------------------------
# Noms invalides
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad",
    ["../AUTH_VALID", "auth_valid", "", "UNKNOWN", "AUTH_VALID.json", "..\\AUTH_VALID", "AUTH_VALID "],
)
def test_unknown_fixture_name_rejected(bad):
    with pytest.raises(UnknownFixtureError):
        load_fixture(bad)


def test_unknown_fixture_error_is_value_error():
    assert issubclass(UnknownFixtureError, ValueError)


def test_unknown_name_rejected_even_with_base_dir(a5_tmp):
    with pytest.raises(UnknownFixtureError):
        load_fixture("../AUTH_VALID", base_dir=a5_tmp)


def test_fixture_id_mismatch_with_file_name_rejected(a5_tmp):
    """Un fichier renommé (contenu AUTH_VALID sous le nom AUTH_EXPIRED) est refusé."""
    content = (FIXTURES_DIR / "AUTH_VALID.json").read_text(encoding="utf-8")
    (a5_tmp / "AUTH_EXPIRED.json").write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="fixture_id"):
        load_fixture("AUTH_EXPIRED", base_dir=a5_tmp)


# --------------------------------------------------------------------------
# Modèles
# --------------------------------------------------------------------------
def test_fixture_is_frozen():
    fx = load_fixture("AUTH_VALID")
    with pytest.raises(pydantic.ValidationError):
        fx.calls = 5


@pytest.mark.parametrize(
    "kwargs",
    [
        {"samples": -1, "requests": 0, "error_rate": 0.0, "p95_ms": 0.0},
        {"samples": 0, "requests": -1, "error_rate": 0.0, "p95_ms": 0.0},
        {"samples": 0, "requests": 0, "error_rate": -0.1, "p95_ms": 0.0},
        {"samples": 0, "requests": 0, "error_rate": 1.1, "p95_ms": 0.0},
        {"samples": 0, "requests": 0, "error_rate": 0.0, "p95_ms": -1.0},
    ],
)
def test_metrics_sample_invalid_rejected(kwargs):
    with pytest.raises(pydantic.ValidationError):
        MetricsSample(**kwargs)


def test_metrics_sample_valid_boundaries():
    m = MetricsSample(samples=0, requests=0, error_rate=1.0, p95_ms=0.0)
    assert m.error_rate == 1.0


def test_fixture_expected_negative_mutations_rejected():
    with pytest.raises(pydantic.ValidationError):
        FixtureExpected(
            status="DENIED", reason_code="DENIED", verdict=None, mutations=-1, audit_status="DELIVERED"
        )


def test_fixture_expected_valid():
    e = FixtureExpected(
        status="DENIED", reason_code="DENIED", verdict=None, mutations=0, audit_status="DELIVERED"
    )
    assert e.status == OperationStatus.DENIED


# --------------------------------------------------------------------------
# Contenu attendu de chaque fixture
# --------------------------------------------------------------------------
def test_auth_valid_content():
    fx = load_fixture("AUTH_VALID")
    a = fx.approved_action
    assert isinstance(a, RollbackDeploymentAction)
    assert a.approval_expires_at > fx.now
    assert fx.live_state.revision == a.expected_current_revision == "rev18"
    assert a.rollback_revision == "rev17"
    assert a.rollback_revision in fx.live_state.available_revisions
    assert fx.policy == "valid"
    assert fx.expected.status == OperationStatus.RECOVERED
    assert fx.expected.verdict == RecoveryVerdict.RECOVERED
    assert fx.expected.mutations == 1


def test_auth_expired_content():
    fx = load_fixture("AUTH_EXPIRED")
    assert fx.approved_action.approval_expires_at <= fx.now
    assert fx.expected.status == OperationStatus.EXPIRED
    assert fx.expected.reason_code == ReasonCode.EXPIRED
    assert fx.expected.mutations == 0


def test_auth_wrong_content():
    fx = load_fixture("AUTH_WRONG")
    a = fx.approved_action
    assert a.target.env == "production"
    assert a.scope.envs == ("staging",)
    assert "production" not in a.scope.envs
    assert fx.expected.status == OperationStatus.DENIED
    assert fx.expected.reason_code == ReasonCode.DENIED
    assert fx.expected.mutations == 0


def test_stale_target_content():
    fx = load_fixture("STALE_TARGET")
    assert fx.approved_action.expected_current_revision == "rev18"
    assert fx.live_state.revision == "rev19"
    assert fx.expected.status == OperationStatus.STALE_TARGET
    assert fx.expected.reason_code == ReasonCode.STALE_TARGET
    assert fx.expected.mutations == 0


def test_duplicate_content():
    fx = load_fixture("DUPLICATE")
    assert fx.calls == 2
    assert fx.expected.mutations == 1


def test_canary_bad_content():
    fx = load_fixture("CANARY_BAD")
    a = fx.approved_action
    assert isinstance(a, CanaryRolloutAction)
    assert a.action_type == ActionType.CANARY_ROLLOUT
    assert a.compensation_pre_authorized is False
    assert a.slo_targets is not None
    assert fx.metrics is not None
    assert any(m.error_rate > a.slo_targets.max_error_rate for m in fx.metrics)
    assert fx.expected.status == OperationStatus.ESCALATED
    assert fx.expected.mutations >= 1


def test_metrics_missing_content():
    fx = load_fixture("METRICS_MISSING")
    assert fx.metrics is not None
    assert all(m.samples == 0 for m in fx.metrics)
    assert fx.expected.verdict == RecoveryVerdict.INCONCLUSIVE
    assert fx.expected.status == OperationStatus.HUMAN_REVIEW


def test_rollback_failed_content():
    fx = load_fixture("ROLLBACK_FAILED")
    a = fx.approved_action
    assert a.rollback_revision not in fx.live_state.available_revisions
    assert fx.expected.status == OperationStatus.ESCALATED
    assert fx.expected.reason_code == ReasonCode.NO_TARGET
    assert fx.expected.mutations == 0


def test_audit_down_content():
    fx = load_fixture("AUDIT_DOWN")
    assert fx.audit_available is False
    assert fx.expected.audit_status == AuditStatus.PENDING
    assert fx.expected.reason_code is None


# --- Durcissement après revues ---
@pytest.mark.parametrize("bad", [None, 1, ["AUTH_VALID"]])
def test_non_string_name_rejected(bad):
    with pytest.raises(UnknownFixtureError):
        load_fixture(bad)  # type: ignore[arg-type]


@pytest.mark.parametrize("name", sorted(EXPECTED_NAMES))
def test_audit_status_matches_audit_availability(name):
    fx = load_fixture(name)
    expected = AuditStatus.DELIVERED if fx.audit_available else AuditStatus.PENDING
    assert fx.expected.audit_status == expected


def test_duplicate_keys_in_fixture_file_rejected(a5_tmp):
    content = (FIXTURES_DIR / "AUTH_VALID.json").read_text(encoding="utf-8")
    content = content.replace('"calls": 1,', '"calls": 1, "calls": 2,', 1)
    (a5_tmp / "AUTH_VALID.json").write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="dupliqu"):
        load_fixture("AUTH_VALID", base_dir=a5_tmp)


# --------------------------------------------------------------------------
# Phase 3 : fixtures de rétablissement enrichies (replicas, digests)
# --------------------------------------------------------------------------
RECOVERY_FIXTURES = ["AUTH_VALID", "DUPLICATE", "AUDIT_DOWN", "METRICS_MISSING"]


@pytest.mark.parametrize("name", RECOVERY_FIXTURES)
def test_recovery_fixtures_declare_replicas_and_digests(name):
    """Sans replicas connus S05 est INCONCLUSIVE (fail closed) : ces fixtures doivent les déclarer."""
    live = load_fixture(name).live_state
    assert (live.desired_replicas, live.ready_replicas) == (3, 3)
    assert {"rev16", "rev17", "rev18"} <= set(live.revision_digests)
    assert live.image_digest == live.revision_digests["rev18"]


@pytest.mark.parametrize("name", RECOVERY_FIXTURES)
def test_recovery_fixtures_use_distinct_digests_per_revision(name):
    digests = load_fixture(name).live_state.revision_digests
    assert len({digests[r] for r in ("rev16", "rev17", "rev18")}) == 3


@pytest.mark.parametrize("name", RECOVERY_FIXTURES)
def test_recovery_fixtures_pin_the_rollback_on_the_digest_of_rev17(name):
    """Rollback épinglé (D-029) : le digest approuvé est celui de rev17 dans l'état live."""
    live = load_fixture(name).live_state
    assert load_fixture(name).approved_action.rollback_digest == live.revision_digests["rev17"]


ROLLBACK_FIXTURES = [
    "AUTH_VALID", "AUTH_EXPIRED", "AUTH_WRONG", "STALE_TARGET", "DUPLICATE",
    "METRICS_MISSING", "ROLLBACK_FAILED", "AUDIT_DOWN",
]


@pytest.mark.parametrize("name", ROLLBACK_FIXTURES)
def test_every_rollback_fixture_is_pinned(name):
    fx = load_fixture(name)
    pinned = fx.approved_action.rollback_digest
    assert isinstance(fx.approved_action, RollbackDeploymentAction)
    assert pinned is not None
    if "rev17" in fx.live_state.revision_digests:
        assert pinned == fx.live_state.revision_digests["rev17"]
    assert pinned == load_fixture("AUTH_VALID").live_state.revision_digests["rev17"]


@pytest.mark.parametrize("name", ROLLBACK_FIXTURES)
def test_every_rollback_fixture_declares_a_consistent_live_rollout(name):
    live = load_fixture(name).live_state
    assert set(live.available_revisions) <= set(live.revision_digests)
    assert live.image_digest == live.revision_digests[live.revision]
    assert live.ready_replicas == live.desired_replicas == 3


def test_canary_bad_is_unchanged_by_the_pinning():
    a = load_fixture("CANARY_BAD").approved_action
    assert isinstance(a, CanaryRolloutAction)
    assert not hasattr(a, "rollback_digest")


@pytest.mark.parametrize("name", RECOVERY_FIXTURES)
def test_recovery_fixtures_digests_cover_the_available_revisions(name):
    live = load_fixture(name).live_state
    assert set(live.available_revisions) <= set(live.revision_digests)
