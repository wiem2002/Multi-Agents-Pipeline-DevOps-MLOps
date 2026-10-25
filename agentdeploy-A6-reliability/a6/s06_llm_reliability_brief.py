"""A6 · Brief de fiabilité par LLM (PE + RAG) — couche LLM au-dessus des 5 démos A6.

INPUT  : les 5 signaux produits par A6 (DriftReport, EarlyWarning, ErrorBudgetReport,
         IncidentRecurrenceRisk, CascadeRiskReport) + une base de 8 runbooks SRE
CODE   : 1. RAG : pour chaque signal en alerte, récupération des 2 runbooks les plus proches
                  (TF-IDF cosinus ; SentenceTransformers si installé) → contexte du prompt
         2. PE  : rôle système + règles (citer signal_id et runbook_id, aucun chiffre inventé,
                  vérifications en lecture seule) + schéma JSON imposé + température 0
         3. Validateur déterministe : signal_id existant, runbook_id parmi ceux RÉCUPÉRÉS,
            chaque nombre du texte présent dans les signaux, pas de mot « certain / garanti »
         if/else : pas de LLM → brief gabarit ; aucune alerte → ALL_CLEAR ; risque invalide → rejeté
OUTPUT : ReliabilityBrief {headline, risques priorisés avec source + runbook + vérification, rejets}

Le LLM ne calcule rien : les chiffres viennent des modèles A6. Il priorise et rédige pour l'humain.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import OUT, AgentMessage, banner, save  # noqa: E402

RUNBOOKS = [
    ("RB-DRIFT-01", "Data drift sur features d'entrée : vérifier la source d'acquisition, comparer les cohortes, "
                    "évaluer la performance sur labels récents avant tout réentraînement."),
    ("RB-DRIFT-02", "Changement de corrélation entre variables : contrôler les jointures et le pipeline de features, "
                    "valider le schéma, impliquer l'équipe data."),
    ("RB-SLO-01", "Latence p95 en hausse continue : suspecter une fuite mémoire, consulter la mémoire des pods, "
                  "comparer la version déployée, préparer un plan de redémarrage contrôlé via A4."),
    ("RB-SLO-02", "Pic de latence ponctuel lié au trafic : vérifier le volume de requêtes et l'autoscaling (A7)."),
    ("RB-BUDGET-01", "Burn rate élevé du budget d'erreur : geler les déploiements non urgents, identifier les "
                     "endpoints en erreur 5xx, ouvrir un incident SEV2 si fenêtre courte et longue au-dessus du seuil."),
    ("RB-REC-01", "Incidents récurrents du même type : organiser une revue de stabilité, rechercher la cause commune "
                  "dans la mémoire d'incidents A2, prioriser une correction durable."),
    ("RB-CASC-01", "Panne d'un service partagé (feature-store, base) : protéger les services critiques en aval, "
                   "vérifier les timeouts et circuit breakers, informer les équipes dépendantes."),
    ("RB-GEN-01", "Procédure générale d'astreinte : confirmer le signal, collecter les preuves, escalader."),
]
ALERT_STATUSES = {"DRIFT_SUSPECTED", "SLO_RISK", "SLO_BREACH_LIKELY", "AT_RISK", "PAGE",
                  "HIGH_RECURRENCE_RISK", "CASCADE_SUSPECTED"}
FORBIDDEN = re.compile(r"\b(certain|certaine|garanti|garantie|confirmé|confirmée)\b", re.I)
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")

SYSTEM_PROMPT = """Tu es l'agent A6 (Reliability & Drift) d'une plateforme MLOps. Tu rédiges le brief de fiabilité
pour l'ingénieur SRE d'astreinte, à partir des SIGNAUX calculés par les modèles A6.
Règles STRICTES :
1. Tu ne calcules rien : tu reprends uniquement les chiffres présents dans les SIGNAUX.
2. Chaque risque cite "signal_id" (ex. "A6-S03") et UN "runbook_id" choisi dans RUNBOOKS RÉCUPÉRÉS de ce signal.
3. "recommended_check" = vérification en lecture seule ; tu n'exécutes ni ne décides aucune action.
4. Classe les risques par priorité (1 = le plus urgent) selon l'impact sur les utilisateurs.
5. Vocabulaire prudent : « risque », « suspecté », « à vérifier » ; jamais « certain » ni « garanti ».
6. Français, phrases courtes. JSON uniquement :
{"headline": "...", "risks": [{"priority": 1, "signal_id": "...", "summary": "...", "runbook_id": "...", "recommended_check": "..."}]}"""


def compact_signal(m: dict) -> dict:
    """Résumé d'un signal A6 (on ne donne au LLM que les champs utiles)."""
    p = m["payload"]
    keep = {k: p[k] for k in ("forecast_p95_ms", "forecast_upper95_ms", "current_p95_ms", "slo_p95_ms",
                               "forecast_dl_ms", "forecast_ols_ms", "forecast_ols_upper95_ms", "decision_model",
                               "horizon_min", "drifted_features", "burn_rate_1h", "burn_rate_5m",
                               "budget_remaining_pct", "hours_to_exhaustion_if_constant", "risk_7d",
                               "similar_last_30d") if k in p}
    if "features" in p:
        keep["features"] = [{k: f[k] for k in ("feature", "psi", "status") if k in f} for f in p["features"]]
    if "at_risk_services" in p:
        keep["at_risk_services"] = [{k: d[k] for k in ("service", "risk", "criticality")}
                                    for d in p["at_risk_services"][:4]]
    return {"signal_id": m["idea_id"], "type": m["message_type"], "input": m["input_id"],
            "status": m["status"], **keep}


