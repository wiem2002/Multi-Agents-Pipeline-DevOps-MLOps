"""Correctifs des revues du LLM conseiller (D-039) — tests écrits avant le code (RED).

- un contexte canary impossible à construire (valeur hors bornes) ne fait jamais planter le canary : décision
  déterministe (``None`` → ``LLM-UNAVAILABLE``) ;
- un LLM trop lent est abandonné après le délai : décision déterministe, le canary n'est jamais gelé ;
- l'adaptateur réel refuse tout fichier de poids pickle (``.bin``) : safetensors seulement.

Revue de code du commit 5a6d149 :
- (1) un seul appel LLM à la fois : tant qu'une génération abandonnée tourne encore, aucune nouvelle n'est lancée ;
- (2) ``LLM-UNAVAILABLE`` n'apparaît qu'une fois par exécution (budget de 64 preuves) ;
- (3) ``explain()`` est borné par le même délai : LLM trop lent → gabarit ;
- (4) ``FakeLlmAdvisor`` se comporte comme l'adaptateur réel : sortie invalide → ``ValueError``.

Revue de sécurité de la phase 8 (adaptateur réel) :
- chargement **hors ligne** (``local_files_only=True``) : un dossier de modèle incomplet ne déclenche aucun réseau ;
- dossier sans ``*.safetensors`` refusé ; en-tête safetensors vérifié (un pickle renommé est refusé).
"""

from __future__ import annotations

import sys
import threading
import time

import pytest

import a5.playbooks as playbooks
from a5.llm import CanaryAdvice, CanaryContext, FakeLlmAdvisor, GuardedAdvisor, ReportContext
from a5.schemas import OperationStatus
from test_llm import HEALTHY, RaisingAdvisor, WrongTypeAdvisor


def ctx() -> CanaryContext:
    return CanaryContext(
        step_percent=5, next_percent=20, monitor_sec=60, samples=60, requests=600,
        error_rate=0.004, p95_ms=320.0, max_error_rate=0.01, max_p95_ms=500.0,
    )


def test_an_invalid_context_falls_back_to_the_deterministic_decision():
    def build():
        return CanaryContext(
            step_percent=5, next_percent=20, monitor_sec=60, samples=60, requests=600,
            error_rate=2.0, p95_ms=320.0, max_error_rate=0.01, max_p95_ms=500.0,  # hors bornes
        )

    advisor = FakeLlmAdvisor("PAUSE")
    assert playbooks._consult_advisor(advisor, build) is None
    assert advisor.calls == []  # jamais consulté avec un contexte invalide


def test_a_valid_context_is_passed_to_the_advisor():
    advisor = FakeLlmAdvisor("PAUSE")
    advice = playbooks._consult_advisor(advisor, ctx)
    assert isinstance(advice, CanaryAdvice) and advice.decision == "PAUSE"


def test_a_slow_llm_is_abandoned_after_the_timeout():
    release = threading.Event()

    class Slow:
        def advise_canary(self, c):
            release.wait(5)  # simule un LLM bloqué
            return CanaryAdvice(decision="PAUSE", rationale="trop tard")

    started = time.perf_counter()
    try:
        assert playbooks._consult_advisor(GuardedAdvisor(Slow(), timeout_s=0.05), ctx) is None
        assert time.perf_counter() - started < 2
    finally:
        release.set()


def test_the_llm_timeout_is_bounded():
    assert 0 < playbooks.LLM_TIMEOUT_S <= 30


def test_the_real_adapter_refuses_pickle_weights(tmp_path):
    from a5.adapters.hf_llm import ensure_safetensors_only

    (tmp_path / "model.safetensors").write_bytes(safetensors_bytes())
    ensure_safetensors_only(tmp_path)  # accepté
    (tmp_path / "pytorch_model.bin").write_bytes(b"x")
    with pytest.raises(ValueError):
        ensure_safetensors_only(tmp_path)


