"""A2-S03 — Génération de rapport d'incident contextualisé (Pydantic v2 + gabarit déterministe).

INPUT  : DiagnosisReport (S01) + preuves + AnomalyEvent + contexte mémoire (S02)
CODE   : 1. LLM (PE) rédige le résumé de relève à partir du rapport validé (si LLM configuré, cf. llm.py)
         2. modèle Pydantic RCAReport avec VALIDATEURS :
           - champs obligatoires, sévérité ∈ {SEV1..SEV4}
           - chronologie triée par horodatage
           - chaque hypothèse cite des evidence_ids présents dans le rapport
           - garde-fou de formulation : si statut ≠ CONFIRMED, le texte ne peut pas dire « confirmé »
         3. garde-fou d'ancrage : tout identifiant / nombre écrit par le LLM doit exister dans le rapport
            sinon le résumé LLM est REJETÉ et remplacé par le gabarit déterministe
         → rendu JSON (machine) + Markdown (humain).
OUTPUT : RCAReport sérialisé (.json) + rapport lisible (.md), statut « À CONFIRMER » visible
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import OUT, AgentMessage, banner, save  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"


class TimelineEvent(BaseModel):
    ts: str
    source: str
    evidence_id: str
    text: str


class Hypothesis(BaseModel):
    rank: int
    type: str
    statement: str
    support_share: float = Field(ge=0, le=1)
    evidence_ids: list[str] = Field(min_length=1)
    next_checks: list[str] = []


class RCAReport(BaseModel):
    incident_id: str = Field(pattern=r"^INC-\d+$")
    service_id: str
    severity: Literal["SEV1", "SEV2", "SEV3", "SEV4"]
    status: Literal["UNCONFIRMED", "NEEDS_HUMAN_REVIEW", "CONFIRMED"]
    summary: str = Field(min_length=20)
    timeline: list[TimelineEvent]
    hypotheses: list[Hypothesis]
    similar_incidents: list[str] = []
    limits: list[str]
    produced_by: str = "A2-S03"

    @field_validator("timeline")
    @classmethod
    def sort_timeline(cls, v):
        return sorted(v, key=lambda e: e.ts)                        # chronologie toujours ordonnée

    @model_validator(mode="after")
    def check_consistency(self):
        known = {e.evidence_id for e in self.timeline}
        for h in self.hypotheses:                                    # pas de preuve fantôme
            missing = set(h.evidence_ids) - known
            if missing:
                raise ValueError(f"hypothèse {h.type} cite des preuves absentes du rapport : {sorted(missing)}")
        if self.status != "CONFIRMED" and re.search(r"\bconfirm(é|ée|ed)\b", self.summary, re.I):
            raise ValueError("formulation interdite : le résumé dit « confirmé » alors que le statut ne l'est pas")
        return self


def build_report(case: dict, diagnosis: AgentMessage, memory: AgentMessage | None = None) -> RCAReport:
    ev = case["anomaly_event"]
    hyps = diagnosis.payload.get("hypotheses", [])
    cited = {i for h in hyps for i in h["evidence_ids"]}
    timeline = [TimelineEvent(ts=e["ts"], source=e["source"], evidence_id=e["id"], text=e["text"])
                for e in case["evidence"] if e["id"] in cited]
    timeline.append(TimelineEvent(ts=ev["detected_at"], source="A1", evidence_id=f"{ev['incident_id']}-DETECT",
                                  text=f"A1 AnomalyEvent: {ev['signal']}={ev['value']} (baseline {ev['baseline']})"))
    status = "UNCONFIRMED" if diagnosis.status == "DIAGNOSIS_PROPOSED" else "NEEDS_HUMAN_REVIEW"
    top = hyps[0] if hyps else None
    summary = (f"{ev['service_id']} : {ev['signal']} à {ev['value']} (normal {ev['baseline']}). "
               + (f"Hypothèse principale, à confirmer : {top['statement']}." if top else "Aucune hypothèse retenue."))
    return RCAReport(
        incident_id=ev["incident_id"], service_id=ev["service_id"], severity=ev["severity"], status=status,
        summary=summary, timeline=timeline, hypotheses=[Hypothesis(**{k: h[k] for k in Hypothesis.model_fields if k in h}) for h in hyps],
        similar_incidents=[c["source_id"] for c in memory.payload.get("contexts", [])] if memory else [],
        limits=["Corrélation temporelle ≠ causalité prouvée",
                "support_share n'est pas une probabilité calibrée",
                "Données de démonstration synthétiques"])


SUMMARY_SYSTEM = """Tu rédiges le résumé de relève d'un rapport d'incident MLOps pour l'ingénieur d'astreinte.
Règles :
- français, 2 à 3 phrases, 70 mots maximum ;
- utilise UNIQUEMENT les faits du RAPPORT fourni, n'invente aucun chiffre ni identifiant ;
- cite 2 à 4 identifiants de preuves entre parenthèses, ex. (DEP-311, LOG-122) ;
- rien n'est confirmé : écris « suspecté » ou « à confirmer », jamais « confirmé » ;
- termine par la prochaine vérification en lecture seule.
Réponds en JSON : {"summary": "..."}"""

ID_RE = re.compile(r"\b[A-Z]{2,4}-\d+\b")
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")


def grounding_errors(summary: str, report: RCAReport) -> list[str]:
    """Anti-hallucination : identifiants et nombres du texte doivent venir du rapport."""
    src = json.dumps(report.model_dump(), ensure_ascii=False)
    known_ids = set(ID_RE.findall(src))
    errs = [f"identifiant inconnu {i}" for i in ID_RE.findall(summary) if i not in known_ids]
    nums = {float(n.replace(",", ".")) for n in NUM_RE.findall(src)}
    nums |= {round(n * 100, 4) for n in nums}                   # 0.31 → 31 %
    text_wo_ids = ID_RE.sub("", summary)
    errs += [f"nombre non sourcé {n}" for n in NUM_RE.findall(text_wo_ids)
             if round(float(n.replace(",", ".")), 4) not in nums]
    return errs


def apply_summary(report: RCAReport, candidate: str, source: str) -> tuple[RCAReport, dict]:
    """Accepte le résumé (LLM) seulement s'il passe Pydantic ET l'ancrage ; sinon garde le gabarit."""
    errs = grounding_errors(candidate, report)
    if not errs:
        try:
            return RCAReport.model_validate(report.model_dump() | {"summary": candidate}), \
                {"summary_source": source, "accepted": True}
        except ValidationError as e:
            errs = [e.errors()[0]["msg"]]
    return report, {"summary_source": "template", "rejected_candidate": candidate[:160],
                    "rejected_from": source, "reasons": errs}


def llm_summary(report: RCAReport, llm) -> str:
    payload = report.model_dump(exclude={"limits", "produced_by"})
    res = llm.chat_json(SUMMARY_SYSTEM, "RAPPORT:\n" + json.dumps(payload, ensure_ascii=False))
    return str(res.data.get("summary", ""))


def to_markdown(r: RCAReport) -> str:
    lines = [f"# Rapport d'incident {r.incident_id} — {r.service_id}",
             f"**Sévérité :** {r.severity} · **Statut :** ⚠️ {r.status} (à confirmer par un humain)", "",
             f"**Résumé.** {r.summary}", "", "## Chronologie"]
    lines += [f"- `{e.ts}` [{e.source}] **{e.evidence_id}** — {e.text}" for e in r.timeline]
    lines += ["", "## Hypothèses classées"]
    for h in r.hypotheses:
        lines += [f"{h.rank}. **{h.type}** (soutien {h.support_share}) — {h.statement}",
                  f"   - Preuves : {', '.join(h.evidence_ids)}",
                  f"   - Vérifications suivantes : {'; '.join(h.next_checks) or '—'}"]
    if r.similar_incidents:
        lines += ["", f"**Incidents similaires (mémoire) :** {', '.join(r.similar_incidents)}"]
    lines += ["", "## Limites"] + [f"- {x}" for x in r.limits]
    return "\n".join(lines)


def main(diagnosis: AgentMessage | None = None, memory: AgentMessage | None = None) -> dict:
    banner("A2-S03 · Rapport d'incident contextualisé (Pydantic v2)")
    case = json.loads((DATA / "incidents.json").read_text(encoding="utf-8"))["INC-042"]
    if diagnosis is None:             # lancé seul : on rejoue S02 (mémoire) puis S01 (diagnostic)
        from a2.s01_root_cause_analysis import diagnose
        from a2.s02_incident_memory_rag import QUERIES, load_memory
        from llm import get_llm
        memory = memory or load_memory().search("INC-042", QUERIES[0][1])
        diagnosis = diagnose(case, memory, llm=get_llm(verbose=False))
    report = build_report(case, diagnosis, memory)
    from llm import get_llm
    llm = get_llm(verbose=False)
    if llm is not None:
        try:
            report, info = apply_summary(report, llm_summary(report, llm), f"LLM {llm.name}")
        except Exception as exc:  # noqa: BLE001
            info = {"summary_source": "template", "llm_error": f"{exc.__class__.__name__}: {str(exc)[:100]}"}
    else:
        info = {"summary_source": "template (LLM non configuré)"}
    print(f"Résumé de relève : {info.get('summary_source')}"
          + (f" — rejeté : {info['reasons']}" if info.get("reasons") else ""))
    md = to_markdown(report)
    (OUT / "A2-S03_INC-042_report.md").write_text(md, encoding="utf-8")
    msg = AgentMessage(source_agent="A2", idea_id="A2-S03", message_type="RCAReport", input_id=report.incident_id,
                       status=report.status,
                       model="LLM (PE) pour le résumé + Pydantic v2 RCAReport + garde-fou d'ancrage + gabarit Markdown",
                       payload=report.model_dump() | {"summary_generation": info})
    save(msg, "A2-S03_INC-042")
    print("\n✓ RCAReport valide → outputs/A2-S03_INC-042.json + outputs/A2-S03_INC-042_report.md\n")
    print("\n".join(md.splitlines()[:14]) + "\n   …")

    # Cas limites : le validateur refuse les rapports dangereux
    print("\n[Cas limites — le validateur Pydantic refuse :]")
    bad1 = report.model_dump() | {"summary": "Cause racine confirmée : conflit de dépendance sklearn."}
    bad2 = report.model_dump()
    bad2["hypotheses"] = [dict(bad2["hypotheses"][0], evidence_ids=["LOG-777"])]
    for name, payload in [("« confirmée » alors que statut UNCONFIRMED", bad1), ("preuve LOG-777 absente", bad2)]:
        try:
            RCAReport.model_validate(payload)
            print(f"   ? {name} : accepté (inattendu)")
        except ValidationError as e:
            print(f"   ✗ {name} → refusé : {e.errors()[0]['msg'][:95]}")

    # Sortie LLM SIMULÉE dangereuse : le garde-fou doit la rejeter
    fake = "La cause est confirmée : conflit sklearn (LOG-999), 47 % des requêtes perdues."
    _, info_bad = apply_summary(report, fake, "LLM simulé")
    print(f"   ✗ résumé LLM simulé « {fake[:60]}… » → rejeté : {info_bad['reasons']}")
    return {"report": msg}


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    main()
