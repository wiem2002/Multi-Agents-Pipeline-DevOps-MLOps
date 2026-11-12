"""Adaptateur Kubernetes (I2) contre une fausse API Kubernetes (MockTransport) : aucun réseau, aucun cluster."""

from __future__ import annotations

import copy
import json
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from a5.adapters.base import (
    AccessDeniedError,
    DryRunUnsupportedError,
    InfraPermanentError,
    InfraTransientError,
    InfraUncertainError,
    PreconditionFailedError,
    StaleFencingTokenError,
    TargetNotFoundError,
)
from a5.adapters.kubernetes import FENCING_ANNOTATION, KubernetesConfig, KubernetesInfraAdapter
from a5.audit import JsonlAuditSink
from a5.clock import FakeClock
from a5.executor import Executor
from a5.fixtures import FIXTURE_NOW
from a5.policy_client import FakePolicyService
from a5.schemas import Target, parse_approved_action
from a5.store import SqliteStateStore
from a5.verifier import NoTelemetryVerifier

NS, DEP = "agentdeploy-demo", "prediction-api"
D1, D2 = "sha256:" + "1" * 64, "sha256:" + "2" * 64
IMG = "registry.example/prediction-api@{}"
TARGET = Target(env="staging", namespace=NS, deployment=DEP, revision="current")
TOKEN = "sa-token-xyz"


def _template(digest: str, hash_: str | None = None) -> dict[str, Any]:
    labels = {"app": DEP}
    if hash_:
        labels["pod-template-hash"] = hash_
    return {"metadata": {"labels": labels}, "spec": {"containers": [{"name": "api", "image": IMG.format(digest)}]}}


class FakeKubeApi:
    """API minimale : GET/PUT Deployment, GET ReplicaSets ; contrôleur instantané sauf ``slow``."""

    def __init__(self) -> None:
        self.dep: dict[str, Any] = {
            "metadata": {"name": DEP, "namespace": NS, "uid": "uid-dep-1", "resourceVersion": "100", "generation": 2,
                         "annotations": {"deployment.kubernetes.io/revision": "2"}},
            "spec": {"replicas": 2, "selector": {"matchLabels": {"app": DEP}}, "template": _template(D2)},
            "status": _done_status(2),
        }
        self.rsets: list[dict[str, Any]] = [self._rs("aaa111", D1, 1), self._rs("bbb222", D2, 2),
                                            self._foreign_rs()]
        self.puts: list[dict[str, Any]] = []
        self.fail: dict[str, Any] = {}  # "GET" / "PUT" → code HTTP ou exception
        self.fail_get_after_put: int | None = None
        self.put_status = 200
        self.slow = False
        self.deadline_exceeded = False
        self.auth: list[str] = []

    def _rs(self, hash_: str, digest: str, number: int) -> dict[str, Any]:
        return {"metadata": {"name": f"{DEP}-{hash_}", "labels": {"app": DEP, "pod-template-hash": hash_},
                             "annotations": {"deployment.kubernetes.io/revision": str(number)},
                             "ownerReferences": [{"uid": "uid-dep-1", "kind": "Deployment", "controller": True}]},
                "spec": {"template": _template(digest, hash_)}}

    @staticmethod
    def _foreign_rs() -> dict[str, Any]:
        return {"metadata": {"name": "other", "labels": {"app": DEP, "pod-template-hash": "zzz"},
                             "annotations": {"deployment.kubernetes.io/revision": "9"},
                             "ownerReferences": [{"uid": "uid-autre"}]}}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.auth.append(request.headers.get("authorization", ""))
        injected = self.fail.get(request.method)
        if isinstance(injected, int):
            return httpx.Response(injected, json={"kind": "Status"})
        if injected is not None:
            raise injected("panne injectée", request=request)
        if request.method == "GET" and self.puts and self.fail_get_after_put is not None:
            return httpx.Response(self.fail_get_after_put, json={})
        path = request.url.path
        if path == f"/apis/apps/v1/namespaces/{NS}/replicasets":
            assert parse_qs(request.url.query.decode())["labelSelector"] == ["app=prediction-api"]
            return httpx.Response(200, json={"items": self.rsets})
        if path != f"/apis/apps/v1/namespaces/{NS}/deployments/{DEP}":
            return httpx.Response(404, json={})
        if request.method == "GET":
            return httpx.Response(200, json=self.dep)
        body = json.loads(request.content)
        self.puts.append(body)
        if body["metadata"]["resourceVersion"] != self.dep["metadata"]["resourceVersion"]:
            return httpx.Response(409, json={"reason": "Conflict"})
        self._apply(body)
        return httpx.Response(self.put_status, json=self.dep)

    def _apply(self, body: dict[str, Any]) -> None:
        tpl = body["spec"]["template"]
        meta = self.dep["metadata"]
        meta["resourceVersion"] = str(int(meta["resourceVersion"]) + 1)
        meta["generation"] += 1
        meta["annotations"] = dict(body["metadata"]["annotations"])
        self.dep["spec"]["template"] = tpl
        owned = [rs for rs in self.rsets if rs["metadata"]["ownerReferences"][0]["uid"] == "uid-dep-1"]
        nxt = max(int(rs["metadata"]["annotations"]["deployment.kubernetes.io/revision"]) for rs in owned) + 1
        for rs in owned:  # Kubernetes réadopte la ReplicaSet de même modèle et la renumérote
            stripped = copy.deepcopy(rs["spec"]["template"])
            stripped["metadata"]["labels"].pop("pod-template-hash")
            if stripped == tpl:
                rs["metadata"]["annotations"]["deployment.kubernetes.io/revision"] = str(nxt)
        meta["annotations"]["deployment.kubernetes.io/revision"] = str(nxt)
        if self.deadline_exceeded:
            self.dep["status"] = {"observedGeneration": meta["generation"], "replicas": 3, "updatedReplicas": 1,
                                  "availableReplicas": 2, "readyReplicas": 2,
                                  "conditions": [{"type": "Progressing", "reason": "ProgressDeadlineExceeded"}]}
        elif self.slow:  # nouveaux pods créés, anciens encore là : readyReplicas = 2 trompeur
            self.dep["status"] = {"observedGeneration": meta["generation"], "replicas": 4, "updatedReplicas": 2,
                                  "availableReplicas": 2, "readyReplicas": 2}
        else:
            self.dep["status"] = _done_status(meta["generation"])


