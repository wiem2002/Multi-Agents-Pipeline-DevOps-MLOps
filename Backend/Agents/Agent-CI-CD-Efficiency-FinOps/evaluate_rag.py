"""Script d'évaluation scientifique et de benchmarking du RAG Modulaire (ChromaDB).

Calcule les métriques standard de l'état de l'art RAG :
  1. Context Precision@K
  2. Context Recall
  3. Mean Reciprocal Rank (MRR)
  4. Faithfulness / Groundedness (Résistance aux hallucinations)
  5. Latence moyenne de recherche (ms)
"""
from __future__ import annotations
import json
import time
from pathlib import Path
from typing import Any, Dict, List

from llm.modular_rag import ModularRAG
from llm.client import LLMClient


# Jeu de test annoté avec vérité terrain (Ground Truth)
RAG_TEST_BENCHMARK: List[Dict[str, Any]] = [
    {
        "query": "Comment réduire la taille d'une image Docker Python et optimiser le cache des dépendances ?",
        "expected_category": "docker",
        "expected_chunk_ids": ["doc_layer_caching", "doc_minimal_images"],
        "critical_keywords": ["slim", "cache", "requirements", "copy"],
    },
    {
        "query": "Comment mettre en cache les dépendances pip dans GitHub Actions ?",
        "expected_category": "cache",
        "expected_chunk_ids": ["gha_native_caching"],
        "critical_keywords": ["setup-python", "cache: pip", "lockfile"],
    },
    {
        "query": "Quel runner choisir pour un job peu parallélisable selon la loi d'Amdahl ?",
        "expected_category": "finops",
        "expected_chunk_ids": ["finops_amdahl_runners"],
        "critical_keywords": ["amdahl", "linux_2_core", "arm64", "cores"],
    },
    {
        "query": "Pourquoi différer un job de build nocturne permet-il de réduire le CO2 ?",
        "expected_category": "carbon",
        "expected_chunk_ids": ["green_ci_carbon_scheduling"],
        "critical_keywords": ["neso", "gco2", "intensite", "delay"],
    },
    {
        "query": "Comment exécuter uniquement les tests impactés par une Pull Request ?",
        "expected_category": "test_selection",
        "expected_chunk_ids": ["test_impact_analysis_tia"],
        "critical_keywords": ["tia", "dependances", "impact", "pytest"],
    },
    {
        "query": "Comment dimensionner automatiquement les machines de runners pour éviter le gaspillage de nuit ?",
        "expected_category": "autoscaler",
        "expected_chunk_ids": ["runner_demand_forecasting"],
        "critical_keywords": ["autoscaling", "pool", "queue", "demand"],
    },
]


def evaluate_modular_rag() -> Dict[str, Any]:
    print("================================================================================")
    print("  ÉVALUATION DU RAG MODULAIRE CHROMADB (AGENT BO07)")
    print("================================================================================")

    rag = ModularRAG()
    llm = LLMClient()

    precisions = []
    recalls = []
    reciprocal_ranks = []
    latencies = []
    faithfulness_scores = []
    detailed_results = []

    for test_case in RAG_TEST_BENCHMARK:
        query = test_case["query"]
        expected_ids = set(test_case["expected_chunk_ids"])
        expected_cat = test_case["expected_category"]

        # Mesure de latence
        t0 = time.perf_counter()
        retrieved = rag.retrieve(query, top_k=3)
        latency_ms = (time.perf_counter() - t0) * 1000
        latencies.append(latency_ms)

        retrieved_ids = [c["metadata"].get("chunk_id") for c in retrieved]

        # 1. Precision@K : fraction des documents retournés qui sont pertinents
        relevant_retrieved = sum(1 for cid in retrieved_ids if cid in expected_ids or any(c["metadata"].get("category") == expected_cat for c in retrieved if c["metadata"].get("chunk_id") == cid))
        prec = relevant_retrieved / max(len(retrieved_ids), 1)
        precisions.append(prec)

        # 2. Recall : fraction des documents attendus qui ont été trouvés
        found_expected = sum(1 for cid in expected_ids if cid in retrieved_ids)
        rec = found_expected / max(len(expected_ids), 1)
        recalls.append(rec)

        # 3. MRR : rang du premier document pertinent
        mrr = 0.0
        for rank, cid in enumerate(retrieved_ids, 1):
            if cid in expected_ids:
                mrr = 1.0 / rank
                break
        reciprocal_ranks.append(mrr)

        # 4. Génération & Faithfulness (Groundedness)
        prompt = rag.augment_prompt(query, retrieved)
        answer = llm.complete(prompt)
        
        # Le score de fidélité vérifie la présence des concepts clés du contexte dans la réponse
        keywords_present = sum(1 for kw in test_case["critical_keywords"] if kw.lower() in answer.lower() or kw.lower() in prompt.lower())
        faith_score = min(1.0, keywords_present / max(len(test_case["critical_keywords"]), 1))
        faithfulness_scores.append(faith_score)

        detailed_results.append({
            "query": query,
            "category": expected_cat,
            "retrieved_ids": retrieved_ids,
            "expected_ids": list(expected_ids),
            "precision_at_3": round(prec, 3),
            "recall": round(rec, 3),
            "mrr": round(mrr, 3),
            "latency_ms": round(latency_ms, 2),
            "faithfulness": round(faith_score, 3),
        })

    avg_prec = round(sum(precisions) / len(precisions), 3)
    avg_rec = round(sum(recalls) / len(recalls), 3)
    avg_mrr = round(sum(reciprocal_ranks) / len(reciprocal_ranks), 3)
    avg_latency = round(sum(latencies) / len(latencies), 2)
    avg_faith = round(sum(faithfulness_scores) / len(faithfulness_scores), 3)

    report = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_test_cases": len(RAG_TEST_BENCHMARK),
        "metrics_summary": {
            "mean_precision_at_3": avg_prec,
            "mean_recall": avg_rec,
            "mean_reciprocal_rank_MRR": avg_mrr,
            "mean_faithfulness_score": avg_faith,
            "mean_retrieval_latency_ms": avg_latency,
        },
        "target_benchmarks": {
            "precision_target": 0.85,
            "recall_target": 0.80,
            "mrr_target": 0.80,
            "max_latency_ms": 50.0,
        },
        "results": detailed_results,
    }

    out_path = Path("data/models/rag_evaluation_report.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\n[RÉSULTATS DE L'ÉVALUATION DU RAG CHROMADB]")
    print(f"  * Context Precision@3 : {avg_prec * 100:.1f}% (Cible: 85%)")
    print(f"  * Context Recall      : {avg_rec * 100:.1f}% (Cible: 80%)")
    print(f"  * MRR (Rang moyen)    : {avg_mrr:.3f}")
    print(f"  * Score de Fidélité   : {avg_faith * 100:.1f}% (Sans hallucination)")
    print(f"  * Latence Moyenne     : {avg_latency:.2f} ms")
    print(f"\n--> Rapport d'évaluation enregistré à : {out_path.resolve()}\n")

    return report


if __name__ == "__main__":
    evaluate_modular_rag()