# --------------------------------------------------------------------------
# Revue de code du commit 5a6d149
# --------------------------------------------------------------------------
class Blocking:
    """Advisor de test bloqué jusqu'à ``release`` ; compte les appels réellement lancés."""

    def __init__(self) -> None:
        self.release = threading.Event()
        self.finished = threading.Event()
        self.calls: list[str] = []

    def advise_canary(self, c):
        self.calls.append("advise_canary")
        self.release.wait(5)
        self.finished.set()
        return CanaryAdvice(decision="CONTINUE", rationale="ok")

    def write_report(self, c):
        self.calls.append("write_report")
        self.release.wait(5)
        self.finished.set()
        return "Rapport tardif."


def report_ctx() -> ReportContext:
    return ReportContext(action_id="act-1", status=OperationStatus.RECOVERED)


def test_a_busy_llm_is_not_called_again_until_the_previous_call_ends():
    slow = Blocking()
    guard = GuardedAdvisor(slow, timeout_s=0.05)
    try:
        assert guard.advise_canary(ctx()) is None  # délai dépassé, génération encore en cours
        started = time.perf_counter()
        assert guard.advise_canary(ctx()) is None  # occupé : refus immédiat, aucun nouvel appel
        assert guard.write_report(report_ctx()) is None
        assert time.perf_counter() - started < 0.05
        assert slow.calls == ["advise_canary"]
    finally:
        slow.release.set()
    assert guard.wait_idle(5)
    advice = guard.advise_canary(ctx())
    assert isinstance(advice, CanaryAdvice) and advice.decision == "CONTINUE"
    assert slow.calls == ["advise_canary", "advise_canary"]


def test_the_guard_never_raises_and_rejects_foreign_types():
    assert GuardedAdvisor(RaisingAdvisor()).advise_canary(ctx()) is None
    assert GuardedAdvisor(RaisingAdvisor()).write_report(report_ctx()) is None
    assert GuardedAdvisor(WrongTypeAdvisor(advice="PAUSE")).advise_canary(ctx()) is None
    assert GuardedAdvisor(FakeLlmAdvisor(report="   ")).write_report(report_ctx()) is None
    assert GuardedAdvisor(FakeLlmAdvisor(report="  Texte.\n")).write_report(report_ctx()) == "Texte."


def test_the_guard_timeout_is_bounded():
    with pytest.raises(ValueError):
        GuardedAdvisor(FakeLlmAdvisor(), timeout_s=0)
    with pytest.raises(ValueError):
        GuardedAdvisor(FakeLlmAdvisor(), timeout_s=31)


def test_a_canary_never_stacks_llm_calls(make_canary_env):
    slow = Blocking()
    env = make_canary_env(metrics=HEALTHY, advisor=GuardedAdvisor(slow, timeout_s=0.05))
    try:
        result = env.execute()
    finally:
        slow.release.set()
    assert result.status is OperationStatus.RECOVERED
    assert slow.calls == ["advise_canary"]  # 2e palier : LLM encore occupé, pas de 2e génération
    assert result.evidence_ids.count("LLM-UNAVAILABLE") == 1


def test_llm_unavailable_is_recorded_once_per_run(make_canary_env):
    advisor = FakeLlmAdvisor("PAUSE", fail=True)
    result = make_canary_env(metrics=HEALTHY, advisor=advisor).execute()
    assert advisor.calls == ["advise_canary", "advise_canary"]  # consulté à chaque palier non final
    assert result.evidence_ids.count("LLM-UNAVAILABLE") == 1


def test_the_executor_wraps_a_raw_advisor_once(make_canary_env):
    env = make_canary_env(metrics=HEALTHY, advisor=FakeLlmAdvisor())
    assert isinstance(env.executor._advisor, GuardedAdvisor)
    guard = GuardedAdvisor(FakeLlmAdvisor())
    assert make_canary_env(metrics=HEALTHY, advisor=guard).executor._advisor is guard


