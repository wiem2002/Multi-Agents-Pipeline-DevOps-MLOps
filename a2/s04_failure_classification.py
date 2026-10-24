"""A2-S04 — Classification des types d'échec (ML supervisé : TF-IDF + sélection de modèle).

INPUT  : message d'échec CI/applicatif (texte) ; corpus étiqueté CODE / DEPENDENCY / DATA / INFRA
CODE   : TF-IDF mots (1-2 grammes) + TF-IDF caractères (3-5 grammes, v4) → 4 modèles candidats comparés
         en validation croisée « leave-one-template-out » (6 plis : chaque gabarit d'erreur est tour à tour
         totalement absent de l'entraînement → mesure la généralisation à des formulations jamais vues) :
           LogisticRegression · LinearSVC (+ calibration sigmoïde) · ComplementNB · RandomForest
         → le meilleur macro-F1 est ré-entraîné sur tout le corpus et servi
         + porte d'abstention : score max < TAU  ou  texte hors distribution (OOD) → UNKNOWN
OUTPUT : FailureClassification {label, score, review, top_terms}

Pourquoi pas un LLM / XGBoost ? Sur du texte TF-IDF, la régression logistique est une baseline
forte, rapide, explicable (poids par mot) et donne des scores. XGBoost/LLM seulement si un gain
est mesuré sur un vrai corpus annoté.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.naive_bayes import ComplementNB
from sklearn.svm import LinearSVC
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.pipeline import FeatureUnion

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import AgentMessage, banner, save  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
LABELS = ["CODE", "DATA", "DEPENDENCY", "INFRA"]
TAU = 0.50          # score max minimal pour accepter le label
OOD_TAU = 0.15      # similarité cosinus max (mots) au corpus d'entraînement en dessous → hors distribution
N_TEMPLATES = 6     # gabarits par classe dans le corpus synthétique (plis de la validation croisée)


def make_vectorizer() -> FeatureUnion:
    """v4 : les n-grammes de CARACTÈRES rendent le modèle robuste aux formulations jamais vues
    (ex. « OutOfMemoryError » partage « emory », « Error » avec « exceeded memory limit »).
    Mesuré en leave-one-template-out : macro-F1 LinearSVC 0,48 (mots seuls) → 0,72 (mots + caractères)."""
    return FeatureUnion([
        ("word", TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True, stop_words="english",
                                 token_pattern=r"[A-Za-z_][A-Za-z_\.]+")),
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=2)),
    ])


CANDIDATES = {
    "LogisticRegression": lambda: LogisticRegression(max_iter=2000, C=4.0),
    "LinearSVC+calibration": lambda: CalibratedClassifierCV(LinearSVC(C=1.0), method="sigmoid", cv=3),
    "ComplementNB": lambda: ComplementNB(alpha=0.3),
    "RandomForest": lambda: RandomForestClassifier(n_estimators=300, random_state=0),
}


class FailureClassifier:
    def __init__(self) -> None:
        self.vec = make_vectorizer()
        self.clf = None
        self.model_name = None
        self.metrics: dict = {}

    def _coef(self):
        """Poids linéaires (explicabilité) quand le modèle en a."""
        if hasattr(self.clf, "coef_"):
            return self.clf.coef_
        if isinstance(self.clf, CalibratedClassifierCV):
            return np.mean([c.estimator.coef_ for c in self.clf.calibrated_classifiers_], axis=0)
        if isinstance(self.clf, ComplementNB):
            return self.clf.feature_log_prob_ - self.clf.feature_log_prob_.mean(0)
        return None

    def fit_and_evaluate(self, rows: list[dict]) -> dict:
        """Évaluation SANS fuite, version v4 : validation croisée « leave-one-template-out ».
        Pli k = le gabarit n°k de CHAQUE classe est retiré de l'entraînement et sert de test
        (≈ split par dépôt / dans le temps). On compare les 4 modèles sur les mêmes plis, puis on
        calcule la matrice de confusion sur les prédictions hors-pli (chaque message prédit une fois,
        par un modèle qui n'a jamais vu son gabarit)."""
        texts = [r["text"] for r in rows]
        labels = np.array([r["label"] for r in rows])
        fold = np.array([int(r["template_id"].rsplit("-", 1)[1]) for r in rows])
        folds = sorted(set(fold))
        scores = {name: [] for name in CANDIDATES}
        oof = {name: np.empty(len(rows), dtype=object) for name in CANDIDATES}
        oof_p = {name: np.zeros(len(rows)) for name in CANDIDATES}
        for k in folds:
            tr, te = fold != k, fold == k
            vec = make_vectorizer().fit([t for t, m in zip(texts, tr) if m])
            Xtr = vec.transform([t for t, m in zip(texts, tr) if m])
            Xte = vec.transform([t for t, m in zip(texts, te) if m])
            for name, make in CANDIDATES.items():
                m = make().fit(Xtr, labels[tr])
                proba = m.predict_proba(Xte)
                pred = m.classes_[proba.argmax(1)]
                oof[name][te], oof_p[name][te] = pred, proba.max(1)
                scores[name].append(f1_score(labels[te], pred, average="macro"))
        leaderboard = {n: round(float(np.mean(v)), 3) for n, v in scores.items()}
        self.model_name = max(leaderboard, key=leaderboard.get)
        pred, pmax = oof[self.model_name], oof_p[self.model_name]
        accepted = pmax >= TAU
        self.metrics = {
            "leaderboard_macro_f1": dict(sorted(leaderboard.items(), key=lambda kv: -kv[1])),
            "leaderboard_std": {n: round(float(np.std(v)), 3) for n, v in scores.items()},
            "selected_model": self.model_name,
            "coverage_at_tau": round(float(accepted.mean()), 3),
            "accuracy_when_accepted": round(float((pred[accepted] == labels[accepted]).mean()), 3) if accepted.any() else None,
            "accuracy_without_gate": round(float((pred == labels).mean()), 3),
            "split": f"leave-one-template-out ({len(folds)} plis : chaque gabarit jamais vu à l'entraînement)",
            "train_size": int((fold != folds[0]).sum()), "test_size": int((fold == folds[0]).sum()),
            "macro_f1": round(f1_score(labels, pred, average="macro"), 3),
            "confusion_matrix": {"labels": LABELS,
                                 "matrix": confusion_matrix(labels, pred, labels=LABELS).tolist()},
            "report": classification_report(labels, pred, labels=LABELS, output_dict=True, zero_division=0),
        }
        # modèle servi = ré-entraîné sur tout le corpus après évaluation
        self.vec = make_vectorizer()
        self.Xtr_vec = self.vec.fit_transform(texts)
        self._word = self.vec.transformer_list[0][1]
        self.Xtr_word = self._word.transform(texts)
        self.clf = CANDIDATES[self.model_name]().fit(self.Xtr_vec, labels)
        return self.metrics

    def top_terms(self, x, label: str, k: int = 4) -> list[str]:
        """Explicabilité : les mots du message qui poussent le plus vers le label."""
        coef = self._coef()
        if coef is None:
            return []
        idx = list(self.clf.classes_).index(label)
        contrib = x.toarray()[0] * coef[idx]
        names = self.vec.get_feature_names_out()
        order = [i for i in np.argsort(contrib)[::-1] if contrib[i] > 0 and names[i].startswith("word__")]
        return [names[i].split("__", 1)[1] for i in order[:k]]

    def classify(self, text: str, input_id: str = "ad-hoc") -> AgentMessage:
        x = self.vec.transform([text])
        xw = self._word.transform([text])
        if xw.nnz == 0:
            return self._msg(input_id, "UNKNOWN", {"label": "UNKNOWN", "review": True,
                                                   "reason": "aucun terme connu du vocabulaire"})
        proba = self.clf.predict_proba(x)[0]
        best = int(np.argmax(proba))
        label, score = self.clf.classes_[best], float(proba[best])
        max_sim = float(cosine_similarity(xw, self.Xtr_word).max())   # OOD mesuré sur les MOTS
        scores = {c: round(float(p), 3) for c, p in zip(self.clf.classes_, proba)}

        # ── porte d'abstention (if/else) ─────────────────────────────
        if max_sim < OOD_TAU:
            return self._msg(input_id, "UNKNOWN", {"label": "UNKNOWN", "review": True, "scores": scores,
                             "max_similarity_to_train": round(max_sim, 3), "reason": "hors distribution (OOD)"})
        if score < TAU:
            return self._msg(input_id, "UNKNOWN", {"label": "UNKNOWN", "review": True, "scores": scores,
                             "max_similarity_to_train": round(max_sim, 3), "reason": f"score {score:.2f} < TAU {TAU}"})
        return self._msg(input_id, "CLASSIFIED", {
            "label": label, "score": round(score, 3), "review": False, "scores": scores,
            "max_similarity_to_train": round(max_sim, 3), "top_terms": self.top_terms(x, label),
            "note": "score non calibré : à calibrer (reliability diagram) sur données réelles"})

    def _msg(self, input_id, status, payload) -> AgentMessage:
        payload["eval_on_synthetic_test"] = {"macro_f1": self.metrics.get("macro_f1")}
        return AgentMessage(source_agent="A2", idea_id="A2-S04", message_type="FailureClassification",
                            input_id=input_id, status=status,
                            model=f"TF-IDF mots(1-2) + caractères(3-5) + {self.model_name} (meilleur des 4, CV leave-one-template-out) · sklearn",
                            payload=payload)


def load_corpus() -> list[dict]:
    with open(DATA / "ci_failures_labeled.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


_MODEL: FailureClassifier | None = None


def get_model() -> FailureClassifier:
    global _MODEL
    if _MODEL is None:
        _MODEL = FailureClassifier()
        _MODEL.fit_and_evaluate(load_corpus())
    return _MODEL


CASES = [
    ("INC-042", "ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'"),
    ("RUN-090", "ERROR: ResolutionImpossible: cannot install pandas==2.2 because numpy 1.21 requires pandas<2.0"),
    ("INC-086", "torch.cuda.OutOfMemoryError: CUDA out of memory. Tried to allocate 2048 MiB"),
    ("RUN-091", "ValueError: X has 33 features, but model is expecting 34 features"),
    ("RUN-092", "Segmentation fault (core dumped) in libfoo.so while linking rust crate"),  # jamais vu
]


def main() -> dict:
    banner("A2-S04 · Classification des types d'échec (TF-IDF + comparaison de 4 modèles ML)")
    m = get_model()
    met = m.metrics
    print(f"\nCorpus SYNTHÉTIQUE, split = {met['split']}")
    print("Comparaison de 4 modèles (macro-F1 sur formulations jamais vues) :")
    for name, f1 in met["leaderboard_macro_f1"].items():
        print(f"   {name:<24}{f1}{'   ← retenu' if name == met['selected_model'] else ''}")
    print(f"→ macro-F1 hors-pli (toutes formulations jamais vues) = {met['macro_f1']}")
    print("Matrice de confusion (lignes=vrai, colonnes=prédit)", met["confusion_matrix"]["labels"])
    for lab, row in zip(LABELS, met["confusion_matrix"]["matrix"]):
        print(f"   {lab:<11}{row}")
    print(f"Porte d'abstention TAU={TAU} : accuracy sans porte = {met['accuracy_without_gate']} | "
          f"le modèle répond sur {met['coverage_at_tau']:.0%} des cas avec accuracy = {met['accuracy_when_accepted']} "
          f"(le reste → UNKNOWN / revue humaine)")
    out = {}
    for cid, text in CASES:
        msg = m.classify(text, cid)
        save(msg, f"A2-S04_{cid}")
        p = msg.payload
        extra = f"score={p.get('score')} mots-clés={p.get('top_terms')}" if msg.status == "CLASSIFIED" else p["reason"]
        print(f"\n[{cid}] {text[:80]}\n   → {p['label']} ({msg.status}) {extra}")
        out[cid] = msg
    return out


if __name__ == "__main__":
    main()
