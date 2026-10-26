"""A2-S05 (niveau DL) — DeepLog : un LSTM apprend l'ORDRE normal des logs et signale ce qui sort du schéma.

INPUT  : séquence de templates Drain3 des logs normaux (3 000 lignes) + fenêtre de l'incident
CODE   : DeepLog (Du et al., ACM CCS 2017)
           1. Drain3 : chaque ligne → identifiant de template
           2. LSTM (PyTorch) : Embedding(32) → LSTM 2 couches(64) → Linear(V) → softmax
              entrée = les h=6 derniers templates, cible = le template suivant
           3. Détection : la ligne est ANORMALE si son template n'est pas dans le top-k prédit
              k est choisi sur une validation (≤ 1 % de fausses alertes sur des logs normaux jamais vus)
         Repli sans PyTorch : MLPClassifier scikit-learn (réseau de neurones dense) sur la même fenêtre.
OUTPUT : lignes anormales {evidence_id, raison, ce que le modèle attendait}, comparées à la règle de rareté

Pourquoi du DL ici ? La règle de rareté (s05_log_prediagnosis) ne voit que les messages JAMAIS vus.
Un worker qui redémarre en boucle n'écrit que des messages connus : seul un modèle de séquence le voit.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import AgentMessage, banner, save  # noqa: E402
from a2.s05_log_prediagnosis import TemplateParser, load  # noqa: E402

H = 6              # longueur de l'historique (fenêtre glissante)
MAX_FP = 0.01      # taux de fausses alertes toléré sur la validation
SEED = 0

try:
    import torch
    from torch import nn
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False


class Vocab:
    def __init__(self) -> None:
        self.idx = {"<UNK>": 0}
        self.names = ["<UNK>"]

    def add(self, t: str) -> int:
        if t not in self.idx:
            self.idx[t] = len(self.names)
            self.names.append(t)
        return self.idx[t]

    def get(self, t: str | None) -> int:
        return self.idx.get(t, 0) if t else 0


def windows(ids: list[int], h: int = H):
    X = np.array([ids[i - h:i] for i in range(h, len(ids))], dtype=np.int64)
    y = np.array(ids[h:], dtype=np.int64)
    return X, y


if HAS_TORCH:
    class LSTMNextTemplate(nn.Module):
        def __init__(self, vocab_size: int, emb: int = 32, hidden: int = 64, layers: int = 2):
            super().__init__()
            self.emb = nn.Embedding(vocab_size, emb)
            self.lstm = nn.LSTM(emb, hidden, num_layers=layers, batch_first=True)
            self.out = nn.Linear(hidden, vocab_size)

        def forward(self, x):
            h, _ = self.lstm(self.emb(x))
            return self.out(h[:, -1, :])          # logits du template suivant


class DeepLog:
    def __init__(self) -> None:
        self.parser, self.vocab = TemplateParser(), Vocab()
        self.backend = "PyTorch LSTM (2×64)" if HAS_TORCH else "sklearn MLPClassifier (repli sans PyTorch)"
        self.k = None
        self.report: dict = {}

    # ── entraînement ──────────────────────────────────────────────
    def fit(self, baseline_lines: list[str], epochs: int = 25) -> dict:
        ids = [self.vocab.add(self.parser.learn(l)) for l in baseline_lines]
        cut = int(len(ids) * 0.8)                                  # 80 % train / 20 % validation (dans le temps)
        Xtr, ytr = windows(ids[:cut])
        Xva, yva = windows(ids[cut:])
        V = len(self.vocab.names)
        if HAS_TORCH:
            torch.manual_seed(SEED)
            self.model = LSTMNextTemplate(V)
            opt = torch.optim.Adam(self.model.parameters(), lr=3e-3)
            lossf = nn.CrossEntropyLoss()
            Xt, yt = torch.tensor(Xtr), torch.tensor(ytr)
            g = torch.Generator().manual_seed(SEED)
            for _ in range(epochs):
                self.model.train()
                for b in torch.randperm(len(Xt), generator=g).split(128):
                    opt.zero_grad()
                    loss = lossf(self.model(Xt[b]), yt[b])
                    loss.backward()
                    opt.step()
            self.report["final_train_loss"] = round(loss.item(), 4)
        else:
            from sklearn.neural_network import MLPClassifier
            self.model = MLPClassifier(hidden_layer_sizes=(64,), max_iter=400, random_state=SEED)
            self.model.fit(self._onehot(Xtr, V), ytr)
        # choix de k sur la validation : plus petit k avec ≤ 1 % de fausses alertes
        ranks = self._ranks(Xva, yva)
        for k in range(1, V + 1):
            fp = float(np.mean(ranks >= k))
            if fp <= MAX_FP:
                self.k = k
                break
        self.report |= {"vocab_size": V, "train_windows": len(Xtr), "val_windows": len(Xva),
                        "top_k": self.k, "val_false_positive_rate": round(float(np.mean(ranks >= self.k)), 4),
                        "val_top1_accuracy": round(float(np.mean(ranks == 0)), 3)}
        return self.report

    def _onehot(self, X, V):
        out = np.zeros((len(X), X.shape[1] * V), dtype=np.float32)
        for j in range(X.shape[1]):
            out[np.arange(len(X)), j * V + X[:, j]] = 1
        return out

    def _proba(self, X) -> np.ndarray:
        V = len(self.vocab.names)
        if HAS_TORCH:
            self.model.eval()
            with torch.no_grad():
                return torch.softmax(self.model(torch.tensor(X)), dim=1).numpy()
        p = np.zeros((len(X), V))
        p[:, self.model.classes_] = self.model.predict_proba(self._onehot(X, V))
        return p

    def _ranks(self, X, y) -> np.ndarray:
        """Rang du vrai template dans la prédiction (0 = le plus probable)."""
        p = self._proba(X)
        true_p = p[np.arange(len(y)), y]
        return (p > true_p[:, None]).sum(1)

    # ── détection ─────────────────────────────────────────────────
    def detect(self, incident_logs: list[dict], incident_id: str) -> AgentMessage:
        model = f"Drain3 + DeepLog {self.backend}, h={H}, top-k={self.k}"
        if len(incident_logs) <= H:
            return AgentMessage(source_agent="A2", idea_id="A2-S05", message_type="SequenceAnomalies",
                                input_id=incident_id, status="INSUFFICIENT_DATA", model=model,
                                payload={"reason": f"moins de {H + 1} lignes"})
        ids = [self.vocab.get(self.parser.match(r["message"])) for r in incident_logs]
        X, y = windows(ids)
        p = self._proba(X)
        anomalies = []
        for j, (row, target) in enumerate(zip(p, y)):
            rec = incident_logs[j + H]
            top = np.argsort(row)[::-1][: self.k]
            if target == 0:
                reason = "template jamais vu"
            elif target not in top:
                reason = "ordre inattendu (template connu)"
            else:
                continue
            anomalies.append({"evidence_id": rec["id"], "reason": reason, "raw": rec["message"],
                              "p_model": round(float(row[target]), 4),
                              "expected": [self.vocab.names[t][:60] for t in top[:2]]})
        return AgentMessage(
            source_agent="A2", idea_id="A2-S05", message_type="SequenceAnomalies", input_id=incident_id,
            status="SEQUENCE_ANOMALIES_FOUND" if anomalies else "NO_UNUSUAL_PATTERN", model=model,
            payload={"lines_scored": len(y), "anomalies": anomalies, "training": self.report,
                     "warning": "anormal ≠ cause racine ; une ligne anormale perturbe aussi les prédictions suivantes"})


_DL: DeepLog | None = None


def get_deeplog() -> DeepLog:
    global _DL
    if _DL is None:
        _, baseline = load("HEALTHY")
        _DL = DeepLog()
        _DL.fit(baseline)
    return _DL


def main() -> dict:
    banner("A2-S05 (DL) · DeepLog : LSTM sur la séquence des logs")
    from a2.s05_log_prediagnosis import prediagnose
    dl = get_deeplog()
    r = dl.report
    print(f"Modèle : {dl.backend} · {r['vocab_size']} templates · {r['train_windows']} fenêtres d'entraînement")
    print(f"Validation sur logs normaux jamais vus : top-1 = {r['val_top1_accuracy']:.0%} · "
          f"k choisi = {r['top_k']} → fausses alertes = {r['val_false_positive_rate']:.1%}")
    out = {}
    for name in ["INC-042", "HEALTHY"]:
        logs, base = load(name)
        m = dl.detect(logs, name)
        save(m, f"A2-S05-DL_{name}")
        rare_ids = {s["evidence_id"] for s in prediagnose(logs, base).payload.get("suspect_lines", [])}
        print(f"\n[{name}] {m.status} · {len(m.payload['anomalies'])} lignes anormales sur {m.payload['lines_scored']}")
        for a in m.payload["anomalies"][:12]:
            tag = "" if a["evidence_id"] in rare_ids else "   ← vue SEULEMENT par le LSTM"
            print(f"   • {a['evidence_id']} [{a['reason']}] {a['raw'][:62]}{tag}")
        out[name] = m
    return out


if __name__ == "__main__":
    main()
