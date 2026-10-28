"""Affinage LoRA de Qwen3-0.6B sur le jeu canary synthétique (D-039).

Usage : ``.venv\\Scripts\\python scripts\\llm\\train_lora.py [--epochs 2] [--limit 400] [--batch 4]``
Entrée : ``data/llm/canary_train.jsonl`` ; sortie : adaptateur LoRA ``models/a5-advisor-lora``.
GPU CUDA si disponible (fp16), sinon CPU (fp32, plus lent). Seuls les jetons de la réponse sont appris.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "models" / "Qwen3-0.6B"
OUT = ROOT / "models" / "a5-advisor-lora"
DATA = ROOT / "data" / "llm" / "canary_train.jsonl"


def encode(tokenizer, prompt: str, response: str) -> tuple[list[int], list[int]]:
    """Jetons du dialogue complet ; étiquettes = -100 sur le prompt (on n'apprend que la réponse)."""
    messages = [{"role": "user", "content": prompt}]
    head = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True, enable_thinking=False)
    head_ids = tokenizer(head, add_special_tokens=False)["input_ids"]
    answer_ids = tokenizer(response + tokenizer.eos_token, add_special_tokens=False)["input_ids"]
    return head_ids + answer_ids, [-100] * len(head_ids) + answer_ids


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--limit", type=int, default=400)
    parser.add_argument("--batch", type=int, default=4)
    parser.add_argument("--lr", type=float, default=2e-4)
    args = parser.parse_args()

    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    torch.manual_seed(0)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda":
        # bf16 (Ampere : RTX 30xx) plus stable que fp16 pour l'entraînement ; fp16 en dernier recours.
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    else:
        dtype = torch.float32
    print(f"Entraînement sur {device} ({torch.cuda.get_device_name(0) if device == 'cuda' else 'CPU'}, {dtype})")
    tokenizer = AutoTokenizer.from_pretrained(str(BASE))
    model = AutoModelForCausalLM.from_pretrained(str(BASE), torch_dtype=dtype, use_safetensors=True).to(device)
    if device == "cuda":
        model.gradient_checkpointing_enable()  # 4 Go de VRAM : on recalcule plutôt que de tout garder
        model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(
        r=8, lora_alpha=16, lora_dropout=0.05, target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
        task_type="CAUSAL_LM",
    ))
    model.print_trainable_parameters()

    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines()][: args.limit]
    examples = [encode(tokenizer, r["prompt"], r["response"]) for r in rows]
    optimizer = torch.optim.AdamW((p for p in model.parameters() if p.requires_grad), lr=args.lr)
    pad = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id
    rng = random.Random(0)
    model.train()
    started = time.perf_counter()
    for epoch in range(args.epochs):
        rng.shuffle(examples)
        total = 0.0
        for i in range(0, len(examples), args.batch):
            batch = examples[i : i + args.batch]
            width = max(len(ids) for ids, _ in batch)
            input_ids = torch.tensor([ids + [pad] * (width - len(ids)) for ids, _ in batch], device=device)
            labels = torch.tensor([lab + [-100] * (width - len(lab)) for _, lab in batch], device=device)
            mask = torch.tensor([[1] * len(ids) + [0] * (width - len(ids)) for ids, _ in batch], device=device)
            loss = model(input_ids=input_ids, attention_mask=mask, labels=labels).loss
            loss.backward()
            optimizer.step()
            optimizer.zero_grad()
            total += loss.item()
            step = i // args.batch + 1
            if step % 10 == 0:
                print(f"époque {epoch + 1} pas {step} perte {loss.item():.4f} ({time.perf_counter() - started:.0f} s)")
        print(f"époque {epoch + 1} : perte moyenne {total / max(1, (len(examples) + args.batch - 1) // args.batch):.4f}")
    OUT.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(OUT))
    print(f"Adaptateur LoRA enregistré : {OUT} ({time.perf_counter() - started:.0f} s, {device})")


if __name__ == "__main__":
    main()
