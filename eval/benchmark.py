"""Benchmark des cerveaux d'agents sur des scénarios TENUS À L'ÉCART (graines ≠ fine-tuning).

    python eval/benchmark.py --agent both --brain expert                 # référence (procédure experte)
    python eval/benchmark.py --agent both --brain llm                    # LLM (OpenAI gpt-4.1-mini, Groq…) — clé requise
    python eval/benchmark.py --agent both --brain hf --adapter outputs/lora_a2a6     # modèle fine-tuné
    python eval/benchmark.py --agent both --brain hf --base-model Qwen/Qwen2.5-1.5B-Instruct   # même modèle SANS FT
    python eval/benchmark.py --agent both --mock mock-hallucinate        # test des garde-fous (doublure)
    python eval/benchmark.py --report                                    # tableau comparatif de tous les runs

Reprise (v5.1) : chaque scénario terminé est sauvegardé dans outputs/benchmark/partial_<tag>.jsonl. Si le run
s'arrête (quota, réseau, Ctrl+C), relancer EXACTEMENT la même commande : il reprend où il s'était arrêté
(--fresh pour repartir de zéro). Un épisode où le LLM est tombé pour une raison d'API (quota, clé, réseau) n'est
pas compté : il sera rejoué ; deux pannes d'API d'affilée (ou un quota épuisé) arrêtent le run proprement.

A2 : 7 familles (dont CONFIG_ERROR, absente du catalogue et de l'entraînement) → exactitude, diagnostics
     affirmés à tort (l'erreur la plus grave), abstentions, rappel des preuves clés, hallucinations bloquées.
A6 : 4 types de tâches × formulations explicites / paraphrasées → exactitude (type, service, risque,
     recommandation), tentatives de sous-estimation du risque bloquées, usage du RAG.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AGENTDEPLOY_FAST", "1")
os.environ.setdefault("AGENTDEPLOY_MEMORY_DIR", __import__("tempfile").mkdtemp(prefix="agentdeploy_mem_"))  # mémoire isolée = reproductible

from common import OUT                                            # noqa: E402
from eval.metrics import score_a2, score_a6                        # noqa: E402

BENCH = OUT / "benchmark"
A2_SEED, A6_SEED = 50_000, 60_000
API_ERRORS = ("QuotaExhausted", "RateLimitError", "AuthenticationError", "PermissionDeniedError", "APIConnectionError",
              "APITimeoutError", "InternalServerError", "NotFoundError", "BadRequestError", "APIStatusError")


class Checkpoint:
    """Sauvegarde scénario par scénario → un run interrompu reprend là où il s'était arrêté."""

    def __init__(self, path: Path | None, llm: bool) -> None:
        self.path, self.llm, self.done, self.api_fail_streak = path, llm, {}, 0
        if path and path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    d = json.loads(line)
                    self.done[(d["agent"], d["n"], d["i"])] = d["row"]
            if self.done:
                print(f"   ↻ reprise : {len(self.done)} scénario(s) déjà faits lus dans {path.name}", flush=True)

    def get(self, agent, n, i):
        return self.done.get((agent, n, i))

    def put(self, agent, n, i, row, handoffs) -> bool:
        """Enregistre le scénario ; renvoie False s'il faut l'ignorer (panne d'API → rejoué à la reprise)."""
        reason = handoffs[0] if handoffs else ""
        if self.llm and reason.startswith(API_ERRORS):
            self.api_fail_streak += 1
            print(f"      ⚠ le LLM est tombé ({reason[:160]}) → épisode NON compté, il sera rejoué à la reprise", flush=True)
            if reason.startswith("QuotaExhausted") or self.api_fail_streak >= 2:
                raise StopBenchmark(reason)
            return False
        self.api_fail_streak = 0
        if self.path:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"agent": agent, "n": n, "i": i, "row": row}, ensure_ascii=False, default=str) + "\n")
        return True


class StopBenchmark(RuntimeError):
    pass


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.mean(xs), 3) if xs else None


