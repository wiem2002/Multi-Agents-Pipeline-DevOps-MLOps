"""Génère le jeu de FINE-TUNING des cerveaux A2 / A6 (trajectoires d'agent, format chat + outils).

Principe — « distillation de procédure » (behaviour cloning filtré) :
  1. le générateur de scénarios crée des incidents / demandes AVEC vérité terrain ;
  2. le PROFESSEUR (cerveau expert) résout chaque scénario en appelant les VRAIS outils (Drain3, LSTM, PSI…) ;
  3. on ne garde que les trajectoires dont la conclusion est acceptée par le validateur ET juste
     par rapport à la vérité terrain (filtrage par rejet) ;
  4. augmentations :
     • A6 « paraphrase » : le professeur lit la version explicite de la demande, l'élève voit la paraphrase
       (l'élève apprend à comprendre des formulations que le professeur à mots-clés ne comprend pas) ;
     • « auto-correction » : ~15 % des trajectoires contiennent une 1re soumission fautive (preuve inventée,
       risque sous-estimé…) refusée par le validateur, puis la version corrigée → l'élève apprend à se corriger.
  Familles tenues à l'écart de l'entraînement : CONFIG_ERROR (A2) → test de généralisation.

Sortie : finetune/data/{train,val}.jsonl — une ligne = {"messages": [...], "tools": [...], "meta": {...}}
(format OpenAI « chat + tools », lisible par TRL / HF / OpenAI fine-tuning).

    python finetune/make_dataset.py --n-a2 240 --n-a6 240        # ≈ 15-25 min sur CPU (outils réels)
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AGENTDEPLOY_FAST", "1")          # OLS au lieu du LSTM dans les mondes générés (vitesse)
os.environ.setdefault("AGENTDEPLOY_MEMORY_DIR", __import__("tempfile").mkdtemp(prefix="agentdeploy_mem_"))  # mémoire isolée = reproductible

from agentkit.brains import Brain                        # noqa: E402
from importlib.util import find_spec                     # noqa: E402
from eval.metrics import score_a2, score_a6               # noqa: E402

HAS_A2 = find_spec("agents.a2_diagnostic") is not None   # paquet A2 seul, A6 seul, ou les deux
HAS_A6 = find_spec("agents.a6_sentinel") is not None
if HAS_A2:
    from agents.a2_diagnostic import agent as a2
    from agents.a2_diagnostic.scenarios import KNOWN_FAMILIES, generate as gen_a2
if HAS_A6:
    from agents.a6_sentinel import agent as a6
    from agents.a6_sentinel.scenarios import generate as gen_a6

DATA_DIR = Path(__file__).resolve().parent / "data"
TRAIN_FAMILIES = (KNOWN_FAMILIES if HAS_A2 else []) + ["AMBIGUOUS", "NO_EVIDENCE"]   # CONFIG_ERROR tenue à l'écart


class CorruptingTeacher(Brain):
    """Professeur qui commet UNE erreur typique de LLM à sa 1re soumission (pour apprendre l'auto-correction)."""
    kind = "expert"

    def __init__(self, inner: Brain, agent: str) -> None:
        self.inner, self.agent, self.name, self.done = inner, agent, inner.name, False

    def next_message(self, messages, tools):
        from tests.mock_llm_server import _corrupt
        msg = self.inner.next_message(messages, tools)
        if not self.done and any(c["function"]["name"].startswith("submit_") for c in msg.get("tool_calls", [])):
            self.done = True
            msg = _corrupt(msg, self.agent)
            msg["content"] = msg.get("content", "")
        return msg


def to_record(result, agent: str, meta: dict, user_override: str | None = None) -> dict:
    msgs = []
    for m in result.messages:
        if m["role"] == "user" and user_override and not msgs[1:]:
            msgs.append({"role": "user", "content": user_override})
            continue
        keep = {k: v for k, v in m.items() if k in ("role", "content", "tool_calls", "tool_call_id", "name")}
        msgs.append(keep)
    # le tour fautif (soumission refusée) reste dans le contexte mais est EXCLU de la perte : on apprend
    # à l'élève à se corriger, pas à commettre l'erreur
    rejected_calls = {m["tool_call_id"] for m in msgs if m["role"] == "tool" and m.get("name", "").startswith("submit_")
                      and not json.loads(m["content"]).get("accepted")}
    for m in msgs:
        if m["role"] == "assistant" and any(c["id"] in rejected_calls for c in m.get("tool_calls", []) or []):
            m["train"] = False
    spec = (a2 if agent == "A2" else a6).SPEC
    return {"messages": msgs, "tools": spec.toolbox.schemas(), "meta": meta | {"agent": agent}}


def build_a2(n: int, seed0: int, rng: random.Random, repair_rate: float) -> tuple[list[dict], dict]:
    from platform_agents import make_bus
    bus = make_bus()
    svc = a2.services()
    out, stats = [], {"generated": 0, "kept": 0, "rejected_wrong": 0}
    i = 0
    while len(out) < n:
        fam = TRAIN_FAMILIES[i % len(TRAIN_FAMILIES)]
        sc = gen_a2(seed0 + i, family=fam, families=TRAIN_FAMILIES)
        i += 1
        stats["generated"] += 1
        iid = svc["store"].add(sc)
        audience = rng.choice([None, None, "product", "ml_engineer"])
        repair = rng.random() < repair_rate and fam not in ("NO_EVIDENCE",)
        brain = CorruptingTeacher(a2.expert_brain(), "A2") if repair else a2.expert_brain()
        res = a2.diagnose(iid, brain, bus=bus, verbose=False, audience=audience, save_trace=False,
                          variant=rng.randrange(4))
        sco = score_a2(res, sc["truth"])
        if not sco["correct"]:
            stats["rejected_wrong"] += 1
            continue
        out.append(to_record(res, "A2", {"scenario_seed": seed0 + i - 1, "family": fam, "repair": repair,
                                         "audience": audience or "sre"}))
    stats["kept"] = len(out)
    return out, stats


def build_a6(n: int, seed0: int, rng: random.Random, repair_rate: float) -> tuple[list[dict], dict]:
    out, stats = [], {"generated": 0, "kept": 0, "rejected_wrong": 0, "paraphrase_kept": 0}
    kinds = ["deploy_gate", "health_check", "failure_impact"]
    i = 0
    while len(out) < n:
        style = "paraphrase" if rng.random() < 0.45 else "explicit"
        sc = gen_a6(seed0 + i, task_type=kinds[i % 3], style=style)
        i += 1
        stats["generated"] += 1
        repair = rng.random() < repair_rate
        brain = CorruptingTeacher(a6.expert_brain(), "A6") if repair else a6.expert_brain()
        # le professeur lit la version explicite ; l'élève verra la demande telle que formulée (sc["task"])
        res = a6.assess(sc["task_explicit"], brain, world=sc["world"], verbose=False, save_trace=False)
        sco = score_a6(res, sc["truth"])
        if not sco["correct"]:
            stats["rejected_wrong"] += 1
            continue
        stats["paraphrase_kept"] += sc["meta"]["style"] == "paraphrase"
        out.append(to_record(res, "A6", sc["meta"] | {"scenario_seed": sc["seed"], "repair": repair},
                             user_override=sc["task"]))
    stats["kept"] = len(out)
    return out, stats


def approx_tokens(rec: dict) -> int:
    return len(json.dumps(rec, ensure_ascii=False)) // 3


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-a2", type=int, default=240)
    ap.add_argument("--n-a6", type=int, default=240)
    ap.add_argument("--val-frac", type=float, default=0.1)
    ap.add_argument("--repair-rate", type=float, default=0.15)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    t0 = time.time()
    # graines d'entraînement 10 000+ ; le benchmark utilise 50 000+ (aucun recouvrement)
    recs_a2, st2, recs_a6, st6 = [], {}, [], {}
    if HAS_A2 and args.n_a2 > 0:
        recs_a2, st2 = build_a2(args.n_a2, 10_000, rng, args.repair_rate)
        print(f"A2 : {st2} ({time.time() - t0:.0f} s)")
    if HAS_A6 and args.n_a6 > 0:
        recs_a6, st6 = build_a6(args.n_a6, 20_000, rng, args.repair_rate)
        print(f"A6 : {st6} ({time.time() - t0:.0f} s)")
    recs = recs_a2 + recs_a6
    rng.shuffle(recs)
    n_val = max(1, int(len(recs) * args.val_frac))
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for name, part in (("val", recs[:n_val]), ("train", recs[n_val:])):
        with open(DATA_DIR / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for r in part:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    toks = sorted(approx_tokens(r) for r in recs)
    stats = {"a2": st2, "a6": st6, "train": len(recs) - n_val, "val": n_val,
             "turns_per_example_mean": round(sum(sum(m["role"] == "assistant" for m in r["messages"]) for r in recs) / len(recs), 2),
             "repair_examples": sum(r["meta"]["repair"] for r in recs),
             "approx_tokens_p50": toks[len(toks) // 2], "approx_tokens_p95": toks[int(len(toks) * 0.95)],
             "held_out_families": ["CONFIG_ERROR"], "generation_s": round(time.time() - t0)}
    (DATA_DIR / "stats.json").write_text(json.dumps(stats, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(stats, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
