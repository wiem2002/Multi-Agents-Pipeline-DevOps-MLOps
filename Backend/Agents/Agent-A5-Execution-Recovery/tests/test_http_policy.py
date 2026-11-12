"""Client Policy HTTP (intégration) : seule une réponse signée et bien formée compte ; le reste = refus (D-002)."""

from __future__ import annotations

import json

import httpx
import pytest

from a5.fixtures import load_fixture
from a5.http_policy import HttpPolicyService
from a5.policy_client import PolicyDecision, PolicyUnavailableError
from a5.policy_signing import load_secret, sign_decision, verify_signature
from a5.schemas import StopRequest, payload_hash

BASE = "http://127.0.0.1:8605"
SECRET = b"s" * 32
ACTION = load_fixture("AUTH_VALID").approved_action
STOP = StopRequest(action_id="ACT-008", idempotency_key="ACT-008", stop_ref="STOP-1", requested_by="sre-1")


def _service(handler, secret: bytes = SECRET) -> HttpPolicyService:
    return HttpPolicyService(BASE, secret=secret, transport=httpx.MockTransport(handler))


def _signed(decision: str, request: httpx.Request, secret: bytes = SECRET) -> dict:
    body = json.loads(request.content)
    ref = body.get("approval_ref") or body["stop_ref"]
    sig = sign_decision(secret, nonce=body["nonce"], ref=ref, payload_hash=body.get("payload_hash", ""),
                        decision=decision)
    return {"decision": decision, "signature": sig}


def _reply(decision: str, status: int = 200, secret: bytes = SECRET):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=_signed(decision, request, secret))

    return handler


@pytest.mark.parametrize("decision", ["VALID", "REVOKED", "UNKNOWN_REF"])
def test_verify_maps_signed_decisions(decision: str) -> None:
    assert _service(_reply(decision)).verify(ACTION) is PolicyDecision(decision)
    assert _service(_reply(decision)).verify_stop(STOP) is PolicyDecision(decision)


def test_verify_sends_binding_fields_and_fresh_nonce() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        assert str(request.url) == f"{BASE}/policy/verify"
        return httpx.Response(200, json=_signed("VALID", request))

    svc = _service(handler)
    svc.verify(ACTION)
    svc.verify(ACTION)
    first, second = seen
    nonce = first.pop("nonce")
    assert first == {
        "approval_ref": "AUTH-551",
        "action_id": "ACT-008",
        "incident_id": "INC-042",
        "idempotency_key": "ACT-008",
        "payload_hash": payload_hash(ACTION),
    }
    assert len(nonce) == 32
    assert second["nonce"] != nonce


def test_verify_stop_posts_stop_fields() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        assert str(request.url) == f"{BASE}/policy/verify_stop"
        return httpx.Response(200, json=_signed("UNKNOWN_REF", request))

    _service(handler).verify_stop(STOP)
    seen[0].pop("nonce")
    assert seen[0] == {"stop_ref": "STOP-1", "action_id": "ACT-008", "idempotency_key": "ACT-008",
                       "requested_by": "sre-1"}


def _unsigned(decision: object):
    return lambda r: httpx.Response(200, json={"decision": decision})


def _replayed(request: httpx.Request) -> httpx.Response:
    """Réponse VALID signée pour un AUTRE nonce (rejeu d'une réponse capturée)."""
    sig = sign_decision(SECRET, nonce="0" * 32, ref="AUTH-551", payload_hash=payload_hash(ACTION), decision="VALID")
    return httpx.Response(200, json={"decision": "VALID", "signature": sig})


def _flipped(request: httpx.Request) -> httpx.Response:
    """Signature valide de REVOKED, décision réécrite en VALID."""
    return httpx.Response(200, json={**_signed("REVOKED", request), "decision": "VALID"})