def _done_status(generation: int) -> dict[str, Any]:
    return {"observedGeneration": generation, "replicas": 2, "updatedReplicas": 2, "availableReplicas": 2,
            "readyReplicas": 2}


@pytest.fixture
def ca(tmp_path: Path) -> Path:
    p = tmp_path / "ca.crt"
    p.write_text("-----BEGIN CERTIFICATE-----\n", encoding="utf-8")
    return p


def _cfg(ca: Path, **kw: Any) -> KubernetesConfig:
    args = {"api_url": "https://127.0.0.1:6443", "token": TOKEN, "ca_file": ca, "env": "staging",
            "namespaces": frozenset({NS}), "rollout_timeout_s": 5.0, **kw}
    return KubernetesConfig(**args)


@pytest.fixture
def api() -> FakeKubeApi:
    return FakeKubeApi()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(FIXTURE_NOW)


@pytest.fixture
def k8s(api: FakeKubeApi, ca: Path, clock: FakeClock) -> KubernetesInfraAdapter:
    return KubernetesInfraAdapter(_cfg(ca), clock, transport=httpx.MockTransport(api))


def test_read_target_maps_replicasets_to_revisions(k8s: KubernetesInfraAdapter, api: FakeKubeApi) -> None:
    st = k8s.read_target(TARGET)
    assert st.revision == "rs-bbb222"
    assert st.available_revisions == ("rs-aaa111", "rs-bbb222")  # ReplicaSet étrangère ignorée
    assert st.revision_digests == {"rs-aaa111": D1, "rs-bbb222": D2}
    assert st.image_digest == D2
    assert (st.uid, st.resource_version) == ("uid-dep-1", "100")
    assert (st.ready_replicas, st.desired_replicas) == (2, 2)
    assert api.auth[0] == f"Bearer {TOKEN}"


