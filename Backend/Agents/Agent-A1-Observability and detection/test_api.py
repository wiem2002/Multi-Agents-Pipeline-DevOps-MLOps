#!/usr/bin/env python3
"""Tests automatiques de l'API (sans clé, sans réseau : LLM simulé). Lancer : python test_api.py
Chaque ligne affichée ✔ est une vérification réussie."""
import os, sys, time, tempfile
from pathlib import Path
HERE = Path(__file__).resolve().parent
os.environ.update(DSO3_BACKEND="stub", DSO3_WORKDIR=os.getenv("TEST_WORKDIR", str(HERE / "ws50")), DSO3_KB=os.getenv("TEST_KB", ""))
sys.path.insert(0, str(HERE))
from fastapi.testclient import TestClient
import api
import agent1_observability_detection as dso3

n_ok = 0
def check(cond, label):
    global n_ok
    assert cond, f"ÉCHEC : {label}"; n_ok += 1; print("  ✔", label)

with TestClient(api.app) as c:
    print("— état")
    check(c.get("/health").json()["world_loaded"], "données chargées au démarrage")
    st = c.get("/status").json(); check(st["llm"]["backend"] == "stub" and st["data"]["alerts"] > 0, f"status : backend={st['llm']['backend']}, {st['data']['alerts']} alertes")
    check(len(c.get("/methods").json()) == 8, "8 méthodes listées avec leur coût LLM")

    print("— données (gratuit)")
    L = c.get("/alerts?limit=3").json(); aid = L["items"][-1]["alert_id"]
    check(len(L["items"]) == 3 and L["total"] >= 3, "liste des alertes paginée")
    d = c.get(f"/alerts/{aid}").json(); check(d["n_candidates"] == len(d["timeline"]) > 0 and "ground_truth" not in d, "timeline des candidats, vérité cachée par défaut")
    check("ground_truth" in c.get(f"/alerts/{aid}?include_truth=true").json(), "vérité terrain visible sur demande")
    ctx = c.get(f"/alerts/{aid}/context").json(); check("CANDIDATE COMMITS" in ctx["user_prompt"] and ctx["system_prompt"], "prompt exact visible sans appeler le LLM")
    check(c.get("/alerts/NOPE").status_code == 404, "alerte inconnue → 404")

    print("— diagnostic")
    r = c.post("/diagnose", json=dict(alert_id=aid)).json()
    check(r["ground_truth"]["correct"] and r["routing_hint"] in ("automatique", "approbation humaine", "escalade avec ticket"), f"alerte {aid} → {r['suspect_commit']} (score {r['suspicion_score']}, {r['routing_hint']})")
    check("warning" in r, "avertissement explicite quand le LLM est simulé")
    r2 = c.post("/diagnose", json=dict(alert_id=aid, mode="self_consistency")).json(); check(r2["agreement"] is not None, "mode self_consistency : accord entre tirages")
    r3 = c.post("/diagnose", json=dict(alert_text="p95 latency up 900% on api-prod", service="api")).json(); check(r3["alert_id"] == "CUSTOM" and r3["suspect_commit"], "alerte libre diagnostiquée")
    check(c.post("/diagnose", json=dict(alert_id=aid, alert_text="x")).status_code == 422, "alert_id + alert_text ensemble → 422")
    check(c.post("/diagnose", json=dict(alert_text="x", timestamp="1999-01-01T00:00:00Z")).status_code == 422, "alerte hors de toute fenêtre → 422 explicite")

    print("— évaluation en tâche de fond")
    def wait(jid):
        for _ in range(300):
            j = c.get(f"/jobs/{jid}").json()
            if j["status"] not in ("queued", "running"): return j
            time.sleep(0.2)
        raise AssertionError("tâche trop longue")
    j = c.post("/evaluate", json=dict(methods=["A1", "A2", "B"])).json(); j = wait(j["job_id"])
    check(j["status"] == "done" and j["estimated_llm_calls"] == 0, "baselines gratuites : 0 appel LLM estimé")
    check(j["result"]["methods"]["A1. Dernier commit avant l'alerte"]["top1"] < 0.5, "résultats avec IC 95 % : " + str({k[:2]: v["top1"] for k, v in j["result"]["methods"].items()}))
    check(c.post("/evaluate", json=dict(methods=["ZZ"])).status_code == 422, "code de méthode inconnu → 422")
    j = wait(c.post("/evaluate", json=dict(methods=["C", "D3"], n_eval=5)).json()["job_id"]); check(j["status"] == "done" and j["estimated_llm_calls"] == 10, "C + D3 sur 5 incidents : 10 appels estimés")

    print("— quota Gemini épuisé (simulé)")
    c.post("/config", json=dict(backend="gemini", model="gemini-3.5-flash"))
    class Quota:
        class models:
            @staticmethod
            def generate_content(model, contents, config): raise Exception("429 RESOURCE_EXHAUSTED quotaId GenerateRequestsPerDayPerProjectPerModel-FreeTier Please retry in 15h8.7s.")
    dso3._gemini_client = Quota
    rq = c.post("/diagnose", json=dict(alert_id=aid)); check(rq.status_code == 429 and "JOURNALIER" in rq.json()["detail"], "/diagnose → 429 avec message clair")
    j = wait(c.post("/evaluate", json=dict(methods=["C"], n_eval=3)).json()["job_id"]); check(j["status"] == "paused_quota", "évaluation en pause propre : " + j["message"][:60] + "…")
    check(c.get("/status").json()["llm"]["model"] == "gemini-3.5-flash", "modèle demandé visible dans /status")

    print("— changement de configuration")
    r = c.post("/config", json=dict(backend="stub", prompt="P0_zero_shot", window_hours=48)); check(r.status_code == 200 and r.json()["applied"]["window_hours"] == 48, "POST /config : prompt et fenêtre modifiés")
    check(c.post("/config", json=dict(workdir="n_importe_quoi")).status_code == 422, "workdir invalide → 422 (pas de plantage)")

    print("— agent 3 (immunité & post-mortem)")
    diag_for_a3 = c.post("/diagnose", json=dict(alert_id=aid)).json()
    r_a3 = c.post("/agent3/run", json=dict(
        alert_id=aid,
        suspect_commit=diag_for_a3["suspect_commit"],
        author=diag_for_a3.get("author", "N/A"),
        message=diag_for_a3.get("message", ""),
        suspicion_score=diag_for_a3.get("suspicion_score", 1.0),
        reason=diag_for_a3.get("reason", "")
    )).json()
    check(r_a3["immunity"]["valid"], "agent 3 : immunité birectionnelle validée")
    check(r_a3["canary"]["promoted"], "agent 3 : canary 100% promu")
    check(len(r_a3["postmortem"]["markdown"]) > 500, "agent 3 : post-mortem rédigé")
    check(len(c.get("/agent3/postmortems").json()) >= 1, "agent 3 : liste des post-mortems en base")
    check(len(c.get("/agent3/immunity_tests").json()) >= 1, "agent 3 : liste des tests d'immunité en base")
print(f"\n{n_ok} vérifications réussies.")
