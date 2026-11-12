"""Cerveau HF local : modèle de base (Qwen2.5-Instruct) + adaptateur LoRA fine-tuné, sans API externe.

    python run_agents.py demo --brain hf --adapter outputs/lora_a2a6 --base-model Qwen/Qwen2.5-1.5B-Instruct

Le modèle reçoit la conversation rendue par son chat template (outils compris) et répond au format Qwen2.5 :
    <réflexion courte>\n<tool_call>\n{"name": "...", "arguments": {...}}\n</tool_call>
Les appels sont ensuite exécutés par le même runtime / les mêmes validateurs que les autres cerveaux.
(Alternative : fusionner l'adaptateur, convertir en GGUF et servir localement via LLMProvider, cf. README.)
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from agentkit.brains import Brain, BrainError, parse_hermes_tool_calls
from finetune.train_lora import student_view, to_hf_messages


class HFLocalBrain(Brain):
    kind = "hf"

    def __init__(self, base_model: str | None = None, adapter: str | None = None, max_new_tokens: int = 1024) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        adapter = adapter or os.getenv("AGENTDEPLOY_ADAPTER")
        if base_model is None and adapter and (Path(adapter) / "adapter_config.json").exists():
            base_model = json.loads((Path(adapter) / "adapter_config.json").read_text(encoding="utf-8"))["base_model_name_or_path"]
        base_model = base_model or "Qwen/Qwen2.5-1.5B-Instruct"
        self.name = f"HF {Path(base_model).name}" + (f" + LoRA {Path(adapter).name}" if adapter else " (sans fine-tuning)")
        self.tok = AutoTokenizer.from_pretrained(adapter if adapter and (Path(adapter) / "tokenizer_config.json").exists()
                                                 else base_model)
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.float16 if dev == "cuda" else torch.float32
        try:
            model = AutoModelForCausalLM.from_pretrained(base_model, dtype=dtype)
        except TypeError:
            model = AutoModelForCausalLM.from_pretrained(base_model, torch_dtype=dtype)
        if adapter:
            from peft import PeftModel
            model = PeftModel.from_pretrained(model, adapter)
        self.model = model.to(dev).eval()
        self.max_new_tokens = max_new_tokens

    def next_message(self, messages, tools):
        import torch
        try:
            raw, tools = student_view(messages, tools)          # même vue compacte qu'à l'entraînement
            prompt = self.tok.apply_chat_template(to_hf_messages(raw), tools=tools, tokenize=False,
                                                  add_generation_prompt=True)
            ids = self.tok(prompt, return_tensors="pt", add_special_tokens=False).to(self.model.device)
            with torch.no_grad():
                out = self.model.generate(**ids, max_new_tokens=self.max_new_tokens, do_sample=False,
                                          pad_token_id=self.tok.pad_token_id or self.tok.eos_token_id)
            text = self.tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=False)
        except Exception as exc:  # noqa: BLE001
            raise BrainError(f"génération HF impossible : {exc}") from exc
        for stop in ("<|im_end|>", "<|endoftext|>"):
            text = text.split(stop)[0]
        msg = parse_hermes_tool_calls(text)
        msg["_model"] = self.name
        return msg
