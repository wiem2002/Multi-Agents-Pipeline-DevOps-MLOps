"""Fine-tuning LoRA du cerveau des agents A2 / A6 (Qwen2.5-Instruct par défaut) sur les trajectoires d'outils.

    python finetune/train_lora.py --model Qwen/Qwen2.5-1.5B-Instruct --epochs 2          # Colab T4 : ~25-40 min
    python finetune/train_lora.py --model Qwen/Qwen2.5-3B-Instruct --load-in-4bit         # QLoRA
    python finetune/train_lora.py --model ./tiny-model --max-steps 3 --max-len 4096       # test de plomberie (CPU)

Points clés :
  • format : conversation complète (system + outils + user + appels d'outils + observations), rendue avec le
    chat template OFFICIEL du modèle (balises <tool_call> de Qwen2.5) → mêmes entrées qu'à l'inférence ;
  • perte UNIQUEMENT sur les tours assistant (raisonnement + appels d'outils) : le modèle n'apprend pas à
    « inventer » des observations d'outils, et les tours fautifs marqués "train": false sont exclus ;
  • LoRA r=16 sur toutes les projections (attention + MLP) : ~1 % des paramètres entraînés ;
  • évaluation : perte de validation + exactitude de la PROCHAINE ACTION (outil choisi, JSON valide).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA = Path(__file__).resolve().parent / "data"


def to_hf_messages(messages: list[dict]) -> list[dict]:
    """Format OpenAI → format attendu par les chat templates HF (arguments = dict, pas chaîne JSON)."""
    out = []
    for m in messages:
        m = {k: v for k, v in m.items() if k != "train"}
        if m.get("tool_calls"):
            m["tool_calls"] = [{"type": "function", "function": {
                "name": c["function"]["name"],
                "arguments": json.loads(c["function"]["arguments"]) if isinstance(c["function"]["arguments"], str)
                else c["function"]["arguments"]}} for c in m["tool_calls"]]
        if m["role"] == "tool":
            m = {"role": "tool", "content": m["content"], "name": m.get("name", "")}
        out.append(m)
    return out


def _first_sentence(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    for sep in (". ", " : "):
        if sep in text[:n]:
            cut = text.index(sep, 0, n) + 1
            if cut < 40 and sep in text[cut + 1:n]:            # « OUTIL FINAL. Soumet… » : garder la 2e phrase
                cut = text.index(sep, cut + 1, n) + 1
            return text[:cut].strip()
    return text[:n]


STUDENT_DROP = {"note", "caveat", "boundary", "expected_schema", "edges", "warnings", "limits", "passage",
                "interplay_with_drift_detail", "features", "feeds", "at_risk_services_full", "svg_file"}


def _shrink(o, max_list: int = 6, max_str: int = 170):
    if isinstance(o, dict):
        return {k: _shrink(v, max_list, max_str) for k, v in o.items() if k not in STUDENT_DROP}
    if isinstance(o, list):
        return [_shrink(v, max_list, max_str) for v in o[:max_list]] + ([f"… +{len(o) - max_list}"] if len(o) > max_list else [])
    if isinstance(o, str) and len(o) > max_str:
        return o[:max_str] + "…"
    return o


def student_view(messages: list[dict], tools: list[dict]) -> tuple[list[dict], list[dict]]:
    """Distillation de contexte : le modèle fine-tuné voit un prompt système COMPACT et des descriptions d'outils
    raccourcies (le savoir-faire est dans ses poids). Appliqué À L'IDENTIQUE à l'entraînement et à l'inférence."""
    msgs = [dict(m) for m in messages]
    if msgs and msgs[0]["role"] == "system":
        sysc = msgs[0]["content"]
        mod = "agents.a2_diagnostic.prompts" if "**A2" in sysc[:80] else "agents.a6_sentinel.prompts" if "**A6" in sysc[:80] else None
        if mod:
            try:
                import importlib
                msgs[0]["content"] = importlib.import_module(mod).STUDENT_PROMPT
            except (ImportError, AttributeError):
                pass
    for m in msgs:                                       # observations raccourcies (listes, textes, champs verbeux)
        if m.get("role") == "tool" and isinstance(m.get("content"), str):
            try:
                obs = json.loads(m["content"])
            except json.JSONDecodeError:
                continue
            if isinstance(obs, dict):
                obs = {k: v for k, v in obs.items() if k not in STUDENT_DROP}
            m["content"] = json.dumps(_shrink(obs), ensure_ascii=False)
    out = []
    for t in tools or []:
        f = dict(t["function"])
        f["description"] = _first_sentence(f.get("description", ""), 170)
        props = {}
        for k, v in (f.get("parameters", {}).get("properties") or {}).items():
            v = dict(v)
            v.pop("description", None)                   # le format des arguments s'apprend par l'exemple
            props[k] = v
        f["parameters"] = dict(f.get("parameters", {}), properties=props)
        out.append({"type": "function", "function": f})
    return msgs, out