def test_explain_falls_back_to_the_template_when_the_llm_is_too_slow(make_canary_env):
    slow = Blocking()
    env = make_canary_env(metrics=HEALTHY, advisor=GuardedAdvisor(slow, timeout_s=0.05))
    slow.release.set()  # le canary consulte normalement
    result = env.execute()
    slow.release.clear()
    slow.finished.clear()
    try:
        started = time.perf_counter()
        report = env.executor.explain(result)
        assert time.perf_counter() - started < 2
    finally:
        slow.release.set()
    assert report.source == "TEMPLATE"


def test_the_fake_advisor_raises_on_invalid_raw_output_like_the_real_adapter():
    with pytest.raises(ValueError):
        FakeLlmAdvisor(raw="je ne sais pas").advise_canary(ctx())


# --------------------------------------------------------------------------
# Revue de sécurité de la phase 8 (adaptateur réel)
# --------------------------------------------------------------------------
def safetensors_bytes(header: bytes = b'{"__metadata__":{}}') -> bytes:
    """Fichier safetensors minimal : longueur de l'en-tête (8 octets, petit-boutiste) + en-tête JSON."""
    return len(header).to_bytes(8, "little") + header


def test_a_directory_without_safetensors_is_refused(tmp_path):
    from a5.adapters.hf_llm import ensure_safetensors_only

    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_safetensors_only(tmp_path)


@pytest.mark.parametrize(
    "content",
    [b"", b"x", b"\x80\x04\x95" + b"\x00" * 20, (10**12).to_bytes(8, "little") + b"{}", safetensors_bytes(b"[]")],
    ids=["empty", "too-short", "pickle-renamed", "absurd-length", "not-an-object"],
)
def test_a_safetensors_file_with_an_invalid_header_is_refused(tmp_path, content):
    from a5.adapters.hf_llm import ensure_safetensors_only

    (tmp_path / "model.safetensors").write_bytes(content)
    with pytest.raises(ValueError):
        ensure_safetensors_only(tmp_path)


def test_a_valid_safetensors_header_is_accepted(tmp_path):
    from a5.adapters.hf_llm import ensure_safetensors_only

    (tmp_path / "model.safetensors").write_bytes(safetensors_bytes())
    ensure_safetensors_only(tmp_path)


def test_the_real_adapter_never_downloads(tmp_path, monkeypatch):
    """Tokenizer, modèle et LoRA sont chargés avec ``local_files_only=True`` : jamais de réseau (faux modules)."""
    import types

    from a5.adapters.hf_llm import LocalHfAdvisor

    seen: list[tuple[str, dict]] = []

    class _Model:
        def to(self, device):
            return self

        def eval(self):
            return self

    def loader(name):
        def from_pretrained(*args, **kwargs):  # (chemin) ou (modèle, chemin) pour PEFT
            seen.append((name, kwargs))
            return _Model()

        return types.SimpleNamespace(from_pretrained=from_pretrained)

    torch = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False), float16="f16", float32="f32")
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(
        sys.modules, "transformers",
        types.SimpleNamespace(AutoTokenizer=loader("tokenizer"), AutoModelForCausalLM=loader("model")),
    )
    monkeypatch.setitem(sys.modules, "peft", types.SimpleNamespace(PeftModel=loader("lora")))
    for d in ("base", "lora"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "model.safetensors").write_bytes(safetensors_bytes())
    LocalHfAdvisor(tmp_path / "base", tmp_path / "lora")
    assert [name for name, _ in seen] == ["tokenizer", "model", "lora"]
    assert all(kwargs.get("local_files_only") is True for _, kwargs in seen)


