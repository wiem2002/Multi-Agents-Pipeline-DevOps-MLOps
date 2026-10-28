"""Choix de l'adaptateur au démarrage du service A5 (``A5_INFRA``) : configuration incomplète = démarrage refusé."""

from __future__ import annotations

import importlib.util
import ssl
import sys
from pathlib import Path

import pytest

from a5.adapters.kubernetes import KubernetesInfraAdapter
from a5.adapters.mock import MockInfrastructureAdapter
from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW

_SPEC = importlib.util.spec_from_file_location("api_a5", Path(__file__).resolve().parents[1] / "api_a5.py")
api_a5 = importlib.util.module_from_spec(_SPEC)  # type: ignore[arg-type]
sys.modules["api_a5"] = api_a5
_SPEC.loader.exec_module(api_a5)  # type: ignore[union-attr]

CLOCK = FakeClock(FIXTURE_NOW)


def test_default_is_simulated(monkeypatch) -> None:
    monkeypatch.delenv("A5_INFRA", raising=False)
    infra, mode, _ = api_a5.build_infra(CLOCK)
    assert isinstance(infra, MockInfrastructureAdapter)
    assert mode == "SIMULATED"


def test_kubernetes_is_real(monkeypatch, tmp_path: Path) -> None:
    import a5.adapters.kubernetes as k8s_module

    seen: list[str] = []
    real_context = ssl.create_default_context

    def fake_context(cafile: str):  # le CA de test n'est pas un vrai certificat
        seen.append(cafile)
        return real_context()

    monkeypatch.setattr(k8s_module.ssl, "create_default_context", fake_context)
    (tmp_path / "token").write_text("tok\n", encoding="utf-8")
    (tmp_path / "ca.crt").write_text("x", encoding="utf-8")
    monkeypatch.setenv("A5_INFRA", "kubernetes")
    monkeypatch.setenv("A5_K8S_API", "https://127.0.0.1:6443")
    monkeypatch.setenv("A5_K8S_TOKEN_FILE", str(tmp_path / "token"))
    monkeypatch.setenv("A5_K8S_CA_FILE", str(tmp_path / "ca.crt"))
    monkeypatch.setenv("A5_K8S_NAMESPACES", "agentdeploy-demo, other ")
    infra, mode, label = api_a5.build_infra(CLOCK)
    try:
        assert isinstance(infra, KubernetesInfraAdapter)
        assert mode == "REAL"
        assert "tok" not in label
        assert infra._cfg.namespaces == frozenset({"agentdeploy-demo", "other"})  # noqa: SLF001
        assert infra._cfg.token == "tok"  # noqa: SLF001
        assert seen == [str(tmp_path / "ca.crt")]  # TLS vérifié contre le CA du cluster
    finally:
        infra.close()


@pytest.mark.parametrize("env", [
    {"A5_INFRA": "aws"},
    {"A5_INFRA": "kubernetes", "A5_K8S_TOKEN_FILE": "absent"},
    {"A5_INFRA": "kubernetes", "A5_K8S_API": "http://127.0.0.1:6443", "A5_K8S_TOKEN_FILE": "TOKEN",
     "A5_K8S_CA_FILE": "CA"},
])
def test_incomplete_config_refused(monkeypatch, tmp_path: Path, env: dict) -> None:
    (tmp_path / "token").write_text("tok", encoding="utf-8")
    (tmp_path / "ca.crt").write_text("x", encoding="utf-8")
    for k, v in env.items():
        v = {"TOKEN": str(tmp_path / "token"), "CA": str(tmp_path / "ca.crt")}.get(v, v)
        monkeypatch.setenv(k, v)
    with pytest.raises(ValueError):
        api_a5.build_infra(CLOCK)