def build_example(rec: dict, tok, max_len: int) -> dict | None:
    """Tokenise une trajectoire et masque tout sauf les tours assistant entraînables."""
    raw, tools = student_view(rec["messages"], rec["tools"])
    msgs = to_hf_messages(raw)
    render = lambda ms, gen=False: tok.apply_chat_template(ms, tools=tools, tokenize=False,  # noqa: E731
                                                           add_generation_prompt=gen)
    full = render(msgs)
    spans = []
    for i, m in enumerate(rec["messages"]):
        if m["role"] != "assistant" or m.get("train") is False:
            continue
        prefix, upto = render(msgs[:i], gen=True), render(msgs[:i + 1])
        if not (upto.startswith(prefix) and full.startswith(upto)):
            raise ValueError("chat template non préfixe-stable : masquage impossible pour ce modèle")
        spans.append((len(prefix), len(upto)))
    enc = tok(full, return_offsets_mapping=True, add_special_tokens=False)
    if len(enc["input_ids"]) > max_len:
        return None
    labels = []
    for tid, (a, b) in zip(enc["input_ids"], enc["offset_mapping"]):
        labels.append(tid if any(s <= a < e for s, e in spans) else -100)
    return {"input_ids": enc["input_ids"], "attention_mask": enc["attention_mask"], "labels": labels}


def make_trainer_class():
    """Trainer dont la perte n'est calculée QUE sur les positions supervisées (tours assistant).

    Un Trainer standard calcule les logits sur toute la séquence (8 192 positions × 151 936 mots du vocabulaire Qwen,
    soit ~5 Go en float32 rien que pour les logits) : impossible sur un GPU T4. Ici on récupère les états cachés du
    modèle (LoRA compris), on ne garde que les positions dont l'étiquette n'est pas masquée (~20 %), et on n'applique
    la tête de langage qu'à elles. Même perte, mémoire divisée d'autant."""
    import torch.nn.functional as F
    from transformers import Trainer

    class SupervisedOnlyLossTrainer(Trainer):
        def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None, **kw):
            labels = inputs.pop("labels")
            causal_lm = model.get_base_model() if hasattr(model, "get_base_model") else model
            out = causal_lm.model(input_ids=inputs["input_ids"], attention_mask=inputs.get("attention_mask"),
                                  use_cache=False)
            hidden, target = out.last_hidden_state[:, :-1, :], labels[:, 1:]
            keep = target != -100
            logits = causal_lm.lm_head(hidden[keep]).float()
            loss = F.cross_entropy(logits, target[keep])
            return (loss, {"loss": loss}) if return_outputs else loss
    return SupervisedOnlyLossTrainer