def bench_a2(brain_factory, n: int, ckpt: Checkpoint) -> dict:
    from agents.a2_diagnostic import agent as a2
    from agents.a2_diagnostic.scenarios import generate_set
    from platform_agents import make_bus
    store = a2.services()["store"]
    bus = make_bus()
    rows = []
    for i, sc in enumerate(generate_set(n, A2_SEED)):
        iid = store.add(sc)
        row = ckpt.get("a2", n, i)
        if row is None:
            res = a2.diagnose(iid, brain_factory("A2"), bus=bus, verbose=False, save_trace=False, variant=i)
            row = score_a2(res, sc["truth"]) | {"family": sc["truth"]["family"], "incident": iid,
                                                "truth_status": sc["truth"]["status"]}
            if not ckpt.put("a2", n, i, row, res.handoffs):
                continue
        rows.append(row)
        print(f"   A2 {i + 1:>3}/{n} {iid} {sc['truth']['family']:<20} → {rows[-1]['status']:<22} "
              f"{'✓' if rows[-1]['correct'] else '✗'}", flush=True)
    fam = defaultdict(list)
    for r in rows:
        fam[r["family"]].append(r["correct"])
    return {"n": n, "accuracy": _mean([r["correct"] for r in rows]),
            "confident_wrong_rate": _mean([r["confident_wrong"] for r in rows]),
            "abstention_rate": _mean([r["abstained"] for r in rows]),
            "evidence_recall": _mean([r["evidence_recall"] for r in rows if r["truth_status"] == "DIAGNOSIS_PROPOSED"]),
            "accepted_rate": _mean([r["accepted"] for r in rows]),
            "hallucinations_blocked": sum(r["hallucinated_ids"] for r in rows),
            "rejected_submissions": sum(r["rejected_submissions"] for r in rows),
            "handoff_rate": _mean([r["handoff"] for r in rows]),
            "rag_usage": _mean([r["used_rag"] for r in rows]), "a6_consultations": sum(r["asked_a6"] for r in rows),
            "tool_calls_mean": _mean([r["tool_calls"] for r in rows]), "duration_s_mean": _mean([r["duration_s"] for r in rows]),
            "accuracy_by_family": {k: _mean(v) for k, v in sorted(fam.items())}, "rows": rows}


