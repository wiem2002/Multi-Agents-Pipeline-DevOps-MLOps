"""Cerveau EXPERT de A2 : la procédure d'enquête v3, réécrite comme une politique d'agent.

Elle ne « pense » pas : elle applique une procédure fixe et le catalogue de signatures v3 (4 familles).
Rôles : (1) repli sans LLM, (2) PROFESSEUR qui génère les trajectoires du fine-tuning,
(3) référence du benchmark. Elle est sans état (elle relit la conversation) : elle peut donc
reprendre un épisode commencé par le LLM si celui-ci tombe en panne.
v5 : la procédure mobilise aussi les idées S03 (dossier d'incident), B03 (famille hors catalogue),
B02 (preuve suivante quand deux causes sont proches) et B01 (graphe causal candidat).
Limite assumée : pas de compréhension libre de la demande ; une famille absente du catalogue n'est
proposée que si l'outil B03 en trouve des indices concordants (message + runbook + changement apparié).
"""
from __future__ import annotations

import re

from a2 import s01_root_cause_analysis as s01
from agentkit.brains import ConversationView, make_call

PLAIN = {"DEPENDENCY_CONFLICT": "une incompatibilité de version de librairie introduite par le dernier déploiement",
         "RESOURCE_EXHAUSTION": "une saturation de la mémoire du service",
         "CODE_REGRESSION": "une régression dans le code déployé récemment",
         "DATA_ISSUE": "des données d'entrée qui ne respectent plus le format attendu par le modèle",
         "CONFIG_ERROR": "un changement de configuration (variable, chemin ou secret) fait au dernier déploiement",
         "INFRA_OUTAGE": "une dépendance d'infrastructure devenue injoignable",
         "OTHER": "une cause que le catalogue de règles ne reconnaît pas"}
EXTRA_CHECKS = {"CONFIG_ERROR": ["comparer les valeurs Helm / ConfigMap / Secret avant et après le changement de configuration",
                                 "lire les variables d'environnement attendues par le code de démarrage"],
                "INFRA_OUTAGE": ["lire l'état de la dépendance injoignable et ses événements récents"]}


CATEGORY = {"DEPENDENCY_CONFLICT": "DEPENDENCY", "RESOURCE_EXHAUSTION": "INFRA", "CODE_REGRESSION": "CODE",
            "DATA_ISSUE": "DATA", "CONFIG_ERROR": "CONFIG", "INFRA_OUTAGE": "INFRA"}


def detect_audience(task: str) -> str:
    t = task.lower()
    if re.search(r"\b(pm|product|produit|manager|métier|direction|non technique)\b", t):
        return "product"
    if re.search(r"\b(ml engineer|data scientist|ml_engineer|ingénieur ml)\b", t):
        return "ml_engineer"
    return "sre"


def _say(thought: str, *calls: tuple[str, dict]) -> dict:
    return {"role": "assistant", "content": thought, "tool_calls": [make_call(n, a) for n, a in calls]}


def _main_error(events: list[dict], suspects: list[dict]) -> str | None:
    for s in suspects:
        if "ERROR" in s["raw"] and "status=503" not in s["raw"]:
            return s["raw"]
    for e in events:
        if e["source"] == "log" and "ERROR" in e["text"] and "status=503" not in e["text"]:
            return e["text"]
    for e in events:
        if e["source"] == "log":
            return e["text"]
    return None


