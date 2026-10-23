"""Adaptateur LLM local (Hugging Face) du port ``LlmAdvisor`` (D-039).

Imports **paresseux** de torch / transformers / peft : importer ce module ne charge rien (tests hors
ligne). Modèle de base local (``models/Qwen3-0.6B``) + adaptateur LoRA optionnel ; décodage glouton
(déterministe) ; mode « réflexion » de Qwen3 désactivé. Aucune sortie n'est exécutée : le conseil est
analysé par ``parse_canary_advice`` et une sortie invalide lève ``ValueError`` (l'appelant retombe
sur la décision déterministe).
"""

from __future__ import annotations

import contextlib
import threading
from pathlib import Path
from typing import Any

from a5.llm import CanaryAdvice, CanaryContext, ReportContext, canary_prompt, parse_canary_advice, report_prompt

__all__ = ["LocalHfAdvisor", "ensure_safetensors_only"]

_PICKLE_SUFFIXES = (".bin", ".pt", ".pth", ".pkl", ".pickle", ".ckpt")
_MAX_HEADER_BYTES = 100 * 1024 * 1024
"""Borne de l'en-tête JSON d'un safetensors (la spécification limite l'en-tête à 100 Mo)."""


def _check_safetensors_header(path: Path) -> None:
    """En-tête safetensors : 8 octets (longueur, petit-boutiste) puis un objet JSON ; sinon ``ValueError``."""
    with path.open("rb") as fh:
        prefix = fh.read(8)
        if len(prefix) != 8:
            raise ValueError(f"safetensors tronqué : {path.name}")
        size = int.from_bytes(prefix, "little")
        if not 2 <= size <= _MAX_HEADER_BYTES:
            raise ValueError(f"en-tête safetensors invalide : {path.name}")
        if fh.read(1) != b"{":
            raise ValueError(f"en-tête safetensors invalide : {path.name}")


def ensure_safetensors_only(directory: Path | str) -> None:
    """Refuse tout poids pickle (exécution de code au chargement) : au moins un safetensors à l'en-tête valide."""
    root = Path(directory)
    found = [p.name for p in root.rglob("*") if p.suffix.lower() in _PICKLE_SUFFIXES]
    if found:
        raise ValueError(f"poids pickle refusés dans {directory} : {sorted(found)}")
    tensors = [p for p in root.rglob("*.safetensors") if p.is_file()]
    if not tensors:
        raise ValueError(f"aucun fichier safetensors dans {directory}")
    for path in tensors:
        _check_safetensors_header(path)


class LocalHfAdvisor:
    """LLM local (CPU ou GPU) : conseil canary borné et rapport d'incident."""

    def __init__(
        self,
        model_dir: Path | str,
        adapter_dir: Path | str | None = None,
        *,
        max_new_tokens: int = 96,
        report_tokens: int = 300,
        device: str | None = None,
    ) -> None:
        import torch  # paresseux
        from transformers import AutoModelForCausalLM, AutoTokenizer  # paresseux

        self._torch = torch
        self._device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        dtype = torch.float16 if self._device == "cuda" else torch.float32
        ensure_safetensors_only(model_dir)
        # local_files_only : un dossier incomplet échoue au lieu de télécharger depuis le Hub (aucun réseau).
        self._tokenizer = AutoTokenizer.from_pretrained(str(model_dir), local_files_only=True)
        model: Any = AutoModelForCausalLM.from_pretrained(
            str(model_dir), torch_dtype=dtype, use_safetensors=True, local_files_only=True
        )
        if adapter_dir is not None:
            from peft import PeftModel  # paresseux

            ensure_safetensors_only(adapter_dir)
            model = PeftModel.from_pretrained(model, str(adapter_dir), use_safetensors=True, local_files_only=True)
        self._model = model.to(self._device).eval()
        self._has_adapter = adapter_dir is not None
        # disable_adapter() modifie le modèle partagé : un seul appel à la fois, même sans GuardedAdvisor.
        self._lock = threading.Lock()
        self._max_new_tokens = max_new_tokens
        self._report_tokens = report_tokens

    def generate(self, prompt: str, max_new_tokens: int) -> str:
        """Génération gloutonne (déterministe) d'une réponse au prompt, sans « réflexion »."""
        messages = [{"role": "user", "content": prompt}]
        text = self._tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
        )
        inputs = self._tokenizer(text, return_tensors="pt").to(self._device)
        with self._torch.no_grad():
            output = self._model.generate(
                **inputs, max_new_tokens=max_new_tokens, do_sample=False,
                temperature=None, top_p=None, top_k=None,
                pad_token_id=self._tokenizer.eos_token_id,
            )
        return self._tokenizer.decode(output[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)

    def advise_canary(self, ctx: CanaryContext) -> CanaryAdvice:
        with self._lock:
            raw = self.generate(canary_prompt(ctx), self._max_new_tokens)
        advice = parse_canary_advice(raw)
        if advice is None:
            raise ValueError("sortie du LLM invalide : décision déterministe appliquée")
        return advice

    def write_report(self, ctx: ReportContext) -> str:
        """Rapport rédigé par le modèle de base : la LoRA, apprise sur des réponses canary courtes, appauvrit
        la rédaction (« Prudence : OK » répété, D-040) ; elle est désactivée le temps du rapport seulement."""
        base_model = self._model.disable_adapter() if self._has_adapter else contextlib.nullcontext()
        with self._lock, base_model:
            return self.generate(report_prompt(ctx), self._report_tokens)