def test_rollback_is_real_put_with_template_rv_and_fencing(k8s: KubernetesInfraAdapter, api: FakeKubeApi) -> None:
    after = k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=7, expected_resource_version="100",
                                 expected_digest=D1)
    (put,) = api.puts
    assert put["metadata"]["resourceVersion"] == "100"
    assert put["metadata"]["annotations"][FENCING_ANNOTATION] == "7"
    assert put["spec"]["template"] == _template(D1)  # sans le label pod-template-hash
    assert "status" not in put
    # La ReplicaSet réadoptée est renumérotée (3) mais garde son identité rs-aaa111.
    assert after.revision == "rs-aaa111"
    assert after.image_digest == D1
    assert after.available_revisions == ("rs-bbb222", "rs-aaa111")
    assert after.ready_replicas == 2


@pytest.mark.parametrize(
    ("kwargs", "exc"),
    [
        ({"expected_resource_version": "99"}, PreconditionFailedError),
        ({"expected_digest": D2}, PreconditionFailedError),
    ],
)
def test_preconditions_refuse_without_write(k8s, api, kwargs, exc) -> None:
    args = {"fencing_token": 1, "expected_resource_version": "100", "expected_digest": D1, **kwargs}
    with pytest.raises(exc):
        k8s.restore_revision(TARGET, "rs-aaa111", **args)
    assert api.puts == []


def test_unknown_revision_refused(k8s, api) -> None:
    with pytest.raises(PreconditionFailedError):
        k8s.restore_revision(TARGET, "rs-zzz", fencing_token=1, expected_resource_version=None)
    assert api.puts == []


@pytest.mark.parametrize("stored", ["9", "abc", "-1"])
def test_stale_or_invalid_fencing_token_refused(k8s, api, stored) -> None:
    api.dep["metadata"]["annotations"][FENCING_ANNOTATION] = stored
    with pytest.raises(StaleFencingTokenError):
        k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=8, expected_resource_version="100",
                             expected_digest=D1)
    assert api.puts == []


def test_rollback_without_expected_digest_refused(k8s, api) -> None:
    with pytest.raises(PreconditionFailedError):
        k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version="100")
    assert api.puts == []


@pytest.mark.parametrize("ref", [
    {"uid": "uid-dep-1"},
    {"uid": "uid-dep-1", "kind": "Deployment", "controller": False},
    {"uid": "uid-dep-1", "kind": "StatefulSet", "controller": True},
])
def test_replicaset_not_controlled_by_deployment_is_ignored(k8s, api, ref) -> None:
    """Revue sécurité I2 : une ReplicaSet forgée par un tiers n'est jamais une révision du Deployment."""
    api.rsets[0]["metadata"]["ownerReferences"] = [ref]
    assert "rs-aaa111" not in k8s.read_target(TARGET).available_revisions
    with pytest.raises(PreconditionFailedError):
        k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version="100",
                             expected_digest=D1)
    assert api.puts == []


@pytest.mark.parametrize("tamper", [
    lambda c, s: c.update({"securityContext": {"privileged": True}}),
    lambda c, s: c.update({"env": [{"name": "X", "value": "1"}]}),
    lambda c, s: s.update({"serviceAccountName": "admin"}),
    lambda c, s: s.update({"volumes": [{"name": "h", "hostPath": {"path": "/"}}]}),
])
def test_target_template_differing_beyond_image_refused(k8s, api, tamper) -> None:
    """Revue sécurité I2 : même image épinglée, mais modèle piégé → aucun PUT."""
    spec = api.rsets[0]["spec"]["template"]["spec"]
    tamper(spec["containers"][0], spec)
    with pytest.raises(PreconditionFailedError):
        k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version="100",
                             expected_digest=D1)
    assert api.puts == []


def test_invalid_target_name_never_called(k8s, api) -> None:
    bad = Target.model_construct(env="staging", namespace=NS, deployment="../secrets", revision="current")
    with pytest.raises(TargetNotFoundError):
        k8s.read_target(bad)
    assert api.auth == []


def test_concurrent_write_gives_409(k8s, api) -> None:
    def racing(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            api.dep["metadata"]["resourceVersion"] = "101"  # écriture concurrente entre lecture et PUT
        return api(request)

    adapter = KubernetesInfraAdapter(k8s._cfg, k8s._clock, transport=httpx.MockTransport(racing))  # noqa: SLF001
    with pytest.raises(PreconditionFailedError):
        adapter.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version="100",
                                 expected_digest=D1)
    assert len(api.puts) == 1  # le PUT est parti mais l'API l'a refusé (409)