def load_records(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def next_action_eval(model, tok, records: list[dict], n_turns: int, max_new_tokens: int = 512) -> dict:
    """Exactitude de la prochaine action : à chaque tour assistant de validation, le modèle propose-t-il les
    mêmes outils que la trajectoire de référence, avec des arguments JSON valides ?"""
    import torch
    from agentkit.brains import parse_hermes_tool_calls
    model.eval()
    ok_name = ok_json = total = 0
    for rec in records:
        raw, tools = student_view(rec["messages"], rec["tools"])
        msgs = to_hf_messages(raw)
        for i, m in enumerate(rec["messages"]):
            if total >= n_turns:
                break
            if m["role"] != "assistant" or m.get("train") is False:
                continue
            prompt = tok.apply_chat_template(msgs[:i], tools=tools, tokenize=False, add_generation_prompt=True)
            ids = tok(prompt, return_tensors="pt", add_special_tokens=False).to(model.device)
            with torch.no_grad():
                out = model.generate(**ids, max_new_tokens=max_new_tokens, do_sample=False,
                                     pad_token_id=tok.pad_token_id or tok.eos_token_id)
            text = tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=False)
            pred = parse_hermes_tool_calls(text.replace("<|im_end|>", ""))
            ref = [c["function"]["name"] for c in m.get("tool_calls", [])]
            got = [c["function"]["name"] for c in pred.get("tool_calls", [])]
            total += 1
            ok_json += bool(got)
            ok_name += sorted(got) == sorted(ref)
    return {"turns": total, "next_action_exact": round(ok_name / max(1, total), 3),
            "valid_tool_call_rate": round(ok_json / max(1, total), 3)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen2.5-1.5B-Instruct")
    ap.add_argument("--train", default=str(DATA / "train.jsonl"))
    ap.add_argument("--val", default=str(DATA / "val.jsonl"))
    ap.add_argument("--out", default=str(ROOT / "outputs" / "lora_a2a6"))
    ap.add_argument("--epochs", type=float, default=2.0)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--max-len", type=int, default=8192)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--max-steps", type=int, default=-1)
    ap.add_argument("--load-in-4bit", action="store_true")
    ap.add_argument("--eval-actions", type=int, default=40, help="nb de tours pour l'exactitude de la prochaine action (0 = non)")
    args = ap.parse_args()

    import torch
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, DataCollatorForSeq2Seq, TrainingArguments

    t0 = time.time()
    tok = AutoTokenizer.from_pretrained(args.model)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    train_recs, val_recs = load_records(Path(args.train)), load_records(Path(args.val))
    train = [e for e in (build_example(r, tok, args.max_len) for r in train_recs) if e]
    val = [e for e in (build_example(r, tok, args.max_len) for r in val_recs) if e]
    lens = sorted(len(e["input_ids"]) for e in train)
    trainable_tok = sum(sum(l != -100 for l in e["labels"]) for e in train)
    print(f"exemples : train {len(train)}/{len(train_recs)} · val {len(val)}/{len(val_recs)} "
          f"(> {args.max_len} tokens écartés) · tokens p50={lens[len(lens) // 2]} max={lens[-1]} · "
          f"tokens supervisés={trainable_tok} ({trainable_tok / sum(lens):.0%})")

    cuda = torch.cuda.is_available()
    bf16 = cuda and torch.cuda.is_bf16_supported()
    dtype = torch.bfloat16 if bf16 else (torch.float16 if cuda else torch.float32)
    kw = {}
    if args.load_in_4bit:
        from transformers import BitsAndBytesConfig
        kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                       bnb_4bit_compute_dtype=dtype, bnb_4bit_use_double_quant=True)
    try:
        model = AutoModelForCausalLM.from_pretrained(args.model, dtype=dtype, **kw)
    except TypeError:                                             # transformers < 4.56
        model = AutoModelForCausalLM.from_pretrained(args.model, torch_dtype=dtype, **kw)
    if args.load_in_4bit:
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=True)
    elif cuda:
        model.gradient_checkpointing_enable()
        model.enable_input_require_grads()
    model.config.use_cache = False
    lcfg = LoraConfig(r=args.rank, lora_alpha=2 * args.rank, lora_dropout=0.05, bias="none", task_type="CAUSAL_LM",
                      target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"])
    model = get_peft_model(model, lcfg)
    n_tr = sum(p.numel() for p in model.parameters() if p.requires_grad)
    n_all = sum(p.numel() for p in model.parameters())
    print(f"LoRA : {n_tr / 1e6:.1f} M paramètres entraînés / {n_all / 1e6:.0f} M ({n_tr / n_all:.2%})")

    total_steps = args.max_steps if args.max_steps > 0 else math.ceil(len(train) / args.grad_accum * args.epochs)
    targs = TrainingArguments(
        output_dir=args.out + "_ckpt", num_train_epochs=args.epochs, max_steps=args.max_steps,
        per_device_train_batch_size=1, per_device_eval_batch_size=1, gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr, lr_scheduler_type="cosine", warmup_steps=max(1, int(0.05 * total_steps)), logging_steps=5,
        eval_strategy="epoch" if args.max_steps < 0 else "no", save_strategy="no",
        fp16=cuda and not bf16, bf16=bf16, report_to="none", remove_unused_columns=False,
        gradient_checkpointing=cuda and not args.load_in_4bit, use_cpu=not cuda, prediction_loss_only=True)
    trainer = make_trainer_class()(model=model, args=targs, train_dataset=train, eval_dataset=val,
                      data_collator=DataCollatorForSeq2Seq(tok, label_pad_token_id=-100, padding=True))
    trainer.train()
    metrics = {"train_examples": len(train), "val_examples": len(val), "lora_trainable_params": n_tr,
               "base_model": args.model, "epochs": args.epochs}
    if val:
        ev = trainer.evaluate()
        metrics |= {"val_loss": round(ev["eval_loss"], 4), "val_perplexity": round(math.exp(min(20, ev["eval_loss"])), 3)}
    model.save_pretrained(args.out)
    tok.save_pretrained(args.out)
    if args.eval_actions > 0 and val_recs:
        model.config.use_cache = True
        metrics |= next_action_eval(model, tok, val_recs, args.eval_actions)
    metrics["train_minutes"] = round((time.time() - t0) / 60, 1)
    Path(args.out).mkdir(parents=True, exist_ok=True)
    (Path(args.out) / "finetune_metrics.json").write_text(json.dumps(metrics, indent=1), encoding="utf-8")
    print(json.dumps(metrics, indent=1))
    print(f"✓ adaptateur LoRA → {args.out}   (agent : python run_agents.py demo --brain hf --adapter {args.out} "
          f"--base-model {args.model})")


if __name__ == "__main__":
    main()
