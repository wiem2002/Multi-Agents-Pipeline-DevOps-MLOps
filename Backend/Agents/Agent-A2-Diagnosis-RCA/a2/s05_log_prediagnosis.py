"""A2-S05 — Prédiagnostic des anomalies de logs (Drain3 + rareté de templates).

INPUT  : logs de la fenêtre d'un incident DÉJÀ ouvert par A1 + historique normal du service
CODE   : Drain3 (parsing de templates) → fréquence historique par template → règle de rareté
OUTPUT : liste priorisée des lignes inhabituelles (template, nb occurrences, evidence_id)

Drain3 transforme "latency_ms=87" / "latency_ms=112" en un même motif "latency_ms=<*>",
ce qui permet de compter des templates au lieu de chaînes toutes différentes.
"""
from __future__ import annotations

import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import AgentMessage, banner, save, show  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
MIN_OCCURRENCES = 3        # un template vu < 3 fois dans l'historique = rare
TOP_K = 10

logging.getLogger("drain3").setLevel(logging.ERROR)

try:
    from drain3 import TemplateMiner
    from drain3.template_miner_config import TemplateMinerConfig
    HAS_DRAIN3 = True
except ImportError:          # repli honnête : masquage regex (moins robuste que Drain3)
    HAS_DRAIN3 = False


class TemplateParser:
    """Enveloppe Drain3 ; repli regex si Drain3 n'est pas installé."""

    def __init__(self) -> None:
        self.backend = "drain3" if HAS_DRAIN3 else "regex-fallback"
        if HAS_DRAIN3:
            cfg = TemplateMinerConfig()
            cfg.profiling_enabled = False
            cfg.drain_sim_th = 0.5
            # masquage des valeurs variables avant clustering
            from drain3.masking import MaskingInstruction
            cfg.masking_instructions = [
                MaskingInstruction(r"\d+(\.\d+)?", "NUM"),
                MaskingInstruction(r"'[^']*'", "STR"),
            ]
            self.miner = TemplateMiner(config=cfg)

    def learn(self, line: str) -> str:
        if HAS_DRAIN3:
            return self.miner.add_log_message(line)["template_mined"]
        return self._regex(line)

    def match(self, line: str) -> str:
        """Associe une ligne à un template SANS modifier le modèle appris (None → nouveau)."""
        if HAS_DRAIN3:
            c = self.miner.match(line)
            return c.get_template() if c else None
        return self._regex(line)

    @staticmethod
    def _regex(line: str) -> str:
        line = re.sub(r"'[^']*'", "<STR>", line)
        return re.sub(r"\d+(\.\d+)?", "<NUM>", line)


def fit_baseline(baseline_lines: list[str]) -> tuple[TemplateParser, Counter]:
    """Apprend une fois les templates « habituels » (réutilisable par l'agent pour tous les incidents)."""
    parser = TemplateParser()
    return parser, Counter(parser.learn(l) for l in baseline_lines)


def prediagnose(incident_logs: list[dict], baseline_lines: list[str],
                fitted: tuple[TemplateParser, Counter] | None = None) -> AgentMessage:
    incident_id = incident_logs[0].get("incident_id", "UNKNOWN") if incident_logs else "UNKNOWN"
    if not incident_logs:
        return AgentMessage(source_agent="A2", idea_id="A2-S05", message_type="LogPrediagnosis",
                            input_id=incident_id, status="INSUFFICIENT_DATA", model="drain3",
                            payload={"reason": "aucune ligne de log dans la fenêtre"})

    # 1) apprentissage des templates "habituels" sur l'historique normal (ou modèle déjà appris)
    parser, baseline_counts = fitted or fit_baseline(baseline_lines)

    # 2) pour chaque ligne de l'incident : template + fréquence historique
    suspects, rare_templates = [], Counter()
    for rec in incident_logs:
        tpl = parser.match(rec["message"])
        count = baseline_counts.get(tpl, 0) if tpl else 0
        status = "RARE_TEMPLATE" if count < MIN_OCCURRENCES else "EXPECTED"
        if status == "RARE_TEMPLATE":
            key = tpl or parser._regex(rec["message"])
            rare_templates[key] += 1
            suspects.append({"evidence_id": rec["id"], "template": key,
                             "baseline_count": count, "raw": rec["message"]})

    # 3) priorisation : ERROR > WARNING > autres, puis template le plus rare
    sev = lambda s: 0 if "ERROR" in s["raw"] else 1 if "WARN" in s["raw"] else 2  # noqa: E731
    suspects.sort(key=lambda s: (sev(s), s["baseline_count"]))

    status = "SUSPICIOUS_LINES_FOUND" if suspects else "NO_UNUSUAL_PATTERN"
    return AgentMessage(
        source_agent="A2", idea_id="A2-S05", message_type="LogPrediagnosis", input_id=incident_id,
        status=status, model=f"{parser.backend} template mining + rareté (MIN_OCCURRENCES={MIN_OCCURRENCES})",
        payload={
            "lines_in_window": len(incident_logs),
            "lines_to_inspect": len(suspects),
            "volume_reduction_pct": round(100 * (1 - len(suspects) / len(incident_logs)), 1),
            "known_templates_in_baseline": len(baseline_counts),
            "new_templates": dict(rare_templates.most_common()),
            "suspect_lines": suspects[:TOP_K],
            "warning": "Rare ≠ cause racine : ces lignes sont des indices à transmettre à S01.",
        })


def load(window_name: str):
    windows = json.loads((DATA / "incident_log_windows.json").read_text(encoding="utf-8"))
    logs = [dict(r, incident_id=window_name) for r in windows[window_name]]
    baseline = (DATA / "service_logs_baseline.log").read_text(encoding="utf-8").splitlines()
    return logs, baseline


def main() -> dict:
    banner("A2-S05 · Prédiagnostic des logs (Drain3)")
    results = {}
    for name, label in [("INC-042", "positif : ImportError après déploiement"),
                        ("INC-086", "positif : CUDA out of memory"),
                        ("HEALTHY", "normal : aucune anomalie")]:
        logs, baseline = load(name)
        msg = prediagnose(logs, baseline)
        save(msg, f"A2-S05_{name}")
        p = msg.payload
        print(f"\n[{name}] {label}\n  statut={msg.status} | {p['lines_in_window']} lignes → "
              f"{p['lines_to_inspect']} à inspecter ({p['volume_reduction_pct']}% de réduction)")
        for s in p["suspect_lines"][:4]:
            print(f"   • {s['evidence_id']} (vu {s['baseline_count']}× avant) {s['raw'][:90]}")
        results[name] = msg
    edge = prediagnose([], [])
    print(f"\n[VIDE] cas limite : statut={edge.status}")
    return results


if __name__ == "__main__":
    main()
