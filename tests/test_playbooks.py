"""Tests du registre de playbooks et de ``rollback_deployment`` — phase RED.

EV-020 (révision absente -> NO_TARGET, aucun appel d'écriture), EV-031
(allowlist) et garde-fou « aucun shell » (test AST sur ``src/a5``).
"""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path
from types import MappingProxyType

import pytest

from a5.adapters.base import (
    InfraUncertainError,
    PreconditionFailedError,
)
from a5.adapters.mock import MockInfrastructureAdapter
from a5.fixtures import load_fixture
from a5.playbooks import (
    REGISTRY,
    PlaybookNotAllowedError,
    PlaybookOutcome,
    PlaybookSpec,
    get,
    is_allowed,
    rollback_deployment,
)
from a5.schemas import ActionType, ReasonCode

LIVE = load_fixture("AUTH_VALID").live_state
SRC_DIR = Path(__file__).resolve().parents[1] / "src" / "a5"


# --------------------------------------------------------------------------
# Registre et allowlist (EV-031)
# --------------------------------------------------------------------------
def test_registry_is_the_phase5_allowlist():
    """Allowlist de la Phase 5 : rollback + canary + deploy_image + restore_config ; les compensations n'y figurent pas (D-031)."""
    assert set(REGISTRY) == {
        "rollback_deployment", "canary_rollout", "deploy_image", "restore_config", "rerun_ci_job",
    }


def test_registry_is_read_only():
    assert isinstance(REGISTRY, MappingProxyType)
    with pytest.raises(TypeError):
        REGISTRY["evil"] = REGISTRY["rollback_deployment"]  # type: ignore[index]


def test_rollback_spec_contents():
    spec = REGISTRY["rollback_deployment"]
    assert spec.action_type == ActionType.ROLLBACK_DEPLOYMENT
    assert spec.allowed_params == frozenset()
    assert callable(spec.run)


def test_spec_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        REGISTRY["rollback_deployment"].allowed_params = frozenset({"x"})  # type: ignore[misc]


def test_get_returns_the_spec():
    assert get("rollback_deployment") is REGISTRY["rollback_deployment"]
    assert isinstance(get("rollback_deployment"), PlaybookSpec)


@pytest.mark.parametrize("bad", ["", "ROLLBACK_DEPLOYMENT", "drop_database", "../x", "rollback_deployment "])
def test_get_unknown_playbook_raises(bad):
    with pytest.raises(PlaybookNotAllowedError):
        get(bad)


def test_is_allowed_for_the_registered_pair():
    assert is_allowed("rollback_deployment", ActionType.ROLLBACK_DEPLOYMENT) is True


@pytest.mark.parametrize("params", [None, {}], ids=["none", "empty"])
def test_is_allowed_with_no_params(params):
    assert is_allowed("rollback_deployment", ActionType.ROLLBACK_DEPLOYMENT, params) is True


@pytest.mark.parametrize(
    ("playbook_id", "action_type", "params"),
    [
        ("drop_database", ActionType.ROLLBACK_DEPLOYMENT, None),
        ("", ActionType.ROLLBACK_DEPLOYMENT, None),
        ("rollback_deployment", ActionType.DEPLOY_IMAGE, None),
        ("rollback_deployment", ActionType.RESTORE_CONFIG, None),
        ("rollback_deployment", ActionType.ROLLBACK_DEPLOYMENT, {"force": True}),
    ],
    ids=["unknown-id", "empty-id", "wrong-type-deploy", "wrong-type-restore", "extra-param"],
)
def test_is_allowed_rejects(playbook_id, action_type, params):
    assert is_allowed(playbook_id, action_type, params) is False


# --------------------------------------------------------------------------
# rollback_deployment
# --------------------------------------------------------------------------
def test_outcome_defaults():
    out = PlaybookOutcome(applied=False, reason_code=None, before_revision=None, after_revision=None)
    assert out.evidence_ids == ()


def test_rollback_applies_the_pinned_revision(make_action):
    action = make_action()
    infra = MockInfrastructureAdapter(LIVE)
    out = rollback_deployment(action, LIVE, infra, 7)
    assert out.applied is True
    assert out.reason_code is None
    assert out.before_revision == "rev18"
    assert out.after_revision == "rev17"
    assert out.evidence_ids == ("MUT-7", "RB-ACT-008-7")
    assert infra.mutations == 1
    assert infra.state.revision == "rev17"


