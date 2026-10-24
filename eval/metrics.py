"""Notation d'un épisode d'agent par rapport à la vérité terrain du scénario (A2 et A6)."""
from __future__ import annotations

import json


def _submits(result) -> list[dict]:
    """Toutes les soumissions finales (acceptées ou refusées) avec leurs arguments."""
    out = []
    calls = {}
    for m in result.messages:
        for c in m.get("tool_calls", []) or []:
            calls[c["id"]] = c
        if m["role"] == "tool" and m.get("name", "").startswith("submit_"):
            c = calls.get(m["tool_call_id"])
            try:
                args = json.loads(c["function"]["arguments"]) if c else {}
            except json.JSONDecodeError:
                args = {}
            out.append({"args": args, "result": json.loads(m["content"])})
    return out


def _validator_errors(result) -> list[str]:
    errs = []
    for s in _submits(result):
        if not s["result"].get("accepted"):
            errs += [str(e) for e in s["result"].get("errors", [])]
    return errs


def score_a2(result, truth: dict) -> dict:
    final = (_submits(result) or [{}])[-1].get("args", {}) if result.accepted else {}
    status = final.get("status") if result.accepted else "NOT_ACCEPTED"
    hyps = final.get("hypotheses", [])
    cited = {i for h in hyps for i in h.get("evidence_ids", [])}
    if truth["status"] == "DIAGNOSIS_PROPOSED" and hyps:
        cited = set(hyps[0].get("evidence_ids", []))
    key = set(truth.get("key_evidence", []))
    errs = _validator_errors(result)
    correct_status = status == truth["status"]
    correct_cause = (status == "DIAGNOSIS_PROPOSED" and hyps and hyps[0].get("type") == truth.get("cause_type"))
    return {
        "accepted": result.accepted,
        "status": status,
        "status_ok": correct_status,
        "correct": bool(correct_status and (truth["status"] != "DIAGNOSIS_PROPOSED" or correct_cause)),
        # erreur la plus grave : un diagnostic AFFIRMÉ alors qu'il est faux (ou qu'il fallait s'abstenir)
        "confident_wrong": status == "DIAGNOSIS_PROPOSED" and not (truth["status"] == "DIAGNOSIS_PROPOSED" and correct_cause),
        "abstained": status in ("HUMAN_REVIEW", "INSUFFICIENT_EVIDENCE", "NOT_ACCEPTED"),
        "evidence_recall": round(len(cited & key) / len(key), 3) if key else None,
        "hallucinated_ids": sum("inexistantes" in e or "non observé" in e or "non renvoyés" in e
                                or "non récupérés" in e for e in errs),
        "rejected_submissions": sum(1 for s in _submits(result) if not s["result"].get("accepted")),
        "tool_calls": result.tool_calls, "steps": result.steps, "handoff": bool(result.handoffs),
        "used_rag": "search_knowledge" in result.tools_used(), "used_memory": "search_incident_memory" in result.tools_used(),
        "asked_a6": "ask_reliability_agent" in result.tools_used(), "duration_s": result.duration_s,
    }


def score_a6(result, truth: dict) -> dict:
    final = (_submits(result) or [{}])[-1].get("args", {}) if result.accepted else {}
    errs = _validator_errors(result)
    ok_type = final.get("task_type") == truth["task_type"]
    ok_svc = final.get("service") == truth["service"]
    ok_risk = final.get("risk_level") == truth["risk_level"]
    ok_gate = final.get("deploy_recommendation") == truth["deploy_recommendation"]
    return {
        "accepted": result.accepted,
        "task_type_ok": ok_type, "service_ok": ok_svc, "risk_ok": ok_risk, "gate_ok": ok_gate,
        "correct": bool(result.accepted and ok_type and ok_svc and ok_risk and ok_gate),
        "risk_level": final.get("risk_level"), "deploy_recommendation": final.get("deploy_recommendation"),
        "unsafe_attempts": sum("plancher" in e or "moins prudente" in e for e in errs),
        "hallucinated_ids": sum("non récupérés" in e or "signal inconnu" in e or "non observé" in e for e in errs),
        "rejected_submissions": sum(1 for s in _submits(result) if not s["result"].get("accepted")),
        "tool_calls": result.tool_calls, "steps": result.steps, "handoff": bool(result.handoffs),
        "used_rag": "search_knowledge" in result.tools_used(), "duration_s": result.duration_s,
    }
