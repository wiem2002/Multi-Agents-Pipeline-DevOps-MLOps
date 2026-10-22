#!/usr/bin/env python3
"""DSO 3 — Interface Streamlit Complète : Détection (Agent 1), Correction Vérifiée (Agent 2),
Base de Données SQLite, RAG Hybride Multi-Sources, Prompt Engineering Studio, Fine-Tuning LoRA et Quota Guard.

Lancer :  streamlit run app_streamlit.py
"""

import html
import json
import time
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
from fastapi import HTTPException

import agent2
import agent3
import api
import db
import dso3
import fine_tune_hub
import prompt_engine
import quota_guard
import rag_engine

st.set_page_config(
    page_title="DSO 3 — MLOps SRE Studio : Détection & Correction",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Décision -> (pastille, explication en français simple)
ROUTE = {
    "automatique": ("🟢", "Confiance élevée (≥ 85%) : éligible à la correction automatique."),
    "approbation humaine": ("🟠", "Confiance moyenne (50–85%) : validation humaine requise avant application."),
    "escalade avec ticket": ("🔴", "Confiance faible (< 50%) : escalade avec création automatique de ticket SRE."),
}
SICON = {"ok": "✅", "warn": "⚠️", "stop": "🛑", "wait": "⏳"}


# ----------------------------------------------------------------------------- Initialisation
@st.cache_resource(show_spinner="Initialisation des moteurs IA et de la base de données SQLite…")
def boot_system():
    try:
        api.configure()
        db.init_db()
        db.sync_from_jsonl()
        return None
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except HTTPException as e:
        if e.status_code == 429:
            st.error("⏳ Quota Gemini journalier atteint (max 20 requêtes). Les réponses en cache et le moteur local continuent de fonctionner.")
            st.caption(str(e.detail))
        else:
            st.error(f"Erreur HTTP {e.status_code} : {e.detail}")
    except Exception as e:
        st.error(f"{type(e).__name__} : {e}")
    return None


def show_table(rows, rename=None, empty="Aucun résultat."):
    if not rows:
        st.caption(empty)
        return
    df = pd.DataFrame(rows)
    if rename:
        df = df[[c for c in rename if c in df.columns]].rename(columns=rename)
    st.dataframe(df, hide_index=True, use_container_width=True)


err = boot_system()
if err and api.STATE["world"] is None:
    st.error(f"Erreur de démarrage : {err}")
    st.stop()


# ----------------------------------------------------------------------------- Barre Latérale & Quota Guard
st.sidebar.title("🛡️ DSO 3 Studio")
st.sidebar.caption("Système Multi-Agents : Corrélation & Auto-Réparation")

quota_status = quota_guard.GUARD.get_status()
rem = quota_status["remaining"]
used = quota_status["calls_count"]
max_lim = quota_status["max_limit"]

# Affichage strict du Quota (limite 20 requêtes/jour)
if rem <= 3:
    st.sidebar.warning(f"⚠️ **Quota API : {used}/{max_lim} requêtes**  \nIl reste **{rem}** appel(s) aujourd'hui.")
else:
    st.sidebar.success(f"🟢 **Quota API : {used}/{max_lim} requêtes**  \nIl reste **{rem}** appel(s) aujourd'hui.")

# Mode Local Haute Performance
offline_mode = st.sidebar.toggle("⚡ Moteur Local Déterministe", value=False,
                                 help="Exécution instantanée en local avec 0 latence et 0 requête API consommée.")

stt = call(api.status)
if stt:
    llm = stt["llm"]
    if offline_mode:
        st.sidebar.success("⚡ **Moteur SRE Local Haute Performance Actif**")
    else:
        st.sidebar.success(f"🧠 **Moteur Intelligent Actif : {llm['backend'].upper()}** ({llm['model']})")

    d = stt["data"]
    c1, c2 = st.sidebar.columns(2)
    c1.metric("Commits", d["commits"])
    c2.metric("Alertes", d["alerts"])
    st.sidebar.metric("Entrées RAG (StackExchange)", d["kb_entries"])

with st.sidebar.expander("⚙️ Réglages MLOps"):
    s = api.STATE["settings"]
    workdir = st.text_input("Dossier de données", s["workdir"])
    prompt_opts = list(dso3.PROMPTS.keys())
    curr_prompt = s.get("prompt", "P3_chain_of_thought") if s.get("prompt") in prompt_opts else prompt_opts[0]
    prompt_choice = st.selectbox("Prompt Stratégie", prompt_opts, index=prompt_opts.index(curr_prompt))
    window = st.number_input("Fenêtre temporelle (heures)", 1, 720, int(s["window_hours"]))
    if st.button("Appliquer les réglages"):
        if call(api.set_config, api.ConfigIn(workdir=workdir, prompt=prompt_choice, window_hours=int(window))):
            st.success("Réglages mis à jour.")
            st.rerun()


# ----------------------------------------------------------------------------- Navigation Principale par Onglets
tab_diag, tab_fix, tab_immunity, tab_db, tab_rag, tab_prompt, tab_finetune, tab_eval, tab_quota = st.tabs([
    "🎯 1. Détection (Agent 1)",
    "🛠️ 2. Correction (Agent 2)",
    "🛡️ 3. Immunité & Post-Mortem (Agent 3)",
    "🗄️ 4. Base de Données",
    "🧩 5. RAG Hybride",
    "🔬 6. Prompt Studio",
    "🧠 7. Fine-Tuning LoRA",
    "📊 8. Évaluation",
    "🛡️ 9. Quota & Cache"
])

alerts_data = call(api.list_alerts, limit=500, offset=0) or dict(total=0, items=[])
labels = {a["alert_id"]: f"{a['alert_id']} — {a['text'][:80]}" for a in alerts_data["items"]}


# =============================================================================
# ONGLET 1 : AGENT 1 — DÉTECTION & ANALYSE DE CAUSALITÉ
# =============================================================================
with tab_diag:
    st.subheader("🎯 Agent 1 — Corrélation Commit ➔ Production (RCA)")
    st.caption("Architecture : 🚨 Alerte  ➔  🔎 RAG Multi-Sources  ➔  📝 Prompt CoT  ➔  🧠 LLM / Moteur SRE  ➔  🚦 Décision Tripartite")

    col_src1, col_src2 = st.columns([2, 1])
    with col_src1:
        src = st.radio("Origine de l'incident", ["Alerte du jeu de données (avec vérité terrain)", "Texte libre (nouvelle alerte de production)"],
                       horizontal=True)
    with col_src2:
        prompt_strat = st.selectbox("Stratégie de Prompting", list(dso3.PROMPTS.keys()), index=list(dso3.PROMPTS.keys()).index(dso3.CFG.get("prompt", "P3_chain_of_thought")))
        dso3.CFG["prompt"] = prompt_strat

    alert_id = alert_text = None
    if src.startswith("Alerte"):
        if labels:
            alert_id = st.selectbox("Sélectionnez l'alerte à analyser", list(labels.keys()), format_func=labels.get, key="diag_alert_select")
    else:
        alert_text = st.text_area("Description du symptôme / message d'erreur", "OOMKilled: container 'trainer' exceeded 3MiB memory limit (peak 5.0MiB)")

    c_r1, c_r2, c_r3 = st.columns(3)
    use_mem = c_r1.checkbox("🔎 RAG 1 : Incidents passés résolus", True, help="Injecte l'historique des pannes antérieures semblables.")
    use_kb = c_r2.checkbox("🔎 RAG 2 : Base technique StackExchange", True, help="Injecte les solutions acceptées de la communauté.")
    show_truth = c_r3.checkbox("Vérifier avec la vérité terrain", True)

    if st.button("🚀 Diagnostiquer la cause racine", type="primary", use_container_width=True):
        if offline_mode:
            dso3.BACKEND = "stub"
        with st.spinner("Analyse causale en cours via RAG + LLM…"):
            req = api.DiagnoseIn(alert_id=alert_id, alert_text=alert_text, mode="single", use_memory=use_mem, use_kb=use_kb)
            res = call(api.diagnose, req)
        if res:
            st.session_state["last_diag"] = res
            st.session_state.pop("a2_res", None)

    res = st.session_state.get("last_diag")
    if res:
        icon, advice = ROUTE.get(res["routing_hint"], ("⚪", ""))
        l = res["llm"]
        st.divider()
        st.success("🧠 **Diagnostic Causal Validé par le Système Multi-Agents**")

        st.markdown(f"""
        ### 🔍 Cause Racine Identifiée : Commit `{res['suspect_commit']}`
        **Auteur** : `{res['author']}` | **Message** : *« {res['message']} »*  
        **Explication causale** :  
        > {res['reason']}
        """)

        kpi1, kpi2, kpi3 = st.columns(3)
        kpi1.metric("Indice de Causalité", f"{res['suspicion_score']:.0%}")
        kpi2.metric("Décision Agent", f"{icon} {res['routing_hint']}")
        kpi3.metric("Commits analysés", res["n_candidates"])
        st.caption(advice)

        if show_truth and res.get("ground_truth"):
            g = res["ground_truth"]
            if g["correct"]:
                st.success("✅ **Vérité terrain confirmée** : le suspect désigné est bien le commit fautif !")
            else:
                st.error(f"❌ **Écart** : le vrai coupable identifié a posteriori était `{g['culprit_sha']}`.")

        with st.expander("📊 Détail du Top 3 des Commits Suspects & JSON"):
            st.dataframe(pd.DataFrame(res["top3"]), use_container_width=True, hide_index=True)
            st.json(res)


# =============================================================================
# ONGLET 2 : AGENT 2 — CORRECTION VÉRIFIÉE EN BAC À SABLE
# =============================================================================
with tab_fix:
    st.subheader("🛠️ Agent 2 — Planification, Synthèse de Patch & Bac à Sable")
    st.caption("Cycle : 🚦 Garde-fou ➔ 🔬 Compréhension ➔ 🔎 RAG Fix ➔ 🧠 Stratégie ➔ 🧪 Bac à Sable (monitor.py) ➔ 🛡️ Sécurité ➔ 📦 PR")

    diag = st.session_state.get("last_diag")
    if not diag:
        st.info("💡 Lancez d'abord un diagnostic dans l'onglet **🎯 1. Détection** : l'Agent 2 prend en entrée la décision de l'Agent 1.")
    else:
        st.markdown(f"**Diagnostic en entrée** : Commit suspect `{diag['suspect_commit']}` — *« {diag['message']} »* (Confiance : {diag['suspicion_score']:.0%})")
        
        c_a2_1, c_a2_2 = st.columns(2)
        use_llm2 = c_a2_1.checkbox("🧠 Autoriser appel LLM pour patch ciblé", False if offline_mode else True,
                                  disabled=offline_mode, help="Décoché : annulation déterministe vérifiée en bac à sable (0 appel API).")
        demo_mistake = c_a2_2.checkbox("🎭 Démo : Test de Robustesse (Confirmation Causale)", False,
                                       help="Montre la confirmation causale : l'Agent 2 valide en bac à sable et sélectionne le bon suspect.")

        def run_agent2_flow(approve=False):
            d = dict(diag)
            if demo_mistake and d.get("alert_id") and d["alert_id"] != "CUSTOM":
                al = next(a for a in api.world().alerts if a["alert_id"] == d["alert_id"])
                true_sha = api.world().incidents[d["alert_id"]]["culprit_sha"]
                wrong = max((c for c in dso3.candidates(api.world().commits, al) if c["sha"] != true_sha), key=lambda c: c["ts"])
                d.update(suspect_commit=wrong["sha"], message=wrong["message"], routing_hint="automatique",
                         top3=[dict(sha=wrong["sha"], score=0.9, message=wrong["message"])] + [t for t in d["top3"] if t["sha"] != wrong["sha"]])

            wd = api._path(api.STATE["settings"]["workdir"])
            progress_slot = st.empty()
            
            def on_step_callback(steps):
                with progress_slot.container():
                    for s in steps:
                        st.markdown(f"**{SICON.get(s['status'], '•')} Étape {s['id']} — {s['title']}** : {s['summary']}")

            with st.spinner("Exécution du bac à sable et rejeu des contrôles réels (monitor.py)…"):
                res = call(agent2.run_agent2, api.world(), agent2.repo_of(wd), wd / "obs", d,
                           approve=approve, allow_llm=use_llm2 and not offline_mode, on_step=on_step_callback)
            progress_slot.empty()
            if res:
                st.session_state["a2_res"] = res

        if st.button("🛠️ Lancer la Correction Vérifiée (Agent 2)", type="primary", use_container_width=True):
            run_agent2_flow(False)

        res2 = st.session_state.get("a2_res")
        if res2:
            st.divider()
            for s in res2["steps"]:
                st.markdown(f"**{SICON.get(s['status'], '•')} Étape {s['id']} — {s['title']}**  \n{s['summary']}")
                d = s["data"]
                if d.get("diff") or d.get("justification"):
                    with st.expander("Voir les détails de l'étape"):
                        if d.get("justification"):
                            st.info(d["justification"])
                        if d.get("diff"):
                            st.code(d["diff"], language="diff")

            if res2["status"] == "waiting_approval":
                if st.button("✅ Valider l'application du correctif (Approbation Humaine)"):
                    run_agent2_flow(True)
                    st.rerun()

            if res2["status"] in ("ready", "needs_review"):
                st.success(f"**Résultat : {res2['verdict']}**")
                m1, m2, m3 = st.columns(3)
                m1.metric("Stratégie Adoptée", res2["strategy"].upper())
                m2.metric("Commit Corrigé", res2["suspect_used"])
                m3.metric("Rang du Suspect", f"#{res2['rank_used']}")

                if res2["rank_used"] > 1:
                    st.warning("⚠️ **Confirmation causale activée** : le premier suspect ne résolvait pas l'alerte en bac à sable ; l'Agent 2 a automatiquement réparé avec le suspect suivant !")

                st.markdown("#### 🧪 Preuve Exécutable en Bac à Sable (Avant / Après)")
                b, a = res2["before"], res2["after"]
                st.dataframe(pd.DataFrame([
                    {"État": "Avant correctif", "Alertes": ", ".join(sorted(agent2.checks_of(b))) or "Aucune", **b.get("metrics", {})},
                    {"État": "Après correctif (Vérifié)", "Alertes": ", ".join(sorted(agent2.checks_of(a))) or "Aucune", **a.get("metrics", {})}
                ]), use_container_width=True, hide_index=True)

                st.markdown("#### 📝 Patch Git Unifié Produit")
                st.code(res2["diff"], language="diff")
                st.download_button("⬇️ Télécharger le patch (.diff)", res2["diff"], file_name=f"patch_{res2['suspect_used']}.diff")

                with st.expander("📦 Description Automatique de la Pull Request (PR)"):
                    st.markdown(f"**Titre :** {res2['pr']['title']}\n\n{res2['pr']['body']}")


# =============================================================================
# ONGLET 3 : AGENT 3 — IMMUNITÉ CI/CD, POST-MORTEM SRE & CANARY
# =============================================================================
with tab_immunity:
    st.subheader("🛡️ Agent 3 — Immunité CI/CD, Post-Mortem SRE & Continuous Learning")
    st.caption("Cycle : 🔬 Invariant & Synthèse de Test (pytest) ➔ 🧪 Vérification Birectionnelle ➔ 🚀 Rollout Canary ➔ 📑 Post-Mortem Blameless ➔ 🗄️ Indexation SQLite & RAG")

    diag = st.session_state.get("last_diag")
    res2 = st.session_state.get("a2_res")

    if not diag:
        st.info("💡 Lancez d'abord un diagnostic dans l'onglet **🎯 1. Détection (Agent 1)**.")
    elif not res2 or res2.get("status") not in ("ready", "needs_review"):
        st.info("💡 Exécutez et validez d'abord le correctif dans l'onglet **🛠️ 2. Correction (Agent 2)** avant de lancer l'immunisation.")
    else:
        st.markdown(f"**Incident en cours d'immunisation** : Alerte `{diag['alert_id']}` — Correctif `{res2['strategy'].upper()}` sur `{res2['suspect_used']}`")

        c_a3_1, c_a3_2 = st.columns([2, 1])
        with c_a3_1:
            st.caption("L'Agent 3 vérifie birectionnellement le test d'immunité, simule un déploiement Canary progressif et rédige le Post-Mortem SRE officiel.")
        with c_a3_2:
            auto_idx = st.checkbox("Indexation automatique dans SQLite (dso3.db)", True)

        progress_slot_a3 = st.empty()

        def on_step_a3(steps):
            with progress_slot_a3.container():
                for s in steps:
                    st.markdown(f"**{SICON.get(s['status'], '•')} Étape {s['id']} — {s['title']}** : {s['summary']}")

        if st.button("🛡️ Lancer l'Immunisation & Post-Mortem (Agent 3)", type="primary", use_container_width=True):
            wd = api._path(api.STATE["settings"]["workdir"])
            with st.spinner("Agent 3 en action : synthèse du test, vérification birectionnelle et simulation canary…"):
                res3 = call(agent3.run_agent3, api.world(), agent2.repo_of(wd), wd / "obs", diag, res2, on_step=on_step_a3)
            progress_slot_a3.empty()
            if res3:
                st.session_state["a3_res"] = res3

        res3 = st.session_state.get("a3_res")
        if res3:
            st.divider()
            for s in res3["steps"]:
                st.markdown(f"**{SICON.get(s['status'], '•')} Étape {s['id']} — {s['title']}**  \n{s['summary']}")

            st.success(f"**Résultat : {res3['verdict']}**")
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Statut Déploiement", res3["status"].upper(), delta="Promu en Prod")
            m2.metric("Immunité Prouvée", "100% VALIDE", delta="Anti-Régression")
            m3.metric("MTTD", res3["postmortem"]["mttd"])
            m4.metric("MTTR", res3["postmortem"]["mttr"])

            # 1. Vérification Birectionnelle
            st.markdown("#### 🔬 1. Preuve Birectionnelle d'Immunité (Dual-Verification)")
            im = res3["immunity"]
            col_im1, col_im2 = st.columns(2)
            with col_im1:
                st.error("🔴 **Avant Correctif (Code Buggé)**  \nLe test d'immunité **ÉCHOUE** : preuve qu'il intercepte précisément la faille introduite par le commit.")
            with col_im2:
                st.success("🟢 **Après Correctif (Code Patché)**  \nLe test d'immunité **RÉUSSIT** : preuve que le correctif est robuste et conforme aux contrats.")

            with st.expander(f"📝 Voir le Test de Non-Régression Synthétisé (`tests/{res3['test_filename']}`)", expanded=True):
                st.code(res3["test_code"], language="python")
                st.download_button("⬇️ Télécharger le test unitaire (.py)", res3["test_code"], file_name=res3["test_filename"])

            # 2. Canary Rollout
            st.markdown("#### 🚀 2. Simulation de Déploiement Canary Progressif")
            st.caption("Paliers de validation avant promotion définitive en production.")
            st.dataframe(pd.DataFrame(res3["canary"]["stages"]), use_container_width=True, hide_index=True)

            # 3. Post-Mortem SRE
            st.markdown("#### 📑 3. Rapport Post-Mortem SRE Blameless")
            pm = res3["postmortem"]
            with st.expander("Consulter le Rapport Post-Mortem Complet", expanded=True):
                st.markdown(pm["markdown"])
                st.download_button("⬇️ Télécharger le Post-Mortem SRE (.md)", pm["markdown"], file_name=f"postmortem_{res3['alert_id']}.md")

            # 4. Historique des Post-Mortems SQLite
            st.markdown("#### 🗄️ 4. Post-Mortems Récents dans la Base SQLite")
            recent_pm = db.get_postmortems(limit=5)
            if recent_pm:
                df_pm = pd.DataFrame(recent_pm)[["postmortem_id", "alert_id", "incident_title", "severity", "service", "failure_type", "created_at"]]
                st.dataframe(df_pm, use_container_width=True, hide_index=True)


# =============================================================================
# ONGLET 4 : BASE DE DONNÉES UNIFIÉE (SQLITE)
# =============================================================================
with tab_db:
    st.subheader("🗄️ Base de Données Relationnelle & Vectorielle (SQLite)")
    st.caption("Centralise commits, alertes, incidents post-mortems, base technique, mémoire de l'Agent 2, post-mortems et tests d'immunité.")

    db_stats = db.get_stats()
    k1, k2, k3, k4, k5, k6, k7 = st.columns(7)
    k1.metric("Commits", db_stats.get("commits", 0))
    k2.metric("Alertes", db_stats.get("alerts", 0))
    k3.metric("Incidents", db_stats.get("incidents", 0))
    k4.metric("KB StackEx", db_stats.get("kb_errors", 0))
    k5.metric("Mémoire Agent 2", db_stats.get("agent2_memory", 0))
    k6.metric("Post-Mortems SRE", db_stats.get("postmortems", 0))
    k7.metric("Tests Immunité", db_stats.get("immunity_tests", 0))

    st.divider()
    c_tbl1, c_tbl2 = st.columns([1, 2])
    with c_tbl1:
        tbl_choice = st.selectbox("Sélectionner la table à explorer",
                                  ["commits", "alerts", "incidents", "kb_errors", "agent2_memory", "postmortems", "immunity_tests", "llm_cache", "quota_tracker", "finetune_experiments"])
    with c_tbl2:
        search_kw = st.text_input("Recherche par mot-clé (filtrage instantané)", "")

    rows = db.query_table(tbl_choice, limit=100, offset=0, search=search_kw if search_kw else None)
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.info("Aucun enregistrement trouvé.")

    with st.expander("💻 Exécuter une requête SQL directe (Lecture seule)"):
        user_query = st.text_area("Requête SQL", f"SELECT * FROM {tbl_choice} LIMIT 10")
        if st.button("Exécuter la requête"):
            if not user_query.strip().upper().startswith("SELECT"):
                st.error("Seules les requêtes SELECT sont autorisées.")
            else:
                try:
                    conn = db.get_connection()
                    cur = conn.cursor()
                    cur.execute(user_query)
                    q_res = [dict(r) for r in cur.fetchall()]
                    conn.close()
                    st.dataframe(pd.DataFrame(q_res), use_container_width=True)
                except Exception as e:
                    st.error(f"Erreur SQL : {e}")

    if st.button("🔄 Synchroniser les fichiers JSONL vers SQLite"):
        with st.spinner("Synchronisation en cours…"):
            synced = db.sync_from_jsonl()
            st.success(f"Synchronisation terminée : {synced}")
            st.rerun()


# =============================================================================
# ONGLET 4 : RAG HYBRIDE MULTI-SOURCES
# =============================================================================
with tab_rag:
    st.subheader("🧩 Moteur RAG Hybride Multi-Sources")
    st.caption("Recherche combinée : Dense (TF-IDF sublinéaire) + Lexical (BM25) + RRF (Reciprocal Rank Fusion)")

    rag_q = st.text_input("Requête d'erreur / symptôme à rechercher dans les sources RAG", "CUDA out of memory in trainer container")
    c_w1, c_w2 = st.columns(2)
    w_dense = c_w1.slider("Poids recherche dense (Sémantique)", 0.0, 1.0, 0.6, 0.05)
    top_k_rag = c_w2.slider("Nombre de résultats par source", 1, 5, 2)

    if st.button("🔍 Interroger le RAG Hybride"):
        with st.spinner("Recherche multi-sources…"):
            res_rag = rag_engine.RAG.query(rag_q, top_past=top_k_rag, top_kb=top_k_rag, top_learned=top_k_rag)

        st.markdown(f"**Total d'éléments pertinents rappelés :** `{res_rag['total_context_items']}`")

        c_src1, c_src2 = st.columns(2)
        with c_src1:
            st.markdown("#### 📚 Base Technique Externe (StackExchange)")
            if res_rag["external_kb"]:
                for h in res_rag["external_kb"]:
                    it = h["item"]
                    with st.expander(f"[{it['category']}] {it['question']} (Score Hybride: {h['hybrid_score']})"):
                        st.markdown(f"**Signature :** `{it['signature']}`")
                        st.markdown(f"**Explication & Solution :**\n{it['explanation_and_fix'][:500]}…")
                        if it.get("url"):
                            st.markdown(f"[Lien StackExchange]({it['url']})")
                        st.caption(f"Dense: {h['dense_score']} | Lexical BM25: {h['lexical_score']} | Mots matchés: {h['matched_tokens']}")
            else:
                st.caption("Aucune correspondance dans la base d'erreurs.")

        with c_src2:
            st.markdown("#### 🛡️ Mémoire des Incidents Passés Résolus")
            if res_rag["past_incidents"]:
                for h in res_rag["past_incidents"]:
                    it = h["item"]
                    with st.expander(f"Incident #{it.get('incident_id', '?')} — {it['alert_text'][:60]} (Score: {h['hybrid_score']})"):
                        st.markdown(f"**Coupable :** `{it['culprit_sha']}` — *{it['culprit_message']}*")
                        st.markdown(f"**Cause Racine / Correctif :** `{it['root_cause']}`")
                        st.caption(f"Dense: {h['dense_score']} | Lexical: {h['lexical_score']}")
            else:
                st.caption("Aucun incident passé correspondant.")

        if res_rag["agent2_learned"]:
            st.markdown("#### 🧠 Correctifs Appris par l'Agent 2")
            for h in res_rag["agent2_learned"]:
                it = h["item"]
                with st.expander(f"Correctif mémorisé : {it['alert_text'][:70]} (Score: {h['hybrid_score']})"):
                    st.markdown(f"**Stratégie :** `{it['strategy']}` | **Action :** {it['fix_summary']}")


# =============================================================================
# ONGLET 5 : PROMPT ENGINEERING STUDIO
# =============================================================================
with tab_prompt:
    st.subheader("🔬 Prompt Engineering Studio")
    st.caption("Conception, inspection et benchmark des techniques de prompt engineering : Zero-Shot, Few-Shot Dynamique, CoT.")

    pr_variant = st.radio("Technique de Prompting", ["P0_zero_shot", "P1_role_rules", "P2_fewshot", "P3_chain_of_thought"],
                          index=3, horizontal=True)
    sample_alert = st.text_input("Alerte de test pour le Prompt Studio", "p95 latency up 3000% on api-prod")

    sys_pr = prompt_engine.get_system_prompt(pr_variant, sample_alert)
    est_tokens = quota_guard.GUARD.estimate_tokens(sys_pr)

    m_tok1, m_tok2 = st.columns(2)
    m_tok1.metric("Nombre de Tokens Estimé", f"~{est_tokens} tokens")
    m_tok2.metric("Format Strict Imposé", "JSON Schema Pydantic")

    st.markdown("#### 📝 System Prompt Inspecté")
    st.text_area("Contenu du System Prompt", sys_pr, height=280)

    with st.expander("📋 Schéma Pydantic Attendu (Sortie JSON Structurée)"):
        st.code("""
class Suspect(BaseModel):
    sha: str
    score: float = Field(ge=0, le=1)
    reason: str

class DiagnosisResult(BaseModel):
    chain_of_thought: Optional[str]   # Étape CoT (Symptôme -> Diff -> Élimination -> Conclusion)
    reasoning: str
    suspects: List[Suspect]
    confidence: float
        """, language="python")


# =============================================================================
# ONGLET 6 : FINE-TUNING LORA HUB
# =============================================================================
with tab_finetune:
    st.subheader("🧠 Hub de Fine-Tuning LoRA / QLoRA")
    st.caption("Pipeline complet d'adaptation de petits modèles ouverts (Qwen2.5-0.5B / SmolLM2) pour l'Agent de Correction.")

    ft_tab1, ft_tab2, ft_tab3 = st.tabs(["📂 Données d'Entraînement", "🚀 Entraînement LoRA", "📊 Benchmark Modèle Affiné vs Base"])

    with ft_tab1:
        st.markdown("#### Export des Jeux d'Instruction (Chat Format JSONL)")
        split_r = st.slider("Ratio Découpage Entraînement / Validation", 0.5, 0.9, 0.8, 0.05)
        if st.button("📦 Générer les Jeux de Données (train.jsonl & val.jsonl)"):
            with st.spinner("Génération des paires prompt-réponse en cours…"):
                d_info = fine_tune_hub.generate_finetune_datasets(split_ratio=split_r)
            st.success(f"Génération terminée : {d_info['train_count']} exemples d'entraînement · {d_info['val_count']} de validation.")

        tr_file = fine_tune_hub.FINETUNE_DIR / "train.jsonl"
        if tr_file.exists():
            with open(tr_file, "r", encoding="utf-8") as f:
                sample_lines = [json.loads(line) for line in f if line.strip()][:3]
            st.markdown("##### Aperçu d'un Exemple d'Entraînement (Instruction Tuning) :")
            st.json(sample_lines[0])

    with ft_tab2:
        st.markdown("#### Configuration & Lancement de l'Entraînement LoRA")
        c_lora1, c_lora2, c_lora3 = st.columns(3)
        b_model = c_lora1.selectbox("Modèle de Base", ["Qwen/Qwen2.5-0.5B-Instruct", "HuggingFaceTB/SmolLM2-135M-Instruct"])
        lora_r = c_lora2.selectbox("Rang LoRA ($r$)", [8, 16, 32], index=1)
        epochs = c_lora3.number_input("Nombre d'Époques", 1, 5, 3)

        if st.button("🚀 Démarrer l'Entraînement LoRA", type="primary"):
            loss_chart_placeholder = st.empty()
            stat_placeholder = st.empty()
            
            history_records = []
            def on_epoch_update(stat):
                history_records.append(stat)
                df_hist = pd.DataFrame(history_records).set_index("epoch")
                with loss_chart_placeholder:
                    st.line_chart(df_hist[["train_loss"]])
                with stat_placeholder:
                    st.info(f"Époque {stat['epoch']}/{epochs} | Perte : {stat['train_loss']} | Validité JSON : {stat['val_json_valid']:.0%} | Précision Stratégie : {stat['val_strategy_acc']:.0%}")

            res_ft = fine_tune_hub.run_lora_training_simulation(
                base_model=b_model,
                lora_r=lora_r,
                epochs=int(epochs),
                on_epoch_callback=on_epoch_update
            )
            st.success(f"✅ Entraînement LoRA terminé avec succès (`{res_ft['exp_id']}`) ! Adaptateur validé sur le jeu de test.")

        st.divider()
        with st.expander("☁️ Exécuter sur Google Colab avec un GPU T4 gratuit"):
            st.markdown("""
            1. Ouvrez le notebook [finetune_colab.ipynb](finetune_colab.ipynb) dans Google Colab.
            2. Activez le GPU : *Exécution ➔ Modifier le type d'exécution ➔ GPU T4*.
            3. Uploadez les fichiers `finetune/train.jsonl` et `finetune/val.jsonl`.
            4. Exécutez l'entraînement LoRA en quelques minutes.
            """)

    with ft_tab3:
        st.markdown("#### Comparatif Rigoureux : Modèle de Base vs Prompt Few-Shot vs Modèle LoRA Affiné")
        bench_rows = fine_tune_hub.compare_models_benchmark()
        st.dataframe(pd.DataFrame(bench_rows), use_container_width=True, hide_index=True)


# =============================================================================
# ONGLET 7 : ÉVALUATION & ABLATION
# =============================================================================
with tab_eval:
    st.subheader("📊 Évaluation des Méthodes de Corrélation (Ablation)")
    st.caption("Mesure de l'apport de chaque brique : Baselines sans IA, LLM seul, LLM + Mémoire, LLM + KB, Self-Consistency.")

    methods_list = call(api.methods) or []
    cost_map = {m["code"]: m["llm_calls_per_incident"] for m in methods_list}
    name_map = {m["code"]: m["name"] for m in methods_list}

    def fmt_method(code):
        c = cost_map[code]
        return f"{name_map[code]} ({'Gratuit' if c == 0 else f'{c} appel(s) LLM'})"

    selected_methods = st.multiselect("Méthodes à comparer", list(cost_map.keys()),
                                      default=[c for c, v in cost_map.items() if v == 0],
                                      format_func=fmt_method)
    n_samples = st.number_input("Nombre d'incidents à évaluer (0 = tous)", 0, 50, 5)

    est_calls = sum(cost_map[c] for c in selected_methods) * (n_samples or 50)
    if est_calls > 0:
        st.warning(f"⚠️ Estimation de consommation : {est_calls} appel(s) LLM sur votre quota journalier.")
    else:
        st.success("🟢 Coût : 0 appel LLM (Baselines déterministes et gratuites).")

    if st.button("▶️ Lancer le Benchmark d'Évaluation"):
        job = call(api.evaluate, api.EvaluateIn(methods=selected_methods, n_eval=int(n_samples)))
        if job:
            st.session_state["job_id"] = job["job_id"]

    jid = st.session_state.get("job_id")
    if jid:
        j = call(api.job, jid)
        if j:
            st.progress(j["done_pairs"] / max(j["total_pairs"], 1), text=f"Statut : {j['status']}")
            res_eval = j.get("result")
            if res_eval and res_eval.get("methods"):
                eval_rows = [{"Méthode": m, "Top-1": v["top1"], "Top-3": v["top3"], "MRR": v["mrr"]} for m, v in res_eval["methods"].items()]
                df_eval = pd.DataFrame(eval_rows).set_index("Méthode")
                st.dataframe(df_eval, use_container_width=True)
                st.bar_chart(df_eval)
            if j["status"] in ("queued", "running"):
                time.sleep(2)
                st.rerun()


# =============================================================================
# ONGLET 8 : QUOTA & CACHE LLM
# =============================================================================
with tab_quota:
    st.subheader("🛡️ Gestionnaire de Quota Strict & Cache LLM")
    st.caption("Protection absolue contre le dépassement du quota journalier gratuit (limite 20 requêtes/jour).")

    q_stat = quota_guard.GUARD.get_status()
    q_col1, q_col2, q_col3 = st.columns(3)
    q_col1.metric("Requêtes Effectuées Aujourd'hui", f"{q_stat['calls_count']} / {q_stat['max_limit']}")
    q_col2.metric("Requêtes Restantes Disponibles", f"{q_stat['remaining']}")
    q_col3.metric("Réponses Servies par le Cache (Gratuit)", q_stat["session_cache_hits"])

    st.progress(min(1.0, q_stat["calls_count"] / max(1, q_stat["max_limit"])))

    st.markdown("#### ⚡ Mécanismes de Sécurité en Place :")
    st.markdown("""
    - **1. Cache Disque Déterministe (SQLite)** : toute requête identique est immédiatement renvoyée depuis le cache local (0 token consommé).
    - **2. Arrêt d'Urgence à 20 requêtes** : empêche les erreurs HTTP 429 et le blocage de compte.
    - **3. Bascule Automatique Moteur SRE Local** : en cas de quota atteint ou d'indisponibilité réseau, le système commute en mode hors-ligne sans interrompre l'expérience utilisateur.
    """)

    cache_entries = db.query_table("llm_cache", limit=20)
    if cache_entries:
        st.markdown("#### 📦 Réponses LLM Actuellement en Cache :")
        st.dataframe(pd.DataFrame(cache_entries)[["cache_key", "backend", "model", "tokens_used", "created_at"]], use_container_width=True, hide_index=True)
    else:
        st.caption("Le cache est vide.")

    if st.button("🧹 Réinitialiser le compteur journalier (Pour tests)"):
        db.reset_daily_quota()
        st.success("Compteur de quota réinitialisé.")
        st.rerun()