@pytest.mark.parametrize(
    ("method", "failure", "exc"),
    [
        ("PUT", 403, AccessDeniedError),
        ("PUT", 401, AccessDeniedError),
        ("PUT", 429, InfraTransientError),
        ("PUT", 500, InfraUncertainError),
        ("PUT", 503, InfraUncertainError),
        ("PUT", 422, InfraPermanentError),
        ("PUT", httpx.ReadTimeout, InfraUncertainError),
        ("PUT", httpx.RemoteProtocolError, InfraUncertainError),
        ("PUT", httpx.ConnectError, InfraTransientError),
        ("GET", 404, TargetNotFoundError),
        ("GET", 503, InfraTransientError),
        ("GET", httpx.ReadTimeout, InfraTransientError),
        ("GET", 403, AccessDeniedError),
    ],
)
def test_error_classification(k8s, api, method, failure, exc) -> None:
    api.fail[method] = failure
    with pytest.raises(exc):
        k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version="100",
                             expected_digest=D1)


def test_uncertain_is_not_a_permanent_error() -> None:
    """Sûreté : un effet incertain ne doit jamais être confondu avec « certainement non appliqué »."""
    assert not issubclass(InfraUncertainError, InfraPermanentError)


@pytest.mark.parametrize("target", [
    Target(env="prod", namespace=NS, deployment=DEP, revision="current"),
    Target(env="staging", namespace="kube-system", deployment=DEP, revision="current"),
])
def test_out_of_scope_target_never_called(k8s, api, target) -> None:
    with pytest.raises(TargetNotFoundError):
        k8s.read_target(target)
    with pytest.raises(TargetNotFoundError):
        k8s.restore_revision(target, "rs-aaa111", fencing_token=1, expected_resource_version=None)
    assert api.auth == []


def test_unpinned_image_has_no_digest(k8s, api) -> None:
    api.rsets[0]["spec"]["template"]["spec"]["containers"][0]["image"] = "registry.example/prediction-api:v1"
    assert "rs-aaa111" not in k8s.read_target(TARGET).revision_digests
    with pytest.raises(PreconditionFailedError):
        k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version=None, expected_digest=D1)


def test_two_containers_have_no_digest(k8s, api) -> None:
    api.rsets[0]["spec"]["template"]["spec"]["containers"].append({"name": "side", "image": IMG.format(D2)})
    assert "rs-aaa111" not in k8s.read_target(TARGET).revision_digests


def test_slow_rollout_never_reported_complete(k8s, api, clock) -> None:
    """Revue I2 : readyReplicas compte aussi les anciens pods ; un rollout inachevé n'est jamais « prêt »."""
    api.slow = True
    start = clock.now()
    after = k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version="100",
                                 expected_digest=D1)
    assert clock.now() - start >= timedelta(seconds=5)  # échéance atteinte, sans attente réelle
    assert after.revision == "rs-aaa111"
    assert after.ready_replicas < after.desired_replicas  # jamais présenté comme réussi


def test_progress_deadline_exceeded_returns_early_not_ready(k8s, api, clock) -> None:
    api.deadline_exceeded = True
    start = clock.now()
    after = k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version="100",
                                 expected_digest=D1)
    assert clock.now() == start  # sortie immédiate
    assert after.ready_replicas < after.desired_replicas


@pytest.mark.parametrize("code", [503, 403, 404])
def test_read_failure_after_successful_put_is_uncertain(k8s, api, code) -> None:
    """Revue I2 : l'écriture est faite ; une lecture ratée ensuite ne doit jamais dire « non appliqué »."""
    api.fail_get_after_put = code
    with pytest.raises(InfraUncertainError):
        k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version="100",
                             expected_digest=D1)
    assert len(api.puts) == 1


def test_unexpected_2xx_on_write_is_uncertain(k8s, api) -> None:
    api.put_status = 201
    with pytest.raises(InfraUncertainError):
        k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version="100",
                             expected_digest=D1)


