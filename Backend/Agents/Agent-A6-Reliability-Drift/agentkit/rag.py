"""RAG — base de connaissances procédurale (runbooks, politiques, postmortems) avec recherche HYBRIDE.

    documents Markdown ─▶ découpage par section (## …) ─▶ 2 index :
        • BM25 (lexical)  : excellent sur les messages d'erreur exacts (« ModuleNotFoundError », « OOMKilled »)
        • dense (sémantique) : SentenceTransformers multilingue si installé, sinon LSA (TF-IDF + SVD) hors-ligne
    ─▶ fusion RRF (Reciprocal Rank Fusion) ─▶ meilleur passage par document ─▶ citations [doc_id]

Pourquoi hybride ? Les requêtes d'un agent mélangent des lignes de log en anglais (lexical) et des
questions en français (« peut-on déployer ? ») : aucune des deux méthodes ne gagne seule (cf. eval_retrieval).
Mémoire épisodique (incidents passés) = A2-S02 / ChromaDB ; ici = mémoire PROCÉDURALE (que faire, quelles règles).
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

KB_DIR = Path(__file__).resolve().parents[1] / "knowledge"
STOP = set("""le la les un une des de du d l et ou en au aux a à est sont pour par sur dans avec sans que qui
quoi ce cet cette ces se sa son ses leur leurs ne pas plus on il elle ils nous vous je tu y si the a an of to in
on for and or is are was be with from by at as it this that not no""".split())


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def tokenize(text: str) -> list[str]:
    toks = re.findall(r"[a-z0-9_]+", normalize(text))
    out = []
    for t in toks:
        if t in STOP or len(t) < 2:
            continue
        out.append(t)
        if "_" in t:                                   # sklearn.ensemble._gb_losses → gb, losses
            out += [p for p in t.split("_") if len(p) > 1]
    return out


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    doc_type: str
    title: str
    section: str
    text: str
    meta: dict


def parse_doc(path: Path) -> tuple[dict, str]:
    raw = path.read_text(encoding="utf-8")
    meta, body = {}, raw
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
    if m:
        body = m.group(2)
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                v = v.strip()
                meta[k.strip()] = [x.strip() for x in v[1:-1].split(",") if x.strip()] if v.startswith("[") else v
    return meta, body


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.4, b: float = 0.75) -> None:
        self.docs, self.k1, self.b = docs, k1, b
        self.avgdl = sum(map(len, docs)) / max(1, len(docs))
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.tf = [Counter(d) for d in docs]

    def scores(self, q: list[str]) -> np.ndarray:
        out = np.zeros(len(self.docs))
        for i, (tf, d) in enumerate(zip(self.tf, self.docs)):
            denom_norm = self.k1 * (1 - self.b + self.b * len(d) / self.avgdl)
            for t in q:
                if t in tf:
                    out[i] += self.idf[t] * tf[t] * (self.k1 + 1) / (tf[t] + denom_norm)
        return out


class DenseIndex:
    """SentenceTransformers multilingue si disponible (modèle déjà en cache), sinon LSA hors-ligne."""

    def __init__(self, texts: list[str]) -> None:
        self.model = None
        try:
            from sentence_transformers import SentenceTransformer
            self.model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
            self.name = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
            self.M = self.model.encode(texts, normalize_embeddings=True)
        except Exception:  # noqa: BLE001 — pas installé / pas de réseau → LSA
            from sklearn.decomposition import TruncatedSVD
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.pipeline import FeatureUnion
            self.vec = FeatureUnion([
                ("w", TfidfVectorizer(preprocessor=normalize, ngram_range=(1, 2), sublinear_tf=True)),
                ("c", TfidfVectorizer(preprocessor=normalize, analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)),
            ])
            X = self.vec.fit_transform(texts)
            k = max(2, min(96, X.shape[0] - 1, X.shape[1] - 1))
            self.svd = TruncatedSVD(n_components=k, random_state=0).fit(X)
            self.M = self._norm(self.svd.transform(X))
            self.name = f"LSA (TF-IDF mots+caractères → SVD {k} dim., repli hors-ligne)"

    @staticmethod
    def _norm(M):
        n = np.linalg.norm(M, axis=1, keepdims=True)
        return M / np.where(n == 0, 1, n)

    def scores(self, query: str) -> np.ndarray:
        if self.model is not None:
            q = self.model.encode([query], normalize_embeddings=True)[0]
        else:
            q = self._norm(self.svd.transform(self.vec.transform([query])))[0]
        return self.M @ q


class KnowledgeBase:
    def __init__(self, root: Path = KB_DIR) -> None:
        self.chunks: list[Chunk] = []
        self.docs: dict[str, dict] = {}
        for path in sorted(root.rglob("*.md")):
            meta, body = parse_doc(path)
            doc_id = meta.get("id", path.stem)
            self.docs[doc_id] = meta | {"path": str(path.relative_to(root))}
            parts = re.split(r"^## ", body, flags=re.M)
            for j, part in enumerate(p for p in parts if p.strip()):
                head, _, rest = part.partition("\n")
                section = head.strip() if rest else "Résumé"
                text = rest.strip() if rest else head.strip()
                self.chunks.append(Chunk(f"{doc_id}#{j + 1}", doc_id, meta.get("type", "doc"),
                                         meta.get("title", doc_id), section, text, meta))
        full = [f"{c.title}. {c.section}. {c.text} {' '.join(c.meta.get('categories', []))} "
                f"{' '.join(c.meta.get('signals', []))}" for c in self.chunks]
        self.bm25 = BM25([tokenize(t) for t in full])
        self.dense = DenseIndex(full)

    @property
    def backend(self) -> str:
        return f"hybride BM25 + {self.dense.name} (fusion RRF)"

    def search(self, query: str, k: int = 3, doc_type: str | None = None, mode: str = "hybrid",
               category: str | None = None) -> list[dict]:
        idx = [i for i, c in enumerate(self.chunks)
               if (doc_type is None or c.doc_type == doc_type)
               and (category is None or category in c.meta.get("categories", []))]
        if not idx:
            return []
        bm = self.bm25.scores(tokenize(query))[idx]
        de = self.dense.scores(query)[idx]
        if mode == "bm25":
            fused = bm
        elif mode == "dense":
            fused = de
        else:                                             # RRF : 1/(60 + rang) sommé sur les deux index
            r_bm = np.argsort(np.argsort(-bm))
            r_de = np.argsort(np.argsort(-de))
            fused = 1 / (60 + r_bm) + 1 / (60 + r_de)
            fused = np.where(bm <= 0, fused * 0.85, fused)  # léger malus sans aucun terme commun
        best: dict[str, tuple[float, int]] = {}
        for local, score in enumerate(fused):
            c = self.chunks[idx[local]]
            if c.doc_id not in best or score > best[c.doc_id][0]:
                best[c.doc_id] = (float(score), idx[local])
        ranked = sorted(best.items(), key=lambda kv: -kv[1][0])[:k]
        out = []
        for doc_id, (score, i) in ranked:
            c = self.chunks[i]
            out.append({"doc_id": doc_id, "type": c.doc_type, "title": c.title, "section": c.section,
                        "score": round(score, 4), "passage": c.text[:420],
                        "categories": list(c.meta.get("categories", []))})
        return out

    def get(self, doc_id: str) -> dict | None:
        parts = [c for c in self.chunks if c.doc_id == doc_id]
        if not parts:
            return None
        return {"doc_id": doc_id, "title": parts[0].title, "type": parts[0].doc_type,
                "sections": {c.section: c.text for c in parts}}


_KB: KnowledgeBase | None = None


def get_kb() -> KnowledgeBase:
    global _KB
    if _KB is None:
        _KB = KnowledgeBase()
    return _KB


def eval_retrieval(kb: KnowledgeBase | None = None, k: int = 3) -> dict:
    """Recall@k et MRR sur des requêtes annotées (knowledge/eval_queries.json), pour les 3 modes."""
    kb = kb or get_kb()
    queries = json.loads((KB_DIR / "eval_queries.json").read_text(encoding="utf-8"))
    res = {}
    for mode in ("bm25", "dense", "hybrid"):
        hits, rr = 0, 0.0
        for q in queries:
            got = [d["doc_id"] for d in kb.search(q["query"], k=10, mode=mode)]
            rank = next((i for i, d in enumerate(got) if d in q["relevant"]), None)
            hits += rank is not None and rank < k
            rr += 1 / (rank + 1) if rank is not None else 0
        res[mode] = {f"recall@{k}": round(hits / len(queries), 3), "mrr": round(rr / len(queries), 3)}
    res["n_queries"] = len(queries)
    res["dense_backend"] = kb.dense.name
    return res


if __name__ == "__main__":
    kb = get_kb()
    print(f"{len(kb.docs)} documents, {len(kb.chunks)} passages · {kb.backend}")
    for q in ["ModuleNotFoundError sklearn.ensemble._gb_losses after deployment",
              "peut-on déployer une nouvelle version si le budget d'erreur est presque épuisé ?"]:
        print(f"\n« {q} »")
        for h in kb.search(q):
            print(f"   {h['doc_id']:<18} {h['score']:.4f}  {h['title'][:70]}")
    print("\nÉvaluation de la récupération :", json.dumps(eval_retrieval(kb), indent=1, ensure_ascii=False))