class RunbookRetriever:
    """RAG : récupération des runbooks par similarité (TF-IDF ; mêmes appels qu'un index vectoriel)."""

    def __init__(self) -> None:
        from sklearn.feature_extraction.text import TfidfVectorizer
        self.vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
        self.M = self.vec.fit_transform([t for _, t in RUNBOOKS])

    def top(self, query: str, k: int = 2) -> list[dict]:
        sims = (self.M @ self.vec.transform([query]).T).toarray().ravel()
        order = np.argsort(sims)[::-1][:k]
        return [{"runbook_id": RUNBOOKS[i][0], "text": RUNBOOKS[i][1], "score": round(float(sims[i]), 3)}
                for i in order]


QUERY_HINTS = {"DriftReport": "data drift features distribution corrélation", "EarlyWarning": "latence p95 hausse fuite mémoire",
               "ErrorBudgetReport": "burn rate budget d'erreur 5xx", "IncidentRecurrenceRisk": "incidents récurrents revue de stabilité",
               "CascadeRiskReport": "panne service partagé aval feature-store"}


def validate_brief(data: dict, signals: list[dict], retrieved: dict[str, list[str]]) -> tuple[list[dict], list[dict]]:
    src_nums = {float(n.replace(",", ".")) for n in NUM_RE.findall(json.dumps(signals))}
    src_nums |= {round(n * 100, 4) for n in src_nums}
    ok, rejected = [], []
    for r in data.get("risks", []):
        sid, rb = r.get("signal_id"), r.get("runbook_id")
        text = f"{r.get('summary', '')} {r.get('recommended_check', '')}"
        nums = [n for n in NUM_RE.findall(re.sub(r"\b[A-Z0-9]+-[A-Z0-9-]+\b", "", text))
                if round(float(n.replace(",", ".")), 4) not in src_nums]
        if sid not in retrieved:
            rejected.append({"risk": r, "reason": f"signal_id inconnu ou non en alerte : {sid}"})
        elif rb not in retrieved[sid]:
            rejected.append({"risk": r, "reason": f"runbook {rb} non récupéré pour {sid} (hallucination)"})
        elif nums:
            rejected.append({"risk": r, "reason": f"chiffres non sourcés : {nums}"})
        elif FORBIDDEN.search(text):
            rejected.append({"risk": r, "reason": "vocabulaire de certitude interdit"})
        else:
            ok.append(r)
    ok.sort(key=lambda r: r.get("priority", 99))
    for i, r in enumerate(ok, 1):
        r["priority"] = i
    return ok, rejected


def template_brief(signals: list[dict], retrieved: dict[str, list[str]]) -> dict:
    order = {"PAGE": 0, "SLO_BREACH_LIKELY": 1, "CASCADE_SUSPECTED": 2, "AT_RISK": 3, "SLO_RISK": 3,
             "DRIFT_SUSPECTED": 4, "HIGH_RECURRENCE_RISK": 5}
    alerts = sorted([s for s in signals if s["status"] in ALERT_STATUSES], key=lambda s: order.get(s["status"], 9))
    return {"headline": f"{len(alerts)} signaux de fiabilité en alerte",
            "risks": [{"priority": i, "signal_id": s["signal_id"], "summary": f"{s['type']} : {s['status']}",
                       "runbook_id": retrieved[s["signal_id"]][0], "recommended_check": "voir runbook"}
                      for i, s in enumerate(alerts, 1)]}


