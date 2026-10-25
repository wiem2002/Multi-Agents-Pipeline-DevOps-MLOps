"""A2-S01 — Analyse autonome des causes racines (corrélation temporelle + hypothèses + validateur de preuves).

INPUT  : AnomalyEvent (A1) + magasin de preuves horodatées (logs, CI, déploiements, MLflow, métriques)
         + contexte mémoire S02 (incidents similaires)
CODE   : 1. fenêtre temporelle autour de la détection (preuves futures ou trop anciennes rejetées)
         2. génération d'hypothèses par LLM (si configuré, cf. llm.py) :
              PE  = rôle système + 6 règles + 1 exemple few-shot + sortie JSON imposée, température 0
              RAG = incidents similaires récupérés par S02 (ChromaDB) injectés dans le prompt
            repli sans LLM : catalogue de signatures (règles expertes)
         3. VALIDATEUR DÉTERMINISTE : toute hypothèse citant un evidence_id inexistant / hors fenêtre
            est rejetée  → anti-hallucination
         4. score de soutien = Σ poids(source) × proximité temporelle exp(-Δt/30min) + bonus diversité
         5. if/else : pas de preuve → INSUFFICIENT_EVIDENCE ; 2 hypothèses trop proches → HUMAN_REVIEW
OUTPUT : DiagnosisReport {status, hypotheses classées, evidence_ids, next_checks, rejected}

A2 PROPOSE des hypothèses « suspectées » ; il ne confirme ni ne corrige jamais (A3/A4/HITL/A5).
"""
from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import AgentMessage, banner, save  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
LOOKBACK_MIN = 60          # fenêtre de corrélation avant détection
DECAY_MIN = 30             # demi-vie approx. de la proximité temporelle
MARGIN = 0.20              # écart minimal de part de soutien entre top-1 et top-2
SOURCE_WEIGHT = {"log": 1.0, "deploy": 1.0, "config": 1.0, "data": 0.9, "ci": 0.8, "metric": 0.8, "mlflow": 0.6}
LINEAGE_SOURCES = {"mlflow"}   # métadonnées d'artefact : peuvent dater d'avant la fenêtre

# Catalogue de signatures = "connaissance experte" explicite (remplaçable par un LLM, cf. llm_hypotheses)
SIGNATURES = {
    "DEPENDENCY_CONFLICT": {
        "patterns": [r"ModuleNotFoundError", r"ImportError", r"requirements\.txt", r"Successfully installed",
                     r"ResolutionImpossible", r"InconsistentVersionWarning", r"trained with"],
        "statement": "Conflit de version entre l'environnement d'entraînement et l'image de service (suspecté)",
        "next_checks": ["comparer `pip freeze` de l'image avec les versions loggées dans MLflow",
                        "rejouer le chargement du modèle avec la version d'entraînement épinglée (hors prod)"]},
    "RESOURCE_EXHAUSTION": {
        "patterns": [r"OOMKilled", r"out of memory", r"memory usage 9\d%",
                     r"batch_size \d+ -> \d+", r"\d+(\.\d+)?GB loaded"],         # v4 : changement de config mémoire
        "statement": "Saturation mémoire du conteneur / GPU (suspectée)",
        "next_checks": ["consulter la courbe mémoire du pod sur 1 h", "comparer batch size / limites avant-après"]},
    "CODE_REGRESSION": {
        "patterns": [r"Deployment D-\d+ commit", r"TypeError", r"AttributeError"],
        "statement": "Régression de code introduite par le dernier déploiement (suspectée)",
        "next_checks": ["examiner le diff du commit", "lancer les tests de contrat sur la version précédente"]},
    "DATA_ISSUE": {
        "patterns": [r"contains NaN", r"SchemaError", r"expecting \d+ features",
                     r"schema v\d+ published", r"upstream .*export"],      # v4 : événements de données amont
        "statement": "Données d'entrée non conformes au contrat (suspecté)",
        "next_checks": ["valider le schéma du dernier lot", "comparer les distributions de features avec l'agent A6 (drift)"]},
}


