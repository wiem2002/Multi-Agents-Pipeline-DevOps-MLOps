"""A2-S02 — Mémoire d'incidents et RAG (embeddings + ChromaDB top-k + filtres metadata).

INPUT  : texte du nouvel incident (+ label S04) ; base d'incidents historiques VALIDÉS + runbooks
CODE   : embeddings (SentenceTransformers all-MiniLM-L6-v2 si installé, sinon TF-IDF hors-ligne)
         → index ChromaDB (cosine) → requête top-k avec filtre where={"validated": True}
         → seuil de distance DIST_TAU → sinon NO_RELEVANT_MEMORY
OUTPUT : passages similaires {source_id, distance, catégorie, résolution historique} citables

Ce n'est PAS une preuve de cause : « similaire » ≠ « même cause ». Le RAG fournit du contexte
au RCA (S01), il ne déclenche aucune correction.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import AgentMessage, banner, save  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
TOP_K = 3


# ── 1) Embeddings : SentenceTransformers si dispo, sinon TF-IDF (même interface) ──────────
class Embedder:
    def __init__(self, corpus: list[str]) -> None:
        try:
            from sentence_transformers import SentenceTransformer
            self.model = SentenceTransformer("all-MiniLM-L6-v2")
            self.name, self.dist_tau = "sentence-transformers/all-MiniLM-L6-v2", 0.55
        except Exception:     # pas installé ou pas de réseau → repli déterministe
            from sklearn.feature_extraction.text import TfidfVectorizer
            self.model = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english")
            self.model.fit(corpus)
            self.name, self.dist_tau = "tfidf-1-2gram (fallback hors-ligne)", 0.82

    def __call__(self, texts: list[str]) -> list[list[float]]:
        if hasattr(self.model, "encode"):
            return self.model.encode(texts, normalize_embeddings=True).tolist()
        v = self.model.transform(texts).toarray()
        n = np.linalg.norm(v, axis=1, keepdims=True)
        return (v / np.where(n == 0, 1, n)).tolist()


# ── 2) Vector store : ChromaDB si dispo, sinon index numpy (même interface) ───────────────
class VectorStore:
    def __init__(self) -> None:
        try:
            import chromadb
            self.client = chromadb.EphemeralClient()
            import uuid                # une collection par chargement : la mémoire a pu grandir entre-temps
            self.col = self.client.create_collection(f"incident_memory_{uuid.uuid4().hex[:8]}",
                                                     metadata={"hnsw:space": "cosine"})
            self.backend = f"chromadb {chromadb.__version__}"
        except ImportError:
            self.col, self.backend, self.rows = None, "numpy-cosine (fallback)", []

    def add(self, ids, embeddings, documents, metadatas):
        if self.col is not None:
            self.col.upsert(ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas)
        else:
            self.rows += list(zip(ids, embeddings, documents, metadatas))

    def query(self, emb, k, where):
        if self.col is not None:
            r = self.col.query(query_embeddings=[emb], n_results=k, where=where)
            return [dict(id=i, distance=d, document=doc, meta=m) for i, d, doc, m in
                    zip(r["ids"][0], r["distances"][0], r["documents"][0], r["metadatas"][0])]
        rows = [r for r in self.rows if all(r[3].get(k2) == v for k2, v in where.items())]
        scored = [dict(id=i, distance=1 - float(np.dot(e, emb)), document=d, meta=m) for i, e, d, m in rows]
        return sorted(scored, key=lambda x: x["distance"])[:k]


class IncidentMemory:
    def __init__(self, history: list[dict]) -> None:
        docs = [f"{h['summary']}. {h['resolution']}" for h in history]
        self.embed = Embedder(docs)
        self.store = VectorStore()
        self.store.add(ids=[h["incident_id"] for h in history], embeddings=self.embed(docs), documents=docs,
                       metadatas=[{"service": h["service"], "category": h["category"],
                                   "validated": h["validated"]} for h in history])

    def search(self, incident_id: str, incident_text: str, k: int = TOP_K) -> AgentMessage:
        hits = self.store.query(self.embed([incident_text])[0], k, where={"validated": True})
        found = [h for h in hits if h["distance"] <= self.embed.dist_tau]
        model = f"{self.embed.name} + {self.store.backend} top-{k}, where validated=True, DIST_TAU={self.embed.dist_tau}"
        if not found:
            return AgentMessage(source_agent="A2", idea_id="A2-S02", message_type="MemoryContext",
                                input_id=incident_id, status="NO_RELEVANT_MEMORY", model=model,
                                payload={"query": incident_text, "closest_distance":
                                         round(hits[0]["distance"], 3) if hits else None,
                                         "reason": "aucun incident validé assez proche"})
        return AgentMessage(
            source_agent="A2", idea_id="A2-S02", message_type="MemoryContext", input_id=incident_id,
            status="CONTEXT_FOUND", model=model,
            payload={"query": incident_text,
                     "contexts": [{"source_id": h["id"], "distance": round(h["distance"], 3),
                                   "category": h["meta"]["category"], "service": h["meta"]["service"],
                                   "passage": h["document"]} for h in found],
                     "source_ids": [h["id"] for h in found],
                     "warning": "Similarité ≠ causalité : contexte à citer, pas correctif automatique."})


def load_memory(extra: list[dict] | None = None) -> IncidentMemory:
    """Historique de démonstration + incidents validés par un humain lors des exécutions précédentes."""
    hist = json.loads((DATA / "incident_history.json").read_text(encoding="utf-8"))
    known = {h["incident_id"] for h in hist}
    hist += [h for h in (extra or []) if h["incident_id"] not in known and h.get("validated")]
    return IncidentMemory(hist)


QUERIES = [
    ("INC-042", "prediction-api workers fail to boot after deployment: ModuleNotFoundError sklearn.ensemble._gb_losses "
                "when loading pickled model; InconsistentVersionWarning unpickle estimator 1.2.2 vs 1.5.2"),
    ("INC-086", "training job crashed: CUDA out of memory tried to allocate 2048 MiB, worker OOMKilled"),
    ("INC-099", "marketing dashboard colours look wrong on the CEO's tablet"),   # hors sujet
]


def main() -> dict:
    banner("A2-S02 · Mémoire d'incidents + RAG (embeddings + ChromaDB)")
    mem = load_memory()
    print(f"Index : {len(json.loads((DATA / 'incident_history.json').read_text(encoding="utf-8")))} incidents historiques "
          f"(dont 1 NON validé, exclu par le filtre) · embeddings = {mem.embed.name} · store = {mem.store.backend}")
    out = {}
    for iid, q in QUERIES:
        msg = mem.search(iid, q)
        save(msg, f"A2-S02_{iid}")
        print(f"\n[{iid}] « {q[:70]}… »\n   → {msg.status}")
        for c in msg.payload.get("contexts", []):
            print(f"   • {c['source_id']} [{c['category']}] distance={c['distance']} — {c['passage'][:85]}…")
        if msg.status != "CONTEXT_FOUND":
            print(f"   (distance la plus proche = {msg.payload['closest_distance']})")
        out[iid] = msg
    return out


if __name__ == "__main__":
    main()