def brief(signal_msgs: list[dict], llm=None, injected: dict | None = None) -> AgentMessage:
    signals = [compact_signal(m) for m in signal_msgs]
    alerts = [s for s in signals if s["status"] in ALERT_STATUSES]
    gen = f"LLM {llm.name} (PE + RAG runbooks)" if llm else "gabarit déterministe (LLM non configuré)"
    model = f"{gen} + validateur d'ancrage (signal_id, runbook_id, chiffres)"
    if not alerts:
        return AgentMessage(source_agent="A6", idea_id="A6-BRIEF", message_type="ReliabilityBrief",
                            input_id="A6-signals", status="ALL_CLEAR", model=model,
                            payload={"headline": "Aucun signal de fiabilité en alerte", "risks": []})
    rr = RunbookRetriever()
    retrieved = {s["signal_id"]: [d["runbook_id"] for d in rr.top(QUERY_HINTS.get(s["type"], "") + " " + s["status"])]
                 for s in alerts}
    user = "SIGNAUX:\n" + json.dumps(alerts, ensure_ascii=False, indent=1) + "\n\nRUNBOOKS RÉCUPÉRÉS (par signal):\n" + \
        "\n".join(f"- {sid}: " + " | ".join(f"{rb}: {dict(RUNBOOKS)[rb]}" for rb in rbs) for sid, rbs in retrieved.items())
    info: dict = {"retrieved_runbooks": retrieved, "prompt_chars": len(user)}
    if injected is not None:
        data, info["generator"] = injected, "sortie LLM simulée (test)"
    elif llm is not None:
        try:
            res = llm.chat_json(SYSTEM_PROMPT, user)
            data, info["generator"], info["latency_s"] = res.data, res.model, res.latency_s
        except Exception as exc:  # noqa: BLE001
            info["llm_error"] = f"{exc.__class__.__name__}: {str(exc)[:120]}"
            data, info["generator"] = template_brief(alerts, retrieved), "gabarit (repli après erreur LLM)"
    else:
        data, info["generator"] = template_brief(alerts, retrieved), "gabarit"
    risks, rejected = validate_brief(data, alerts, retrieved)
    status = "BRIEF_READY" if risks else "HUMAN_REVIEW"
    return AgentMessage(source_agent="A6", idea_id="A6-BRIEF", message_type="ReliabilityBrief",
                        input_id="A6-signals", status=status, model=model,
                        payload={"headline": data.get("headline", ""), "risks": risks, "rejected": rejected,
                                 "generation": info, "n_signals": len(signals), "n_alerts": len(alerts)})


def collect_signals() -> list[dict]:
    names = ["A6-S02_new_channel", "A6-S01-DL_prediction-api", "A6-S03_dossier_example",
             "A6-S04_prediction-api_DEPENDENCY", "A6-S05_feature-store"]
    out = []
    for n in names:
        f = OUT / f"{n}.json"
        if f.exists():
            out.append(json.loads(f.read_text(encoding="utf-8")))
    return out


def main() -> dict:
    banner("A6 · Brief de fiabilité par LLM (PE + RAG + validateur)")
    from llm import get_llm
    signals = collect_signals()
    if len(signals) < 5:
        print("   (signaux manquants : lancer d'abord les démos A6 → python run_all.py a6)")
    llm = get_llm()
    m = brief(signals, llm)
    save(m, "A6-BRIEF")
    p = m.payload
    print(f"Générateur : {p['generation'].get('generator')} · {p['n_alerts']} signaux en alerte sur {p['n_signals']}")
    print(f"RAG — runbooks récupérés : {p['generation']['retrieved_runbooks']}")
    print(f"\n« {p['headline']} »  → {m.status}")
    for r in p["risks"]:
        print(f"   P{r['priority']} [{r['signal_id']}] {r['summary'][:95]}\n        ↳ {r['runbook_id']} · {r['recommended_check'][:80]}")
    for r in p["rejected"]:
        print(f"   ✗ rejeté : {r['reason']}")

    # sortie LLM SIMULÉE avec 2 hallucinations → le validateur doit les rejeter
    fake = {"headline": "test", "risks": [
        {"priority": 1, "signal_id": "A6-S03", "summary": "Budget épuisé de façon certaine dans 2 h",
         "runbook_id": "RB-BUDGET-01", "recommended_check": "vérifier les 5xx"},
        {"priority": 2, "signal_id": "A6-S05", "summary": "Cascade suspectée vers web-checkout",
         "runbook_id": "RB-NET-99", "recommended_check": "vérifier les timeouts"}]}
    mf = brief(signals, injected=fake)
    print("\n[sortie LLM simulée avec 2 erreurs]")
    for r in mf.payload["rejected"]:
        print(f"   ✗ {r['reason']}")
    return {"brief": m, "fake": mf}


if __name__ == "__main__":
    main()