@pytest.mark.parametrize(
    "handler",
    [
        _reply("VALID", status=500),
        _reply("VALID", status=404),
        _reply("VALID", secret=b"x" * 32),
        _unsigned("VALID"),
        _unsigned("valid"),
        _unsigned("APPROVED"),
        _unsigned(None),
        _unsigned(True),
        _replayed,
        _flipped,
        lambda r: httpx.Response(200, json={**_signed("VALID", r), "signature": 123}),
        lambda r: httpx.Response(200, content=b"not json"),
        lambda r: httpx.Response(200, json=["VALID"]),
        lambda r: httpx.Response(200, json={}),
        lambda r: httpx.Response(302, headers={"location": "http://evil.test/policy/verify"}),
    ],
    ids=["500", "404", "wrong-secret", "unsigned", "lowercase", "unknown-value", "null", "bool", "replayed",
         "flipped", "sig-not-str", "not-json", "list", "empty", "redirect"],
)
def test_any_doubtful_answer_is_unavailable(handler) -> None:
    svc = _service(handler)
    with pytest.raises(PolicyUnavailableError):
        svc.verify(ACTION)


@pytest.mark.parametrize("exc", [httpx.ConnectError, httpx.ReadTimeout])
def test_network_errors_are_unavailable(exc) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc("down", request=request)

    with pytest.raises(PolicyUnavailableError):
        _service(handler).verify(ACTION)


def test_oversized_answer_cut_while_streaming() -> None:
    class Endless(httpx.SyncByteStream):
        def __init__(self) -> None:
            self.sent = 0

        def __iter__(self):
            while True:
                self.sent += 8192
                yield b"x" * 8192

    stream = Endless()
    with pytest.raises(PolicyUnavailableError):
        _service(lambda r: httpx.Response(200, stream=stream)).verify(ACTION)
    assert stream.sent <= 64 * 1024 + 8192  # lecture interrompue, jamais chargée en entier


def test_environment_proxy_is_ignored(monkeypatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:1")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:1")
    assert _service(_reply("VALID")).verify(ACTION) is PolicyDecision.VALID


@pytest.mark.parametrize(
    "url", ["", "ftp://policy", "policy.local:8605", "http://", "http://policy.example:8605", "http://[::1"]
)
def test_invalid_or_remote_cleartext_url_rejected(url: str) -> None:
    with pytest.raises(ValueError):
        HttpPolicyService(url, secret=SECRET)


@pytest.mark.parametrize("url", ["http://localhost:8605", "http://[::1]:8605", "https://policy.example"])
def test_accepted_urls(url: str) -> None:
    HttpPolicyService(url, secret=SECRET)


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf"), 31, True])
def test_invalid_timeout_rejected(timeout: float) -> None:
    with pytest.raises(ValueError):
        HttpPolicyService(BASE, secret=SECRET, timeout_s=timeout)


@pytest.mark.parametrize("secret", [b"", "s" * 32, None])
def test_secret_required(secret: object) -> None:
    with pytest.raises(ValueError):
        HttpPolicyService(BASE, secret=secret)  # type: ignore[arg-type]


def test_trailing_slash_normalized() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json=_signed("VALID", request))

    HttpPolicyService(BASE + "/", secret=SECRET, transport=httpx.MockTransport(handler)).verify(ACTION)
    assert seen == [f"{BASE}/policy/verify"]


def test_calls_counter() -> None:
    svc = _service(_reply("VALID"))
    svc.verify(ACTION)
    svc.verify_stop(STOP)
    assert svc.calls == 2


@pytest.mark.parametrize("value", [None, "", "x" * 31])
def test_load_secret_too_short(value: str | None) -> None:
    with pytest.raises(ValueError):
        load_secret(value)


def test_load_secret_and_signature_roundtrip() -> None:
    secret = load_secret("k" * 40)
    sig = sign_decision(secret, nonce="n", ref="r", payload_hash="h", decision="VALID")
    assert verify_signature(secret, sig, nonce="n", ref="r", payload_hash="h", decision="VALID")
    assert not verify_signature(secret, sig, nonce="n", ref="r", payload_hash="h", decision="REVOKED")
    assert not verify_signature(secret, None, nonce="n", ref="r", payload_hash="h", decision="VALID")