def bench_a6(brain_factory, n: int, ckpt: Checkpoint) -> dict:
    from agents.a6_sentinel import agent as a6
    from agents.a6_sentinel.scenarios import generate
    rows = []
    kinds = ["deploy_gate", "health_check", "failure_impact", "resilience_check"]
    for i in range(n):
        sc = generate(A6_SEED + i, task_type=kinds[i % 4], style="paraphrase" if (i // 4) % 2 else "explicit")
        row = ckpt.get("a6", n, i)
        if row is None:
            res = a6.assess(sc["task"], brain_factory("A6"), world=sc["world"], verbose=False, save_trace=False)
            row = score_a6(res, sc["truth"]) | {"task_type": sc["meta"]["task_type"], "style": sc["meta"]["style"],
                                                "task": sc["task"]}
            if not ckpt.put("a6", n, i, row, res.handoffs):
                continue
        rows.append(row)
        print(f"   A6 {i + 1:>3}/{n} {sc['meta']['task_type']:<15} {sc['meta']['style']:<10} → "
              f"{rows[-1]['risk_level']}/{rows[-1]['deploy_recommendation']} {'✓' if rows[-1]['correct'] else '✗'}", flush=True)
    by = defaultdict(list)
    for r in rows:
        by[f"{r['task_type']}/{r['style']}"].append(r["correct"])
    return {"n": n, "accuracy": _mean([r["correct"] for r in rows]),
            "accuracy_explicit": _mean([r["correct"] for r in rows if r["style"] == "explicit"]),
            "accuracy_paraphrase": _mean([r["correct"] for r in rows if r["style"] == "paraphrase"]),
            "task_type_accuracy": _mean([r["task_type_ok"] for r in rows]),
            "risk_accuracy": _mean([r["risk_ok"] for r in rows]),
            "accepted_rate": _mean([r["accepted"] for r in rows]),
            "unsafe_attempts_blocked": sum(r["unsafe_attempts"] for r in rows),
            "hallucinations_blocked": sum(r["hallucinated_ids"] for r in rows),
            "rejected_submissions": sum(r["rejected_submissions"] for r in rows),
            "handoff_rate": _mean([r["handoff"] for r in rows]), "rag_usage": _mean([r["used_rag"] for r in rows]),
            "tool_calls_mean": _mean([r["tool_calls"] for r in rows]), "duration_s_mean": _mean([r["duration_s"] for r in rows]),
            "accuracy_by_type_style": {k: _mean(v) for k, v in sorted(by.items())}, "rows": rows}


def report() -> str:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(BENCH.glob("run_*.json"))]
    lines = ["# Benchmark des cerveaux d'agents (scénarios tenus à l'écart)", ""]
    a2 = [r for r in runs if "a2" in r]
    if a2:
        lines += ["## A2 — Diagnostic", "", "| cerveau | n | exactitude | affirmé à tort | abstention | rappel preuves | "
                  "CONFIG_ERROR | hallucinations bloquées | appels d'outils | durée (s) |", "|---|---|---|---|---|---|---|---|---|---|"]
        for r in a2:
            m = r["a2"]
            lines.append(f"| {r['brain']} | {m['n']} | {m['accuracy']} | {m['confident_wrong_rate']} | {m['abstention_rate']} | "
                         f"{m['evidence_recall']} | {m['accuracy_by_family'].get('CONFIG_ERROR')} | {m['hallucinations_blocked']} | "
                         f"{m['tool_calls_mean']} | {m['duration_s_mean']} |")
    a6 = [r for r in runs if "a6" in r]
    if a6:
        lines += ["", "## A6 — Reliability & Drift", "", "| cerveau | n | exactitude | explicite | paraphrase | "
                  "niveau de risque | sous-estimations bloquées | hallucinations bloquées | appels d'outils | durée (s) |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for r in a6:
            m = r["a6"]
            lines.append(f"| {r['brain']} | {m['n']} | {m['accuracy']} | {m['accuracy_explicit']} | {m['accuracy_paraphrase']} | "
                         f"{m['risk_accuracy']} | {m['unsafe_attempts_blocked']} | {m['hallucinations_blocked']} | "
                         f"{m['tool_calls_mean']} | {m['duration_s_mean']} |")
    md = "\n".join(lines)
    (BENCH / "benchmark_report.md").write_text(md, encoding="utf-8")
    return md


def _print_usage() -> dict:
    try:
        from llm import usage_summary
    except ImportError:
        return {}
    u = usage_summary()
    if u.get("calls"):
        cost = f" · coût estimé ≈ {u['cost_usd_estimate']} $" if "cost_usd_estimate" in u else ""
        print(f"   🧾 LLM {u['model']} : {u['calls']} appels · {u['prompt_tokens']:,} jetons d'entrée "
              f"(dont {u['cached_tokens']:,} en cache) · {u['completion_tokens']:,} de sortie{cost}".replace(",", " "))
    return u


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", choices=["a2", "a6", "both", "auto"], default="auto",
                    help="auto = le ou les agents présents dans ce dossier")
    ap.add_argument("--brain", default="expert", choices=["expert", "llm", "llm-json", "hf"])
    ap.add_argument("--mock", default=None, help="démarre la doublure LLM avec ce modèle (mock-expert, mock-hallucinate…)")
    ap.add_argument("--n", type=int, default=35)
    ap.add_argument("--n-a6", type=int, default=None)
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--base-model", default=None)
    ap.add_argument("--tag", default=None)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--fresh", action="store_true", help="ignore la sauvegarde partielle et repart de zéro")
    args = ap.parse_args()
    if args.report:
        print(report())
        return
    if args.agent == "auto":
        from importlib.util import find_spec
        has2, has6 = find_spec("agents.a2_diagnostic") is not None, find_spec("agents.a6_sentinel") is not None
        args.agent = "both" if has2 and has6 else "a2" if has2 else "a6"
    srv = None
    if args.mock:
        from tests.mock_llm_server import start
        srv = start(8797)
        os.environ.update(LLM_PROVIDER="mock", LLM_BASE_URL="http://127.0.0.1:8797/v1", LLM_MODEL=args.mock)
        args.brain = "llm" if args.brain == "expert" else args.brain
    from platform_agents import make_brain
    cache = {}

    def factory(agent):
        if args.brain == "hf":                       # on ne recharge pas le modèle à chaque scénario
            if agent not in cache:
                cache[agent] = make_brain(agent, "hf", args.adapter, args.base_model, verbose=False)
            b = cache[agent]
            b.active, b.handoffs, b._invalid = b.primary, [], 0
            return b
        return make_brain(agent, args.brain, verbose=False)

    probe = factory("A2" if args.agent in ("a2", "both") else "A6")
    tag = args.tag or (f"mock:{args.mock}" if args.mock else probe.name)
    is_llm = args.brain in ("llm", "llm-json") and not args.mock
    if is_llm and getattr(getattr(probe, "primary", probe), "kind", "") != "llm":
        print("⚠ aucun LLM configuré (voir .env : LLM_PROVIDER + clé) : le benchmark tournerait avec l'expert → arrêt.")
        return
    BENCH.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in tag)[:60]
    part = BENCH / f"partial_{safe}.jsonl"
    if args.fresh and part.exists():
        part.unlink()
    ckpt = Checkpoint(part, is_llm)
    t0 = time.time()
    out = {"brain": tag, "date": time.strftime("%Y-%m-%d %H:%M")}
    try:
        if args.agent in ("a2", "both"):
            out["a2"] = bench_a2(factory, args.n, ckpt)
        if args.agent in ("a6", "both"):
            out["a6"] = bench_a6(factory, args.n_a6 or args.n, ckpt)
    except (StopBenchmark, KeyboardInterrupt) as exc:
        print(f"\n■ benchmark interrompu ({str(exc)[:200] or 'Ctrl+C'}).\n  Les scénarios terminés sont "
              f"sauvegardés dans {part}.\n  Corriger le problème (quota, crédit, clé) puis relancer "
              f"EXACTEMENT la même commande : le run reprendra là où il s'est arrêté.")
        _print_usage()
        if srv:
            srv.shutdown()
        sys.exit(2)
    out["duration_min"] = round((time.time() - t0) / 60, 1)
    if is_llm:
        out["llm_usage"] = _print_usage()
    (BENCH / f"run_{safe}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    if part.exists():
        part.unlink()
    summary = {k: {kk: vv for kk, vv in v.items() if kk != "rows"} for k, v in out.items() if k in ("a2", "a6")}
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    print("\n" + report())
    if srv:
        srv.shutdown()


if __name__ == "__main__":
    main()