def test_rollback_issues_a_single_restore_call_with_the_token(make_action):
    infra = MockInfrastructureAdapter(LIVE)
    rollback_deployment(make_action(), LIVE, infra, 7)
    assert infra.calls == ("restore_revision",)
    (record,) = infra.mutation_log
    assert (record.revision, record.fencing_token) == ("rev17", 7)


def test_missing_revision_is_no_target_without_any_infra_call():
    """EV-020 : ROLLBACK_FAILED -> applied=False, NO_TARGET, aucun appel à restore_revision."""
    fx = load_fixture("ROLLBACK_FAILED")
    infra = MockInfrastructureAdapter(fx.live_state)
    out = rollback_deployment(fx.approved_action, fx.live_state, infra, 1)
    assert out.applied is False
    assert out.reason_code is ReasonCode.NO_TARGET
    assert infra.calls == ()
    assert infra.mutations == 0


def test_expected_resource_version_is_forwarded_to_the_adapter(make_action):
    """Si la version live diverge de celle attendue, l'adaptateur refuse et l'erreur remonte."""
    infra = MockInfrastructureAdapter(LIVE.model_copy(update={"resource_version": "9999"}))
    with pytest.raises(PreconditionFailedError):
        rollback_deployment(make_action(), LIVE, infra, 1)
    assert infra.mutations == 0


def test_uncertain_adapter_errors_propagate(make_action):
    infra = MockInfrastructureAdapter(LIVE, fail_after=InfraUncertainError("coupure"))
    with pytest.raises(InfraUncertainError):
        rollback_deployment(make_action(), LIVE, infra, 1)
    assert infra.mutations == 1


# --------------------------------------------------------------------------
# Garde-fou : aucun accès shell dans src/a5 (test AST)
# --------------------------------------------------------------------------
_BANNED_MODULES = {"subprocess"}
_BANNED_OS_ATTRS = {"system", "popen"}
_BANNED_CALLS = {"eval", "exec"}


def shell_violations(source: str) -> list[str]:
    """Liste les usages interdits (import subprocess, os.system/popen, eval/exec)."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [f"import {a.name}" for a in node.names if a.name.split(".")[0] in _BANNED_MODULES]
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in _BANNED_MODULES:
                found.append(f"from {node.module} import ...")
            if root == "os":
                found += [f"from os import {a.name}" for a in node.names if a.name in _BANNED_OS_ATTRS]
        elif isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in _BANNED_CALLS:
                found.append(f"{fn.id}()")
            if isinstance(fn, ast.Attribute) and fn.attr in _BANNED_OS_ATTRS | _BANNED_CALLS:
                if isinstance(fn.value, ast.Name) and fn.value.id == "os":
                    found.append(f"os.{fn.attr}()")
    return found


@pytest.mark.parametrize(
    "snippet",
    [
        "import subprocess",
        "import subprocess as sp",
        "from subprocess import run",
        "import os\nos.system('x')",
        "import os\nos.popen('x')",
        "from os import system",
        "eval('1')",
        "exec('x = 1')",
    ],
    ids=["import", "import-as", "from-import", "os.system", "os.popen", "from-os", "eval", "exec"],
)
def test_shell_detector_catches_violations(snippet):
    assert shell_violations(snippet) != []


def test_shell_detector_accepts_clean_code():
    assert shell_violations("import os\nimport sqlite3\nx = os.path.join('a', 'b')") == []


def test_no_shell_imports():
    files = sorted(SRC_DIR.rglob("*.py"))
    assert files, "aucun fichier source trouvé : le garde-fou serait vide"
    offenders = {
        str(p.relative_to(SRC_DIR)): v
        for p in files
        if (v := shell_violations(p.read_text(encoding="utf-8")))
    }
    assert offenders == {}


# --------------------------------------------------------------------------
# Phase 3 : rollback épinglé par digest, reçu de rollback (S04, D-028)
# --------------------------------------------------------------------------
WRONG_DIGEST = "sha256:" + "d" * 64


def test_applied_rollback_chains_mutation_and_receipt_identifiers(make_action):
    out = rollback_deployment(make_action(), LIVE, MockInfrastructureAdapter(LIVE), 7)
    assert out.evidence_ids == ("MUT-7", "RB-ACT-008-7")


def test_rollback_receipt_describes_the_change(make_action, digest_of):
    infra = MockInfrastructureAdapter(LIVE)
    action = make_action()
    receipt = rollback_deployment(action, LIVE, infra, 7).rollback_receipt
    assert receipt is not None
    assert (receipt.receipt_id, receipt.action_id, receipt.target) == ("RB-ACT-008-7", "ACT-008", action.target)
    assert (receipt.before_revision, receipt.after_revision) == ("rev18", "rev17")
    assert (receipt.before_digest, receipt.after_digest) == (digest_of("rev18"), digest_of("rev17"))
    assert (receipt.ready_replicas, receipt.desired_replicas) == (3, 3)
    assert (receipt.resource_version_after, receipt.fencing_token) == (infra.state.resource_version, 7)


def test_rollback_receipt_always_records_the_expected_digest(make_action, digest_of):
    receipt = rollback_deployment(make_action(), LIVE, MockInfrastructureAdapter(LIVE), 1).rollback_receipt
    assert receipt.expected_digest == digest_of("rev17")


def test_pinned_rollback_receipt_records_the_expected_digest(make_action, digest_of):
    action = make_action(rollback_digest=digest_of("rev17"))
    out = rollback_deployment(action, LIVE, MockInfrastructureAdapter(LIVE), 1)
    assert out.applied is True
    assert out.rollback_receipt.expected_digest == out.rollback_receipt.after_digest == digest_of("rev17")


def test_rollback_receipt_reports_what_the_adapter_really_did(make_action, digest_of):
    """EV-021 : le reçu garde l'état observé (digest erroné, replicas non prêts), la vérification tranche ensuite."""
    infra = MockInfrastructureAdapter(LIVE, rollout_override={"image_digest": WRONG_DIGEST, "ready_replicas": 1})
    out = rollback_deployment(make_action(rollback_digest=digest_of("rev17")), LIVE, infra, 1)
    assert out.applied is True
    assert (out.rollback_receipt.after_digest, out.rollback_receipt.ready_replicas) == (WRONG_DIGEST, 1)
    assert out.rollback_receipt.expected_digest == digest_of("rev17")