def _dt(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")


def eligible_evidence(event: dict, evidence: list[dict]) -> dict[str, dict]:
    """Étape 1 : garde uniquement les preuves plausibles dans le temps (pas de preuve 'du futur')."""
    t_det, ok = _dt(event["detected_at"]), {}
    for e in evidence:
        delta = (t_det - _dt(e["ts"])).total_seconds() / 60
        if delta < 0:
            continue                               # postérieure à la détection → ne peut pas être une cause
        if delta > LOOKBACK_MIN and e["source"] not in LINEAGE_SOURCES:
            continue
        ok[e["id"]] = dict(e, delta_min=round(delta, 1))
    return ok


def rule_hypotheses(evidence: dict[str, dict]) -> list[dict]:
    """Étape 2 (défaut) : chaque signature qui matche ≥1 preuve devient une hypothèse candidate."""
    hyps = []
    for htype, sig in SIGNATURES.items():
        ids = [eid for eid, e in evidence.items() if any(re.search(p, e["text"]) for p in sig["patterns"])]
        if ids:
            hyps.append({"type": htype, "statement": sig["statement"], "evidence_ids": ids,
                         "next_checks": sig["next_checks"], "generator": "signature-catalog"})
    return hyps


# ── PE : prompt système (rôle + règles + format) ─────────────────────────────────────
SYSTEM_PROMPT = """Tu es l'agent A2 (Diagnosis & Root Cause Analysis) d'une plateforme MLOps.
Règles STRICTES :
1. Tu proposes 1 à 3 hypothèses de cause racine, jamais une certitude.
2. Chaque hypothèse cite UNIQUEMENT des identifiants présents dans la liste PREUVES (ex. "LOG-122").
   Les INCIDENTS SIMILAIRES sont du contexte : tu peux t'en inspirer, mais pas les citer comme preuve.
3. "type" ∈ DEPENDENCY_CONFLICT | RESOURCE_EXHAUSTION | CODE_REGRESSION | DATA_ISSUE | CONFIG_ERROR | OTHER
4. "next_checks" = vérifications en LECTURE SEULE, jamais une correction à appliquer.
5. Réponds uniquement en JSON : {"hypotheses":[{"type":..,"statement":..,"evidence_ids":[..],"next_checks":[..]}]}
6. "statement" en français, une phrase, terminée par "(suspecté)"."""

# ── PE : exemple few-shot (un AUTRE incident, résolu) ──────────────────────────────────
FEW_SHOT_USER = """INCIDENT: fraud-api, signal=pod_restarts, value=14
PREUVES:
- LOG-9 [log] ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- DEP-7 [deploy] Deployment D-77 commit e1: config batch_size 256 -> 1024
- MET-3 [metric] container memory usage 99% of limit
INCIDENTS SIMILAIRES:
- INC-019 [INFRA] Pods restarting with OOMKilled during batch scoring. Fix: lower batch size."""
FEW_SHOT_ASSISTANT = """{"hypotheses":[{"type":"RESOURCE_EXHAUSTION","statement":"L'augmentation du batch_size à 1024 sature la mémoire du conteneur (suspecté)","evidence_ids":["DEP-7","LOG-9","MET-3"],"next_checks":["comparer la mémoire par requête avant/après D-77"]},{"type":"CODE_REGRESSION","statement":"Le commit e1 introduit une fuite mémoire (suspecté)","evidence_ids":["DEP-7"],"next_checks":["profiler la mémoire du worker sur la version précédente"]}]}"""


def build_user_prompt(event: dict, evidence: dict[str, dict], memory: AgentMessage | None) -> str:
    """RAG : les passages récupérés par S02 (ChromaDB) sont injectés dans le prompt."""
    lines = [f"INCIDENT: {event['service_id']}, signal={event['signal']}, value={event['value']} "
             f"(baseline {event['baseline']}), détecté à {event['detected_at']}", "PREUVES:"]
    lines += [f"- {e['id']} [{e['source']}] (-{e['delta_min']} min) {e['text']}" for e in evidence.values()]
    lines.append("INCIDENTS SIMILAIRES:")
    if memory is not None and memory.status == "CONTEXT_FOUND":
        lines += [f"- {c['source_id']} [{c['category']}] {c['passage']}" for c in memory.payload["contexts"]]
    else:
        lines.append("- (aucun)")
    return "\n".join(lines)


def llm_hypotheses(event: dict, evidence: dict[str, dict], memory: AgentMessage | None, llm) -> tuple[list[dict], dict]:
    """Étape 2 (LLM) : PE (rôle + règles + few-shot + JSON) + RAG (mémoire S02 dans le prompt).
    Les hypothèses passent ensuite par le MÊME validateur que les règles."""
    user = build_user_prompt(event, evidence, memory)
    res = llm.chat_json(SYSTEM_PROMPT, user, few_shot=[(FEW_SHOT_USER, FEW_SHOT_ASSISTANT)])
    hyps = [dict(h, generator=res.model) for h in res.data.get("hypotheses", []) if isinstance(h, dict)]
    return hyps, {"llm": res.model, "latency_s": res.latency_s, "prompt_chars": len(user),
                  "rag_context_ids": memory.payload.get("source_ids", []) if memory else []}


def validate(hyps: list[dict], evidence: dict[str, dict], all_ids: set[str]) -> tuple[list, list]:
    """Étape 3 : VALIDATEUR DÉTERMINISTE. Rejette toute hypothèse sans preuve réelle et éligible."""
    valid, rejected = [], []
    for h in hyps:
        cited = set(h.get("evidence_ids", []))
        unknown = sorted(cited - all_ids)
        out_of_window = sorted((cited & all_ids) - set(evidence))
        if not cited or unknown:
            rejected.append({"type": h.get("type"), "reason": "preuve inexistante (hallucination)" if unknown
                             else "aucune preuve citée", "unknown_ids": unknown})
        elif out_of_window and not (cited & set(evidence)):
            rejected.append({"type": h["type"], "reason": "preuves hors fenêtre temporelle", "ids": out_of_window})
        else:
            valid.append(dict(h, evidence_ids=sorted(cited & set(evidence))))
    return valid, rejected


def support(h: dict, evidence: dict[str, dict]) -> float:
    """Étape 4 : soutien observable = poids de la source × proximité temporelle + diversité des sources."""
    s, sources = 0.0, set()
    for eid in h["evidence_ids"]:
        e = evidence[eid]
        prox = 1.0 if e["source"] in LINEAGE_SOURCES else math.exp(-e["delta_min"] / DECAY_MIN)
        s += SOURCE_WEIGHT.get(e["source"], 0.5) * prox
        sources.add(e["source"])
    return s + 0.5 * (len(sources) - 1)


def diagnose(case: dict, memory: AgentMessage | None = None, llm=None,
             injected_hypotheses: list[dict] | None = None) -> AgentMessage:
    """llm=None → catalogue de signatures (repli déterministe) ; llm=client → RAG + PE."""
    event, evidence_raw = case["anomaly_event"], case.get("evidence", [])
    iid = event["incident_id"]
    gen = f"LLM {llm.name} (PE few-shot + RAG mémoire S02, JSON)" if llm else "signature-catalog (repli sans LLM)"
    model = f"temporal-correlation + {gen} + deterministic evidence validator"
    llm_info: dict = {}

    def msg(status, **payload):
        return AgentMessage(source_agent="A2", idea_id="A2-S01", message_type="DiagnosisReport",
                            input_id=iid, status=status, model=model, payload=payload)

    if not evidence_raw:                                            # ── if/else n°1
        return msg("INSUFFICIENT_EVIDENCE", hypotheses=[], next_checks=[
            "collecter les logs applicatifs de la fenêtre", "récupérer l'historique de déploiement"])

    evidence = eligible_evidence(event, evidence_raw)
    if injected_hypotheses is not None:
        hyps = injected_hypotheses                                  # ex. sortie LLM simulée (démo hallucination)
    else:
        hyps = None
        if llm is not None:
            try:
                hyps, llm_info = llm_hypotheses(event, evidence, memory, llm)
            except Exception as exc:  # noqa: BLE001  (réseau, quota, JSON…)
                llm_info = {"llm_error": f"{exc.__class__.__name__}: {str(exc)[:120]}", "fallback": "signature-catalog"}
                print(f"   ⚠ appel LLM échoué ({llm_info['llm_error']}) → repli catalogue")
        if hyps is None:
            hyps = rule_hypotheses(evidence)
    valid, rejected = validate(hyps, evidence, {e["id"] for e in evidence_raw})

    if not valid:                                                   # ── if/else n°2
        return msg("HUMAN_REVIEW", hypotheses=[], rejected=rejected, generation=llm_info,
                   abstention_reason="aucune hypothèse soutenue par une preuve réelle")

    for h in valid:
        h["_score"] = support(h, evidence)
    scores = {id(h): h["_score"] for h in valid}
    total = sum(scores.values())
    ranked = sorted(valid, key=lambda h: h["_score"], reverse=True)
    out_h = []
    for rank, h in enumerate(ranked, 1):
        out_h.append({"rank": rank, "type": h.get("type", "OTHER"), "statement": h.get("statement", ""),
                      "support_share": round(h["_score"] / total, 2),
                      "evidence_ids": h["evidence_ids"],
                      "evidence_sources": sorted({evidence[e]["source"] for e in h["evidence_ids"]}),
                      "next_checks": h.get("next_checks", []), "confidence_label": "SUSPECTED"})

    mem_refs = []
    if memory is not None and memory.status == "CONTEXT_FOUND":
        mem_refs = [c["source_id"] for c in memory.payload["contexts"]]

    status, reason = "DIAGNOSIS_PROPOSED", None
    if len(out_h) > 1 and out_h[0]["support_share"] - out_h[1]["support_share"] < MARGIN:   # ── if/else n°3
        status, reason = "HUMAN_REVIEW", (f"hypothèses concurrentes trop proches "
                                          f"({out_h[0]['support_share']} vs {out_h[1]['support_share']})")
    return msg(status, hypotheses=out_h, rejected=rejected, memory_refs=mem_refs, abstention_reason=reason,
               generation=llm_info or {"generator": "signature-catalog"},
               evidence_window_min=LOOKBACK_MIN,
               note="support_share = part de soutien observable, PAS une probabilité calibrée")


def load_cases() -> dict:
    return json.loads((DATA / "incidents.json").read_text(encoding="utf-8"))


def main(memory_042: AgentMessage | None = None) -> dict:
    banner("A2-S01 · Analyse des causes racines (corrélation + hypothèses + validateur)")
    cases, out = load_cases(), {}
    if memory_042 is None:            # lancé seul : on interroge quand même la mémoire S02 (RAG)
        from a2.s02_incident_memory_rag import QUERIES, load_memory
        memory_042 = load_memory().search("INC-042", QUERIES[0][1])
    from llm import get_llm
    llm = get_llm()
    print(f"Générateur d'hypothèses : {'LLM ' + llm.name + ' (RAG + PE)' if llm else 'catalogue de signatures (repli)'}")
    for iid, label in [("INC-042", "positif : ImportError après déploiement"),
                       ("INC-087", "ambigu : OOM et conflit pandas en même temps"),
                       ("INC-085", "cas limite : aucune preuve")]:
        m = diagnose(cases[iid], memory_042 if iid == "INC-042" else None, llm=llm)
        save(m, f"A2-S01_{iid}")
        print(f"\n[{iid}] {label}\n   → statut = {m.status}")
        for h in m.payload.get("hypotheses", []):
            print(f"   #{h['rank']} {h['type']:<20} soutien={h['support_share']}  preuves={h['evidence_ids']}")
            print(f"      « {h['statement']} »")
        if m.payload.get("memory_refs"):
            print(f"   contexte mémoire (S02) : {m.payload['memory_refs']}")
        for r in m.payload.get("rejected", []):
            print(f"   ✗ rejetée par le validateur : {r['type']} — {r['reason']} {r.get('unknown_ids', '')}")
        if m.payload.get("abstention_reason"):
            print(f"   raison : {m.payload['abstention_reason']}")
        out[iid] = m

    # Démo anti-hallucination : sortie LLM SIMULÉE qui invente une preuve
    fake_llm = [
        {"type": "DEPENDENCY_CONFLICT", "statement": "conflit sklearn", "evidence_ids": ["LOG-122", "DEP-311"]},
        {"type": "NETWORK_PARTITION", "statement": "partition réseau certaine", "evidence_ids": ["LOG-999"]},
    ]
    m = diagnose(cases["INC-042"], injected_hypotheses=fake_llm)
    save(m, "A2-S01_INC-042_hallucination_test")
    print("\n[INC-042 + sortie LLM simulée contenant une preuve inventée LOG-999]")
    for r in m.payload["rejected"]:
        print(f"   ✗ rejetée : {r['type']} — {r['reason']} {r.get('unknown_ids', '')}")
    print(f"   ✓ conservée : {[h['type'] for h in m.payload['hypotheses']]}")
    out["hallucination"] = m
    return out


if __name__ == "__main__":
    main()