def test_missing_expected_resource_version_refused(k8s, api) -> None:
    with pytest.raises(PreconditionFailedError):
        k8s.restore_revision(TARGET, "rs-aaa111", fencing_token=1, expected_resource_version=None,
                             expected_digest=D1)
    assert api.puts == []


def test_deployment_without_uid_refused(k8s, api) -> None:
    del api.dep["metadata"]["uid"]
    with pytest.raises(InfraPermanentError):
        k8s.read_target(TARGET)


def test_unicode_digit_revision_annotation_ignored(k8s, api) -> None:
    api.rsets[0]["metadata"]["annotations"]["deployment.kubernetes.io/revision"] = "²"
    assert k8s.read_target(TARGET).revision == "rs-bbb222"


@pytest.mark.parametrize("call", [
    lambda a: a.deploy_image(TARGET, D1, fencing_token=1, expected_resource_version=None, expected_uid="u"),
    lambda a: a.apply_config(TARGET, D1, fencing_token=1, expected_resource_version=None, expected_config_digest=D1),
    lambda a: a.restart_rollout(TARGET, fencing_token=1, expected_resource_version=None, expected_config_digest=D1),
    lambda a: a.set_traffic(TARGET, 10, image_digest=D1, fencing_token=1),
    lambda a: a.read_snapshot("snap"),
])
def test_unsupported_mutations_refused_without_call(k8s, api, call) -> None:
    with pytest.raises(InfraPermanentError):
        call(k8s)
    assert api.auth == []


def test_dry_run_unsupported(k8s) -> None:
    with pytest.raises(DryRunUnsupportedError):
        k8s.server_dry_run(TARGET, {})


@pytest.mark.parametrize("kw", [
    {"api_url": "http://127.0.0.1:6443"}, {"api_url": "https://"}, {"token": ""}, {"token": "a b"},
    {"namespaces": frozenset()}, {"timeout_s": 0}, {"rollout_timeout_s": float("inf")}, {"timeout_s": True},
])
def test_config_validation(ca: Path, kw: dict) -> None:
    with pytest.raises(ValueError):
        _cfg(ca, **kw)


def test_config_requires_ca_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        _cfg(tmp_path / "absent.crt")


def test_token_not_in_repr(ca: Path) -> None:
    assert TOKEN not in repr(_cfg(ca))


def test_oversized_response(k8s, api) -> None:
    api.rsets.extend([{"metadata": {"name": "x" * 1024}} for _ in range(6000)])
    with pytest.raises(InfraPermanentError):
        k8s.read_target(TARGET)


def test_executor_end_to_end_on_fake_cluster(k8s, api, clock, tmp_path) -> None:
    """Le vrai exécuteur A5 (porte, préflight, playbook, audit) pilote l'adaptateur Kubernetes."""
    live = k8s.read_target(TARGET)
    action = parse_approved_action({
        "schema_version": "1.0", "incident_id": "INC-042", "action_id": "ACT-K8S-1",
        "action_type": "ROLLBACK_DEPLOYMENT",
        "target": {"env": "staging", "namespace": NS, "deployment": DEP, "revision": "rs-aaa111"},
        "approval_ref": "AUTH-551", "approval_expires_at": "2026-10-16T18:00:00Z",
        "expected_current_revision": live.revision, "idempotency_key": "ACT-K8S-1", "max_duration_s": 120,
        "rollback_revision": "rs-aaa111", "rollback_digest": D1, "playbook_id": "rollback_deployment",
        "scope": {"envs": ["staging"], "namespaces": [NS], "max_targets": 1},
        "expected_uid": live.uid, "expected_resource_version": live.resource_version,
    })
    store = SqliteStateStore(tmp_path / "state.db")
    try:
        ex = Executor(policy=FakePolicyService(), infra=k8s, store=store, audit=JsonlAuditSink(tmp_path),
                      clock=clock, verifier=NoTelemetryVerifier())
        result = ex.execute(action)
        again = ex.execute(action)  # idempotence : aucune 2e écriture
    finally:
        store.close()
    assert result.status.value == "HUMAN_REVIEW"
    assert (result.before_revision, result.after_revision) == ("rs-bbb222", "rs-aaa111")
    assert again.status == result.status
    assert len(api.puts) == 1