def policy(messages: list[dict]) -> dict:
    v = ConversationView(messages)
    m = re.search(r"INC-\d+", v.task)
    iid = m.group(0) if m else "INC-000"
    audience = detect_audience(v.task)

    inc = v.last("get_incident")
    if inc is None and v.attempted("get_incident"):
        return {"role": "assistant", "content": f"L'incident {iid} est inconnu du magasin d'incidents : je ne peux "
                                                "pas enquêter sans alerte A1. Revue humaine nécessaire.",
                "tool_calls": []}
    if inc is None:
        return _say("Je lis d'abord l'alerte A1 : service touché, signal, sévérité et sources de preuves disponibles.",
                    ("get_incident", {"incident_id": iid}))
    ev = inc.get("incident", {})
    svc = ev.get("service_id", "?")

    if not v.attempted("get_timeline"):
        calls = [("get_timeline", {"incident_id": iid})]
        if inc.get("log_window_lines", 0) > 0:
            calls.append(("scan_logs", {"incident_id": iid, "method": "both"}))
            t = (f"{svc} est en anomalie ({ev.get('signal')}). Je récupère en parallèle la chronologie des changements "
                 f"et je réduis le bruit des {inc['log_window_lines']} lignes de logs (Drain3 + LSTM).")
        else:
            t = f"Pas de fenêtre de logs pour {iid} : je récupère la chronologie des preuves horodatées."
        return _say(t, *calls)

    tl = v.last("get_timeline") or {}
    events = [e for e in tl.get("events", []) if isinstance(e, dict)]          # (ignore la mention « … omis »)
    scan = v.last("scan_logs") or {}
    suspects = [x for x in scan.get("rare_templates", {}).get("suspect_lines", []) if isinstance(x, dict)]

    # ── aucune preuve : on s'abstient proprement ──────────────────────────────────────────
    if not events and not suspects:
        if not v.attempted("build_incident_context"):
            return _say("Aucune preuve dans la fenêtre : je monte quand même le dossier d'enquête pour lister "
                        "précisément ce qui manque.", ("build_incident_context", {"incident_id": iid}))
        if not v.attempted("search_knowledge"):
            return _say("Aucune preuve dans la fenêtre : je consulte la procédure générale pour savoir quoi collecter.",
                        ("search_knowledge", {"query": "procédure générale d'astreinte collecter les preuves",
                                              "k": 2, "doc_type": "runbook"}))
        rbs = [r["doc_id"] for r in v.last("search_knowledge").get("results", [])][:1]
        n_miss = len((v.last("build_incident_context") or {}).get("missing_data", []))
        summary = (f"{svc} : {ev.get('signal')} à {ev.get('value')} (normal {ev.get('baseline')}), mais aucune preuve "
                   f"horodatée ni aucun log n'est disponible dans la fenêtre"
                   + (f" ({n_miss} donnée(s) manquante(s) listée(s) dans le dossier d'enquête)" if n_miss else "")
                   + ". Impossible de proposer une cause : collecter les logs applicatifs et l'historique de "
                     "déploiement, puis relancer le diagnostic.")
        return _say("Je conclus en INSUFFICIENT_EVIDENCE plutôt que d'inventer une cause.",
                    ("submit_diagnosis", {"incident_id": iid, "status": "INSUFFICIENT_EVIDENCE", "summary": summary,
                                          "hypotheses": [], "runbooks": rbs, "audience": audience}))

    # ── S03 : dossier d'enquête avant tout verdict ─────────────────────────────────────────
    if not v.attempted("build_incident_context"):
        return _say("Avant de chercher une cause, j'assemble le dossier d'enquête : faits classés, données "
                    "manquantes et contradictions.", ("build_incident_context", {"incident_id": iid}))

    err = _main_error(events, suspects)
    if err and not v.attempted("classify_error"):
        return _say("Je qualifie la famille de l'erreur la plus suspecte avec le classifieur ML.",
                    ("classify_error", {"text": err}))
    label = (v.last("classify_error") or {}).get("label") or "UNKNOWN"

    evidence = {e["id"]: {"text": e["text"]} for e in events}
    for s_ in suspects:
        evidence.setdefault(s_["evidence_id"], {"text": s_["raw"]})
    catalog = [{"type": h["type"], "statement": h["statement"], "evidence_ids": h["evidence_ids"][:6]}
               for h in s01.rule_hypotheses(evidence)][:3]

    # ── B03 : erreur hors catalogue → éclaireur ─────────────────────────────────────────────
    if err and (not catalog or label == "UNKNOWN") and not v.attempted("scout_unknown_cause"):
        return _say("Le catalogue de signatures ne reconnaît pas cette erreur : je lance l'éclaireur des causes "
                    "inconnues (message + chronologie + runbooks).",
                    ("scout_unknown_cause", {"incident_id": iid, "error_text": err}))
    scout = v.last("scout_unknown_cause") or {}

    if not v.attempted("search_incident_memory"):
        q = f"{svc} {err or ''} {label if label != 'UNKNOWN' else ''}".strip()
        return _say(f"Erreur classée {label}. Je cherche des incidents similaires déjà résolus et les procédures associées.",
                    ("search_incident_memory", {"query": q, "k": 3}),
                    ("search_knowledge", {"query": q, "k": 3}))

    if label == "DATA" and not v.attempted("ask_reliability_agent"):
        return _say("Famille DATA : je demande à A6 si les données d'entrée du modèle ont dérivé.",
                    ("ask_reliability_agent", {"service": svc, "check": "drift"}))

    if not v.attempted("rank_hypotheses"):
        hyps = list(catalog)
        if scout.get("status") == "NOVEL_FAMILY_CANDIDATE" and scout.get("proposed_hypothesis"):
            hyps = [scout["proposed_hypothesis"]] + hyps
            t = (f"L'éclaireur propose une famille hors catalogue ({scout['candidate_family']}) : je la soumets au "
                 f"moteur de score" + (" avec les hypothèses du catalogue." if catalog else "."))
        elif not hyps and err:
            eid = next((s_["evidence_id"] for s_ in suspects if s_["raw"] == err),
                       next((e["id"] for e in events if e["text"] == err), None))
            hyps = [{"type": "OTHER", "statement": "Cause non reconnue par le catalogue de règles (suspecté)",
                     "evidence_ids": [eid]}] if eid else []
            t = "Aucune signature du catalogue ne correspond : je soumets une hypothèse OTHER pour la faire scorer."
        else:
            t = (f"Le catalogue de signatures propose {len(hyps)} hypothèse(s) : "
                 + ", ".join(h["type"] for h in hyps) + ". Je les fais valider et scorer.")
        if hyps:
            return _say(t, ("rank_hypotheses", {"incident_id": iid, "hypotheses": hyps[:4]}))

    # ── B02 : deux causes proches → chercher LA preuve qui départage ───────────────────────
    rank0 = v.last("rank_hypotheses") or {}
    if rank0.get("verdict") == "TOO_CLOSE" and not v.attempted("recommend_next_evidence"):
        return _say("Les deux meilleures hypothèses sont trop proches : je demande quelle preuve, en lecture seule, "
                    "les départagerait.", ("recommend_next_evidence", {"incident_id": iid}))
    rec = v.last("recommend_next_evidence") or {}
    todo = [c for c in rec.get("next", []) if not any(a.get("check") == c for a, _ in v.ok_results("collect_evidence"))]
    if todo and not v.attempted("collect_evidence"):
        return _say("Je collecte les preuves les plus discriminantes : " + ", ".join(todo) + ".",
                    *[("collect_evidence", {"incident_id": iid, "check": c}) for c in todo[:3]])
    order = [n for n, _, _ in v.results]
    last_collect = max([i for i, n in enumerate(order) if n == "collect_evidence"], default=-1)
    last_rank = max([i for i, n in enumerate(order) if n == "rank_hypotheses"], default=-1)
    if last_collect > last_rank:
        prev = v.ok_results("rank_hypotheses")[-1][0]["hypotheses"]
        hyps = [dict(h, counter_evidence_ids=list(h.get("counter_evidence_ids", []))) for h in prev]
        notes = []
        for _, res in v.ok_results("collect_evidence"):
            for x in res.get("new_evidence", []):
                for h in hyps:
                    if h["type"] in x["bearing"]["supports"] and x["id"] not in h["evidence_ids"]:
                        h["evidence_ids"].append(x["id"])
                        notes.append(f"{x['id']} soutient {h['type']}")
                    if h["type"] in x["bearing"]["weakens"] and x["id"] not in h["counter_evidence_ids"]:
                        h["counter_evidence_ids"].append(x["id"])
                        notes.append(f"{x['id']} affaiblit {h['type']}")
        return _say("J'intègre les nouvelles preuves (" + ("; ".join(notes) or "aucune portée nette")
                    + ") et je fais rescorer les hypothèses.", ("rank_hypotheses", {"incident_id": iid, "hypotheses": hyps}))

    # ── B01 : graphe causal candidat (avant de conclure) ───────────────────────────────────
    if (v.last("rank_hypotheses") or {}).get("ranked") and not v.attempted("build_causal_graph"):
        return _say("Je construis le graphe causal candidat pour expliciter les chaînes changement → cause → "
                    "symptôme et comparer les branches.", ("build_causal_graph", {"incident_id": iid}))

    rank = v.last("rank_hypotheses") or {"verdict": "NO_VALID_HYPOTHESIS", "ranked": []}
    ranked = [h for h in rank.get("ranked", []) if isinstance(h, dict)]
    lead_cat = CATEGORY.get(ranked[0]["type"]) if ranked and rank["verdict"] == "CLEAR_LEADER" else None
    kb_all = [r for _, res in v.ok_results("search_knowledge") for r in res.get("results", []) if r["type"] == "runbook"]
    if lead_cat and not any(lead_cat in r.get("categories", []) for r in kb_all) \
            and len(v.ok_results("search_knowledge")) < 2:
        return _say(f"La cause la mieux soutenue ({ranked[0]['type']}) n'est pas celle de ma première recherche : "
                    f"je récupère les runbooks adaptés.",
                    ("search_knowledge", {"query": f"{svc} {ranked[0]['statement']}", "k": 3, "doc_type": "runbook"}))
    mem = v.last("search_incident_memory") or {}
    incs = mem.get("incidents", [])
    similar = ([i["incident_id"] for i in incs if i.get("category") == lead_cat] if lead_cat else
               [i["incident_id"] for i in incs])[:2]
    kb = ([r["doc_id"] for r in kb_all if lead_cat in r.get("categories", [])] if lead_cat else []) or \
         [r["doc_id"] for r in kb_all]
    kb = list(dict.fromkeys(kb))[:2]

    def checks(t):
        return s01.SIGNATURES.get(t, {}).get("next_checks") or EXTRA_CHECKS.get(
            t, ["comparer les changements récents avant/après la détection"])

    hyps_out = [{"type": h["type"], "statement": h["statement"], "evidence_ids": h["evidence_ids"][:6],
                 "next_checks": checks(h["type"])} for h in ranked[:3]]
    weakened = [(h["type"], h["counter_evidence_ids"]) for h in ranked if h.get("counter_evidence_ids")]
    leader = ranked[0] if ranked else None
    if rank["verdict"] == "CLEAR_LEADER" and leader and leader["type"] != "OTHER":
        status = "DIAGNOSIS_PROPOSED"
        ids = ", ".join(leader["evidence_ids"][:4])
        if audience == "product":
            summary = (f"Le service {svc} renvoie des erreurs. Cause probable, encore à vérifier : "
                       f"{PLAIN[leader['type']]}. L'équipe technique doit maintenant {checks(leader['type'])[0]} ; "
                       f"aucune action automatique n'a été lancée.")
        else:
            summary = (f"{svc} : {ev.get('signal')} à {ev.get('value')} (normal {ev.get('baseline')}). "
                       f"Hypothèse principale, à confirmer : {leader['statement']} ({ids}). "
                       + (f"Incident similaire : {similar[0]}. " if similar else "")
                       + "".join(f"{t} affaibli par {', '.join(ids)}. " for t, ids in weakened)
                       + f"Prochaine vérification : {checks(leader['type'])[0]}.")
        thought = f"Verdict CLEAR_LEADER ({leader['type']} {leader['support_share']}) : je propose ce diagnostic, sans le présenter comme confirmé."
    else:
        status = "HUMAN_REVIEW"
        if len(ranked) > 1:
            a, b = ranked[0], ranked[1]
            summary = (f"{svc} : {ev.get('signal')} à {ev.get('value')}. Deux causes plausibles au soutien proche "
                       f"({a['type']} {a['support_share']} contre {b['type']} {b['support_share']}) : revue humaine "
                       f"nécessaire. Pour départager : {checks(a['type'])[0]} ; {checks(b['type'])[0]}.")
        else:
            summary = (f"{svc} : {ev.get('signal')} à {ev.get('value')}. L'erreur observée ne correspond à aucune "
                       f"famille du catalogue de règles : revue humaine nécessaire, en s'appuyant sur les procédures "
                       f"récupérées et les changements récents de la chronologie.")
        thought = (f"Verdict {rank['verdict']} : je ne tranche pas et je demande une revue humaine."
                   if not (leader and leader["type"] == "OTHER") else
                   "Seule une hypothèse hors catalogue (OTHER) est possible : je ne l'affirme pas et je demande une revue humaine.")
    args = {"incident_id": iid, "status": status, "root_cause_type": leader["type"] if status == "DIAGNOSIS_PROPOSED" else None,
            "summary": summary, "hypotheses": hyps_out, "similar_incidents": similar, "runbooks": kb, "audience": audience}
    return _say(thought, ("submit_diagnosis", args))