def test_pinned_digest_different_from_the_revision_writes_nothing(make_action):
    infra = MockInfrastructureAdapter(LIVE)
    out = rollback_deployment(make_action(rollback_digest=WRONG_DIGEST), LIVE, infra, 1)
    assert out.applied is False
    assert out.reason_code is ReasonCode.STALE_TARGET
    assert (out.before_revision, out.after_revision) == ("rev18", None)
    assert (infra.calls, infra.mutations) == ((), 0)


def test_pinned_digest_refusal_has_no_evidence_and_no_receipt(make_action):
    out = rollback_deployment(make_action(rollback_digest=WRONG_DIGEST), LIVE, MockInfrastructureAdapter(LIVE), 1)
    assert (out.evidence_ids, out.rollback_receipt) == ((), None)


def test_pinned_digest_of_a_revision_without_known_digest_writes_nothing(make_action, digest_of):
    live = LIVE.model_copy(update={"revision_digests": {}})
    infra = MockInfrastructureAdapter(live)
    out = rollback_deployment(make_action(rollback_digest=digest_of("rev17")), live, infra, 1)
    assert (out.applied, out.reason_code) == (False, ReasonCode.STALE_TARGET)
    assert (infra.calls, infra.mutations) == ((), 0)


def test_rollback_with_an_empty_digest_table_writes_nothing(make_action):
    """Plus de rollback sans contrôle du contenu (D-029) : table vide + révision présente = refus."""
    live = LIVE.model_copy(update={"revision_digests": {}})
    infra = MockInfrastructureAdapter(live)
    out = rollback_deployment(make_action(), live, infra, 1)
    assert (out.applied, out.reason_code, out.rollback_receipt) == (False, ReasonCode.STALE_TARGET, None)
    assert (infra.calls, infra.mutations) == ((), 0)


def test_missing_revision_wins_over_a_pinned_digest_mismatch(make_action):
    """NO_TARGET (EV-020) précède le contrôle du digest : ni écriture ni reçu."""
    fx = load_fixture("ROLLBACK_FAILED")
    action = make_action("ROLLBACK_FAILED", rollback_digest=WRONG_DIGEST)
    infra = MockInfrastructureAdapter(fx.live_state)
    out = rollback_deployment(action, fx.live_state, infra, 1)
    assert (out.applied, out.reason_code, out.rollback_receipt) == (False, ReasonCode.NO_TARGET, None)
    assert infra.calls == ()


def test_missing_revision_outcome_has_no_receipt():
    fx = load_fixture("ROLLBACK_FAILED")
    out = rollback_deployment(fx.approved_action, fx.live_state, MockInfrastructureAdapter(fx.live_state), 1)
    assert out.rollback_receipt is None
    assert out.evidence_ids == ()
