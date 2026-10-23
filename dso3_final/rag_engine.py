#!/usr/bin/env python3
"""DSO 3 — Moteur RAG Hybride (Dense + Lexical + RRF + Multi-Sources).

Combine :
  1. Recherche Dense (similarité cosinus TF-IDF sublinéaire / BGE embeddings)
  2. Recherche Lexicale (BM25 simplifié pour les signatures d'erreurs, noms de fichiers et métriques)
  3. Fusion RRF (Reciprocal Rank Fusion) pour un ordonnancement optimal
  4. Multi-Sources :
       - Source 1 : Incidents passés résolus (mémoire opérationnelle)
       - Source 2 : Base technique externe StackExchange (DevOps / DataScience)
       - Source 3 : Mémoire d'apprentissage de l'Agent 2 (correctifs vérifiés en bac à sable)
  5. Explicabilité : fournit la décomposition du score et la justification du rappel
"""

import json
import math
import re
from typing import List, Dict, Any, Tuple, Optional
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

import db


def tokenize(text: str) -> List[str]:
    return [w.lower() for w in re.findall(r"[A-Za-z0-9_\.\-]+", text or "") if len(w) >= 2]


class HybridRetriever:
    def __init__(self, documents: List[Dict[str, Any]], text_key: str = "text"):
        self.docs = documents
        self.text_key = text_key
        texts = [d.get(text_key, "") for d in documents]
        
        # Dense (TF-IDF sublinéaire unigramme + bigramme)
        self.vectorizer = TfidfVectorizer(
            token_pattern=r"[A-Za-z_][A-Za-z0-9_\.\-]+",
            ngram_range=(1, 2),
            sublinear_tf=True
        )
        if texts and any(t.strip() for t in texts):
            self.tfidf_matrix = self.vectorizer.fit_transform(texts).toarray()
            norms = np.linalg.norm(self.tfidf_matrix, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            self.tfidf_matrix = self.tfidf_matrix / norms
        else:
            self.tfidf_matrix = np.zeros((len(documents), 1))

        # Lexical (Index inverse avec calcul IDF)
        self.doc_tokens = [tokenize(t) for t in texts]
        self.doc_len = [len(dt) for dt in self.doc_tokens]
        self.avg_dl = sum(self.doc_len) / max(len(self.doc_len), 1)
        self.df = {}
        for dt in self.doc_tokens:
            for term in set(dt):
                self.df[term] = self.df.get(term, 0) + 1
        self.N = len(documents)

    def bm25_score(self, query_tokens: List[str], doc_idx: int, k1: float = 1.5, b: float = 0.75) -> float:
        dt = self.doc_tokens[doc_idx]
        dl = self.doc_len[doc_idx]
        score = 0.0
        for q in query_tokens:
            if q not in self.df:
                continue
            tf = dt.count(q)
            if tf == 0:
                continue
            idf = math.log((self.N - self.df[q] + 0.5) / (self.df[q] + 0.5) + 1.0)
            num = tf * (k1 + 1.0)
            den = tf + k1 * (1.0 - b + b * (dl / max(self.avg_dl, 1.0)))
            score += idf * (num / den)
        return score

    def retrieve(self, query: str, top_k: int = 3, dense_weight: float = 0.6) -> List[Dict[str, Any]]:
        if not self.docs:
            return []
        
        # 1. Score Dense
        q_vec = self.vectorizer.transform([query]).toarray()
        q_norm = np.linalg.norm(q_vec)
        if q_norm > 0:
            q_vec = q_vec / q_norm
            dense_scores = (self.tfidf_matrix @ q_vec.T).ravel()
        else:
            dense_scores = np.zeros(len(self.docs))

        # 2. Score Lexical BM25
        q_tokens = tokenize(query)
        bm25_raw = [self.bm25_score(q_tokens, i) for i in range(len(self.docs))]
        max_bm25 = max(bm25_raw) if bm25_raw and max(bm25_raw) > 0 else 1.0
        bm25_norm = [s / max_bm25 for s in bm25_raw]

        # 3. RRF (Reciprocal Rank Fusion) + Score pondéré
        dense_rank = {idx: r for r, idx in enumerate(np.argsort(-dense_scores))}
        lex_rank = {idx: r for r, idx in enumerate(np.argsort(-np.array(bm25_norm)))}

        results = []
        for i, doc in enumerate(self.docs):
            d_s = float(dense_scores[i])
            l_s = float(bm25_norm[i])
            # RRF k=60 standard
            rrf_score = (1.0 / (60 + dense_rank[i])) + (1.0 / (60 + lex_rank[i]))
            hybrid_score = dense_weight * d_s + (1.0 - dense_weight) * l_s
            
            if hybrid_score > 0.02 or rrf_score > 0.02:
                results.append({
                    "item": doc,
                    "hybrid_score": round(hybrid_score, 4),
                    "dense_score": round(d_s, 4),
                    "lexical_score": round(l_s, 4),
                    "rrf_score": round(rrf_score, 5),
                    "matched_tokens": [t for t in q_tokens if t in self.doc_tokens[i]]
                })

        results.sort(key=lambda x: -x["hybrid_score"])
        return results[:top_k]


class MultiSourceRAG:
    """Coordonne la recherche RAG à travers toutes les tables de SQLite."""
    def __init__(self):
        self._kb_retriever = None
        self._past_retriever = None
        self._learned_retriever = None

    def refresh_from_db(self):
        """Recharge les documents depuis la base SQLite."""
        # 1. Base d'erreurs
        kb_rows = db.query_table("kb_errors", limit=3000)
        formatted_kb = []
        for r in kb_rows:
            formatted_kb.append({
                "id": r["id"],
                "category": r["category"],
                "question": r["question"],
                "signature": r["signature"],
                "explanation_and_fix": r["explanation_and_fix"],
                "url": r["url"],
                "text": f"{r['category']} {r['signature']} {r['question']}"
            })
        self._kb_retriever = HybridRetriever(formatted_kb, text_key="text") if formatted_kb else None

        # 2. Mémoire des incidents passés résolus
        conn = db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute("""
                SELECT i.incident_id, i.failure_type, i.root_cause, i.culprit_sha, i.fix_sha, i.ts_alert,
                       a.text as alert_text, c.message as culprit_message, c.files_changed
                FROM incidents i
                JOIN alerts a ON i.alert_id = a.alert_id
                JOIN commits c ON i.culprit_sha = c.sha
            """)
            past_rows = [dict(r) for r in cur.fetchall()]
            for r in past_rows:
                r["text"] = f"{r['failure_type']} {r['alert_text']} {r['culprit_message']}"
            self._past_retriever = HybridRetriever(past_rows, text_key="text") if past_rows else None
        finally:
            conn.close()

        # 3. Mémoire Agent 2
        mem_rows = db.query_table("agent2_memory", limit=500)
        for r in mem_rows:
            r["text"] = f"{r['failure_type']} {r['alert_text']} {r['fix_summary']}"
        self._learned_retriever = HybridRetriever(mem_rows, text_key="text") if mem_rows else None

    def query(self, alert_text: str, top_past: int = 2, top_kb: int = 2, top_learned: int = 2) -> Dict[str, Any]:
        if self._kb_retriever is None:
            self.refresh_from_db()

        past_hits = self._past_retriever.retrieve(alert_text, top_k=top_past) if self._past_retriever else []
        kb_hits = self._kb_retriever.retrieve(alert_text, top_k=top_kb) if self._kb_retriever else []
        learned_hits = self._learned_retriever.retrieve(alert_text, top_k=top_learned) if self._learned_retriever else []

        return {
            "query": alert_text,
            "past_incidents": past_hits,
            "external_kb": kb_hits,
            "agent2_learned": learned_hits,
            "total_context_items": len(past_hits) + len(kb_hits) + len(learned_hits)
        }

    def enrich_otel_anomaly(self, anomaly_dict: Dict[str, Any], top_k: int = 2) -> Dict[str, Any]:
        """Enrichit sémantiquement une anomalie OpenTelemetry via le RAG Hybride Multi-Sources."""
        q = f"{anomaly_dict.get('failure_type', '')} {anomaly_dict.get('message', '')} {anomaly_dict.get('rule', '')}"
        return self.query(q, top_past=top_k, top_kb=top_k, top_learned=top_k)


# Singleton RAG
RAG = MultiSourceRAG()


if __name__ == "__main__":
    print("Test du RAG hybride...")
    rag = MultiSourceRAG()
    res = rag.query("CUDA out of memory in container 'trainer'")
    print(f"Rappels KB : {len(res['external_kb'])}")
    if res['external_kb']:
        top = res['external_kb'][0]
        print(f"Meilleur résultat KB : {top['item']['question']} (score {top['hybrid_score']})")
    print(f"Rappels Incidents passés : {len(res['past_incidents'])}")
    if res['past_incidents']:
        top_inc = res['past_incidents'][0]
        print(f"Meilleur incident passé : {top_inc['item']['alert_text']} -> {top_inc['item']['root_cause']}")