# --------------------------------------------------------------------------
# Point ouvert de D-040 : rapport rédigé sans l'adaptateur LoRA
# --------------------------------------------------------------------------
def fake_hf_advisor(tmp_path, monkeypatch, *, lora: bool, generate=None):
    """``LocalHfAdvisor`` sur faux modules ; ``generate`` note si l'adaptateur était actif à chaque appel."""
    import contextlib
    import types

    from a5.adapters.hf_llm import LocalHfAdvisor

    class _Model:
        adapter_enabled = True

        def to(self, device):
            return self

        def eval(self):
            return self

    class _PeftModel(_Model):
        @contextlib.contextmanager
        def disable_adapter(self):
            self.adapter_enabled = False
            try:
                yield
            finally:
                self.adapter_enabled = True

    def loader(model_cls):
        return types.SimpleNamespace(from_pretrained=lambda *args, **kwargs: model_cls())

    torch = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False), float16="f16", float32="f32")
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(
        sys.modules, "transformers",
        types.SimpleNamespace(AutoTokenizer=loader(_Model), AutoModelForCausalLM=loader(_Model)),
    )
    monkeypatch.setitem(sys.modules, "peft", types.SimpleNamespace(PeftModel=loader(_PeftModel)))
    for d in ("base", "lora"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "model.safetensors").write_bytes(safetensors_bytes())
    advisor = LocalHfAdvisor(tmp_path / "base", tmp_path / "lora" if lora else None)
    adapter_states: list[bool] = []

    def recording_generate(prompt, max_new_tokens):
        adapter_states.append(advisor._model.adapter_enabled)
        if generate is not None:
            return generate(prompt, max_new_tokens)
        return '{"decision": "PAUSE", "rationale": "prudence"}'

    monkeypatch.setattr(advisor, "generate", recording_generate)
    return advisor, adapter_states


def test_the_report_is_written_with_the_lora_adapter_disabled(tmp_path, monkeypatch):
    """La LoRA, apprise sur des réponses canary courtes, appauvrit la rédaction : le rapport s'en passe."""
    advisor, states = fake_hf_advisor(tmp_path, monkeypatch, lora=True)
    advisor.write_report(report_ctx())
    assert states == [False]
    assert advisor._model.adapter_enabled is True  # adaptateur réactivé après le rapport


def test_the_canary_advice_keeps_the_lora_adapter(tmp_path, monkeypatch):
    advisor, states = fake_hf_advisor(tmp_path, monkeypatch, lora=True)
    advisor.advise_canary(ctx())
    advisor.write_report(report_ctx())
    advisor.advise_canary(ctx())
    assert states == [True, False, True]


def test_without_lora_the_report_uses_the_base_model_unchanged(tmp_path, monkeypatch):
    """Sans adaptateur, aucun ``disable_adapter`` n'est appelé (le modèle de base n'en a pas)."""
    advisor, states = fake_hf_advisor(tmp_path, monkeypatch, lora=False)
    advisor.write_report(report_ctx())
    assert states == [True]


def test_the_adapter_is_re_enabled_when_the_report_generation_fails(tmp_path, monkeypatch):
    def failing(prompt, max_new_tokens):
        raise RuntimeError("panne de génération")

    advisor, _ = fake_hf_advisor(tmp_path, monkeypatch, lora=True, generate=failing)
    with pytest.raises(RuntimeError):
        advisor.write_report(report_ctx())
    assert advisor._model.adapter_enabled is True


def test_a_concurrent_canary_advice_never_runs_while_the_adapter_is_disabled(tmp_path, monkeypatch):
    """Revues (MEDIUM) : sans ``GuardedAdvisor``, deux threads sur le même adaptateur restent sérialisés."""
    report_started = threading.Event()
    release_report = threading.Event()

    def slow_report_then_json(prompt, max_new_tokens):
        if not report_started.is_set():
            report_started.set()
            assert release_report.wait(5)
        return '{"decision": "PAUSE", "rationale": "prudence"}'

    advisor, states = fake_hf_advisor(tmp_path, monkeypatch, lora=True, generate=slow_report_then_json)
    report = threading.Thread(target=advisor.write_report, args=(report_ctx(),))
    report.start()
    assert report_started.wait(5)
    canary = threading.Thread(target=advisor.advise_canary, args=(ctx(),))
    canary.start()
    canary.join(0.2)
    assert canary.is_alive()  # attend la fin du rapport au lieu de tourner sans LoRA
    release_report.set()
    report.join(5)
    canary.join(5)
    assert states == [False, True]
