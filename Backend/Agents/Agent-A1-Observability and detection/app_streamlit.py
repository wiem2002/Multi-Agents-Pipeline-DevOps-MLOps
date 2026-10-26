#!/usr/bin/env python3
"""Agent 1 — Plateforme Dédiée : Observabilité & Détection (A1).

Conforme à l'architecture de référence :
  - ENTRÉES : Données brutes (multi-sources : logs, métriques, traces, événements, artefacts, code, pipelines, contexte métier)
  - CŒUR A1 : Collecte · Normalisation · Détection d'anomalies (OpenTelemetry, règles, seuils, enrichissement de contexte)
  - SORTIES :
      • AnomalyEvent (contexte enrichi)
      • EarlyWarning (tendances, dérive)
  - PILIERS INTELLIGENTS INTÉGRÉS :
      • Base de données unifiée SQLite (dso3.db)
      • Modèle de Langage (LLM Gemini / Claude / Moteur local)
      • Moteur RAG Hybride Multi-Sources (Dense + BM25 + RRF)
      • Prompt Engineering Studio (P0 à P4 OpenTelemetry CoT)
      • Fine-Tuning Hub LoRA / QLoRA dédié à l'Observabilité
"""

import json
import time
import importlib
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
from fastapi import HTTPException

import api
import db
import agent1_observability_detection as dso3
import fine_tune_hub
import otel_observability
import prompt_engine
import quota_guard
import rag_engine

# Forcer le rechargement à chaud des modules pour Streamlit
importlib.reload(db)
importlib.reload(otel_observability)

st.set_page_config(
    page_title="A1 — Observability & Detection Studio",
    page_icon="🔭",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Décision -> (pastille, explication en français simple)
ROUTE = {
    "automatique": ("🟢", "Confiance élevée (≥ 85%) : éligible à la remédiation automatique."),
    "approbation humaine": ("🟠", "Confiance moyenne (50–85%) : validation SRE requise."),
    "escalade avec ticket": ("🔴", "Confiance faible (< 50%) : escalade avec création de ticket P1/P2."),
}

# ----------------------------------------------------------------------------- Initialisation
@st.cache_resource(show_spinner="Initialisation du Moteur A1, OpenTelemetry & SQLite…")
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
            st.error("⏳ Quota journalier atteint. Le cache déterministe et le moteur local continuent de fonctionner.")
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

engine = otel_observability.get_engine()

# ----------------------------------------------------------------------------- Barre Latérale
st.sidebar.title("🔭 A1 — Observability Studio")
st.sidebar.caption("Collecte · Normalisation · Détection d'anomalies · OpenTelemetry")

st.sidebar.success("🟢 **OpenTelemetry SDK 1.45.1 Actif** (W3C TraceContext)")

quota_status = quota_guard.GUARD.get_status()
rem = quota_status["remaining"]
used = quota_status["calls_count"]
max_lim = quota_status["max_limit"]

if rem <= 3:
    st.sidebar.warning(f"⚠️ **Quota API LLM : {used}/{max_lim} requêtes**  \nReste : **{rem}** appel(s).")
else:
    st.sidebar.info(f"ℹ️ **Quota API LLM : {used}/{max_lim} requêtes**  \nReste : **{rem}** appel(s).")

offline_mode = st.sidebar.toggle("⚡ Moteur IA Local Déterministe", value=False,
                                 help="Analyse déterministe locale instantanée sans consommation de quota.")

stt = call(api.status)
if stt:
    d = stt["data"]
    c1, c2 = st.sidebar.columns(2)
    c1.metric("Commits VCS", d["commits"])
    c2.metric("Alertes Prod", d["alerts"])
    st.sidebar.metric("Entrées RAG Indexées", d["kb_entries"])

with st.sidebar.expander("⚙️ Paramètres des Seuils SLA"):
    th_mem = st.number_input("Seuil Mémoire (MiB)", 1.0, 10.0, float(engine.thresholds["memory_limit_mib"]), 0.5)
    th_psi = st.number_input("Seuil Dérive PSI", 0.05, 0.90, float(engine.thresholds["psi_drift_limit"]), 0.05)
    th_lat = st.number_input("Facteur Latence p95", 1.1, 3.0, float(engine.thresholds["latency_factor_limit"]), 0.1)
    if st.button("Mettre à jour les seuils"):
        engine.thresholds["memory_limit_mib"] = th_mem
        engine.thresholds["psi_drift_limit"] = th_psi
        engine.thresholds["latency_factor_limit"] = th_lat
        st.success("Seuils SLA mis à jour.")

# ----------------------------------------------------------------------------- En-tête Principal
st.markdown("""
# 🔭 Composant A1 — Observability & Detection
**Collecte · Normalisation · Détection d'anomalies · OpenTelemetry**
""")

st.info("""
**Architecture Spécifiée :**  
`Données brutes (multi-sources)` ➔ **`A1 - Observability & Detection`** ➔ **`AnomalyEvent (contexte enrichi)`** *(Sortie Critique)* & **`EarlyWarning (tendances, dérive)`** *(Sortie Préventive)*.
""")

# ----------------------------------------------------------------------------- Navigation Complète Dédiée A1
tab_multi, tab_otel, tab_rules, tab_outputs, tab_llm, tab_prompt, tab_rag, tab_finetune, tab_db = st.tabs([
    "📥 1. Données Brutes (Multi-Sources)",
    "🔄 2. Normalisation OpenTelemetry",
    "📏 3. Règles & Seuils d'Alerting",
    "🚨 4. Sorties (AnomalyEvent & EarlyWarning)",
    "🧠 5. LLM Détecteur (Diagnostic Causal)",
    "🔬 6. Prompt Engineering Studio",
    "🧩 7. Moteur RAG Hybride",
    "🎯 8. Fine-Tuning LoRA Hub",
    "🗄️ 9. Base de Données Télémétrique"
])

# =============================================================================
# ONGLET 1 : DONNÉES BRUTES (MULTI-SOURCES)
# =============================================================================
with tab_multi:
    st.subheader("📥 Données Brutes d'Observabilité (Multi-Sources)")
    st.caption("Ingestion agrégée des 8 sources brutes : Logs, métriques, traces, événements, artefacts, code, pipelines, contexte métier.")

    raw_data = engine.load_multi_source_raw_data()

    col_s1, col_s2, col_s3, col_s4 = st.columns(4)
    col_s1.metric("1. Logs Récents", len(raw_data["logs"]))
    col_s2.metric("2. Événements CI/CD", len(raw_data["events"]))
    col_s3.metric("3. Spans OTel Actifs", len(raw_data["traces"]))
    col_s4.metric("4. Commits Git Analysés", len(raw_data["code"].get("recent_commits", [])))

    st.markdown("---")
    c_m1, c_m2 = st.columns(2)

    with c_m1:
        st.markdown("#### 🪵 1. Logs & Événements Bruts de Production")
        if raw_data["logs"]:
            st.dataframe(pd.DataFrame(raw_data["logs"])[["ts", "source", "service", "severity", "payload"]], use_container_width=True, hide_index=True)
        else:
            st.caption("Aucun log d'erreur récent.")

        st.markdown("#### ⚙️ 2. Pipelines CI/CD & Déploiements")
        st.json(raw_data["pipelines"])

        st.markdown("#### 🏢 3. Contexte Métier & SLAs")
        st.json(raw_data["business_context"])

    with c_m2:
        st.markdown("#### 💻 4. Code & Dépôt Git (VCS)")
        if raw_data["code"].get("recent_commits"):
            st.dataframe(pd.DataFrame(raw_data["code"]["recent_commits"])[["sha", "author", "message"]], use_container_width=True, hide_index=True)

        st.markdown("#### 📦 5. Artefacts & Configuration")
        with st.expander("Fichier de configuration train.yaml", expanded=True):
            st.code(raw_data["artifacts"].get("train_yaml", "Non disponible"), language="yaml")
        with st.expander("Dépendances requirements.txt"):
            st.code(raw_data["artifacts"].get("requirements_txt", "Non disponible"), language="text")

# =============================================================================
# ONGLET 2 : NORMALISATION OPENTELEMETRY
# =============================================================================
with tab_otel:
    st.subheader("🔄 Normalisation Conforme OpenTelemetry (OTLP / W3C)")
    st.caption("Standardisation canonique des métriques, spans hiérarchiques et propagation W3C TraceContext.")

    kpi_o1, kpi_o2, kpi_o3, kpi_o4 = st.columns(4)
    kpi_o1.metric("Format Canonique", "OpenTelemetry OTLP")
    kpi_o2.metric("Protocole Contexte", "W3C TraceContext")
    kpi_o3.metric("Service Observé", "mlservice (prod)")
    kpi_o4.metric("Spans Enregistrés", len(engine.recent_spans))

    st.markdown("---")
    st.markdown("#### 🌐 Arborescence en Cascade des Spans OpenTelemetry")

    traces_list = db.get_recent_otel_spans(limit=15)
    if not traces_list:
        traces_list = engine.recent_spans[-15:]

    if traces_list:
        st.dataframe(pd.DataFrame(traces_list)[["trace_id", "span_id", "name", "service", "duration_ms", "status", "created_at"]],
                     use_container_width=True, hide_index=True)
        with st.expander("🔬 Inspecter la structure JSON d'un Span normalisé OTLP"):
            st.json(traces_list[0])
    else:
        st.info("Aucun span enregistré pour le moment. Lancez une simulation dans l'onglet '3. Règles & Seuils'.")

# =============================================================================
# ONGLET 3 : RÈGLES & SEUILS D'ALERTING
# =============================================================================
with tab_rules:
    st.subheader("📏 Moteur de Règles & Évaluation des Seuils SLA")
    st.caption("Ajustez les métriques collectées pour tester en direct le déclenchement des règles d'observabilité.")

    col_ctrl1, col_ctrl2, col_ctrl3 = st.columns(3)
    with col_ctrl1:
        sim_mem = st.slider("Pic Mémoire Mesuré (MiB)", 0.5, 8.0, 5.0, 0.1, help="Seuil critique : 3.0 MiB")
        st.caption(f"Seuil configuré : `{engine.thresholds['memory_limit_mib']} MiB`")

    with col_ctrl2:
        sim_p95 = st.slider("Latence p95 Observée (ms)", 0.05, 150.0, 112.5, 0.5, help="Seuil critique : +50% baseline")
        st.caption(f"Baseline : `0.16 ms` | Seuil critique : `{round(engine.thresholds['latency_factor_limit'] * 0.16, 2)} ms`")

    with col_ctrl3:
        sim_psi = st.slider("Indice de Dérive des Données (PSI)", 0.00, 1.00, 0.35, 0.01, help="Seuil critique : > 0.20")
        st.caption(f"Seuil de dérive : `{engine.thresholds['psi_drift_limit']}`")

    col_sub1, col_sub2 = st.columns(2)
    with col_sub1:
        sim_imp = st.selectbox("Intégrité des Dépendances (Import Check)", [
            "Normal (Toutes dépendances déclarées)",
            "Erreur : No module named 'scipy' at step import-check"
        ])
    with col_sub2:
        sim_flk = st.slider("Tests Flaky CI (Échecs sur 10 exécutions)", 0, 10, 0)

    w_commits = list(api.world().commits.keys()) if api.world() else []
    sel_sha = st.selectbox("Commit Déployé Associé (Contexte Git VCS)", w_commits[:15] if w_commits else ["ea9076b"])

    if st.button("🚀 Exécuter le Cycle A1 : Collecte ➔ Évaluation ➔ Sorties (AnomalyEvent + EarlyWarning)", type="primary", use_container_width=True):
        m_payload = {
            "peak_mib": sim_mem,
            "p95_ms": sim_p95,
            "base_p95_ms": 0.16,
            "psi": sim_psi
        }
        c_payload = {
            "import_error": sim_imp.split("Erreur : ")[-1] if "Erreur" in sim_imp else None,
            "flaky_fails": sim_flk,
            "flaky_test_name": "test_predict_timeout"
        }
        dep_c = api.world().commits.get(sel_sha) if api.world() else None

        with st.spinner("Exécution du cycle OpenTelemetry et évaluation des seuils…"):
            cycle_res = engine.run_observability_cycle(m_payload, c_payload, deployed_commit=dep_c)
            st.session_state["a1_cycle_result"] = cycle_res

    res_cycle = st.session_state.get("a1_cycle_result")
    if res_cycle:
        st.divider()
        st.success(f"✅ **Cycle A1 Exécuté en {res_cycle['cycle_duration_ms']} ms** | TraceId: `{res_cycle['trace_id']}`")
        k_c1, k_c2 = st.columns(2)
        k_c1.metric("🚨 Sortie 1 : AnomalyEvents (Critiques)", res_cycle["anomalies_count"])
        k_c2.metric("📈 Sortie 2 : EarlyWarnings (Prédictifs)", res_cycle.get("early_warnings_count", 0))

# =============================================================================
# ONGLET 4 : SORTIES (ANOMALYEVENT & EARLYWARNING)
# =============================================================================
with tab_outputs:
    st.subheader("🚨 Sorties du Composant A1 : AnomalyEvent & EarlyWarning")
    st.caption("Conforme au diagramme d'architecture : AnomalyEvent (contexte enrichi) et EarlyWarning (tendances, dérive).")

    sub_out1, sub_out2 = st.tabs(["🚨 Sortie 1 : AnomalyEvent (Contexte Enrichi)", "📈 Sortie 2 : EarlyWarning (Tendances & Dérives)"])

    cycle_data = st.session_state.get("a1_cycle_result")

    with sub_out1:
        st.markdown("### 🔴 AnomalyEvents Générés (Événements Critiques)")
        recent_anoms = db.get_recent_otel_anomalies(limit=10)
        anoms_to_display = cycle_data["anomalies"] if (cycle_data and cycle_data.get("anomalies")) else recent_anoms

        if anoms_to_display:
            for i, a in enumerate(anoms_to_display, start=1):
                with st.expander(f"⚠️ [{a.get('severity', 'ERROR')}] {a.get('rule', 'ANOMALIE')} — {a.get('service', 'mlservice')}", expanded=True):
                    c_i1, c_i2 = st.columns([1, 1])
                    with c_i1:
                        st.markdown(f"**ID Anomalie :** `{a.get('anomaly_id')}`")
                        st.markdown(f"**Type d'Incident :** `{a.get('failure_type')}`")
                        st.markdown(f"**Message d'Alerte :** `{a.get('message')}`")
                        st.markdown(f"**Valeur Observée :** `{a.get('observed_value')} {a.get('unit', '')}` (Seuil : `{a.get('threshold_value')}`)")
                        st.markdown(f"**W3C Traceparent :** `{a.get('w3c_traceparent', '00-' + str(a.get('trace_id')) + '-01')}`")

                    with c_i2:
                        st.markdown("#### 🧠 Contexte Multi-Sources Enrichi")
                        ctx = a.get("context", {})
                        git_c = ctx.get("git_context")
                        if git_c:
                            st.markdown(f"**🔗 Contexte Git VCS :** Commit `{git_c['sha']}` par `{git_c['author']}`")
                            st.caption(f"« {git_c['message']} »")
                            if git_c.get("diff_summary"):
                                st.code(git_c["diff_summary"], language="diff")

                        rag_p = ctx.get("rag_memory_past_incidents", [])
                        if rag_p:
                            st.markdown(f"**🧩 RAG Mémoire (Incidents passés) :** {len(rag_p)} cas rappelés")
                            for p in rag_p:
                                st.caption(f"• Cas #{p.get('incident_id')} : *{p.get('root_cause')}*")

                        rag_k = ctx.get("rag_kb_technical_solutions", [])
                        if rag_k:
                            st.markdown(f"**📚 RAG StackExchange :** {len(rag_k)} solution(s) technique(s)")
                            for k in rag_k:
                                st.caption(f"• [{k.get('category')}] {k.get('question')[:70]}...")

                    st.download_button(
                        f"⬇️ Exporter AnomalyEvent #{i} en JSON OTLP",
                        json.dumps(a, indent=2, ensure_ascii=False),
                        file_name=f"anomaly_{a.get('anomaly_id')}.json",
                        key=f"dl_anom_{i}"
                    )
        else:
            st.info("Aucun AnomalyEvent pour le moment. Déclenchez un cycle dans l'onglet '3. Règles & Seuils'.")

    with sub_out2:
        st.markdown("### 🟡 EarlyWarnings Générés (Tendances, Dérive & Signaux Faibles)")
        recent_warns = db.get_recent_early_warnings(limit=10)
        warns_to_display = cycle_data.get("early_warnings", []) if cycle_data else recent_warns

        if warns_to_display:
            for j, w in enumerate(warns_to_display, start=1):
                with st.expander(f"⚠️ [{w.get('risk_level', 'MEDIUM')}] {w.get('trend_category', 'Tendance')} — {w.get('service', 'mlservice')}", expanded=True):
                    cw1, cw2 = st.columns([1, 1])
                    with cw1:
                        st.markdown(f"**ID Alerte Précoce :** `{w.get('warning_id')}`")
                        st.markdown(f"**Indicateur Précurseur :** {w.get('leading_indicator')}")
                        st.markdown(f"**Niveau de Risque :** `{w.get('risk_level')}`")
                        st.markdown(f"**Métrique Observée :** `{w.get('observed_metric')}` (Seuil limite : `{w.get('threshold_limit')}`)")
                        st.markdown(f"**Facteur de Tendance (Pente) :** `{w.get('trend_slope')}`")

                    with cw2:
                        st.markdown("#### 🛠️ Action Corrective Préventive Recommandée")
                        st.info(f"💡 {w.get('recommended_action', 'Surveiller la charge et réétalonner les seuils.')}")
                        st.caption("Cette alerte précoce permet aux équipes SRE d'agir AVANT que le seuil SLA critique ne soit dépassé.")

                    st.download_button(
                        f"⬇️ Exporter EarlyWarning #{j} en JSON",
                        json.dumps(w, indent=2, ensure_ascii=False),
                        file_name=f"early_warning_{w.get('warning_id')}.json",
                        key=f"dl_warn_{j}"
                    )
        else:
            st.info("Aucun EarlyWarning pour le moment. Testez un PSI entre 0.08 et 0.20 ou une latence modérée dans l'onglet '3. Règles & Seuils'.")

# =============================================================================
# ONGLET 5 : IA DÉTECTEUR & LLM (DIAGNOSTIC CAUSAL)
# =============================================================================
with tab_llm:
    st.subheader("🧠 LLM Détecteur — Corrélation Causale & Analyse de l'Incident")
    st.caption("Raisonnement probabiliste assisté par LLM liant l'anomalie d'observabilité aux commits Git candidats.")

    alerts_data = call(api.list_alerts, limit=500, offset=0) or dict(total=0, items=[])
    labels = {a["alert_id"]: f"{a['alert_id']} — {a['text'][:80]}" for a in alerts_data["items"]}

    col_ia1, col_ia2 = st.columns([2, 1])
    with col_ia1:
        src = st.radio("Origine de l'anomalie à analyser", ["Alerte de la simulation (avec vérité terrain)", "Alerte OpenTelemetry personnalisée"], horizontal=True)
    with col_ia2:
        prompt_strat = st.selectbox("Stratégie de Prompting", list(dso3.PROMPTS.keys()), index=list(dso3.PROMPTS.keys()).index("P4_opentelemetry_observability") if "P4_opentelemetry_observability" in dso3.PROMPTS else 0)
        dso3.CFG["prompt"] = prompt_strat

    alert_id = alert_text = None
    if src.startswith("Alerte de la"):
        if labels:
            alert_id = st.selectbox("Sélectionnez l'alerte à diagnostiquer", list(labels.keys()), format_func=labels.get)
    else:
        alert_text = st.text_area("Description du symptôme / anomalie OpenTelemetry", "OOMKilled: container 'trainer' exceeded 3MiB memory limit (peak 5.0MiB)")

    c_r1, c_r2, c_r3 = st.columns(3)
    use_mem = c_r1.checkbox("🔎 RAG 1 : Incidents passés résolus", True)
    use_kb = c_r2.checkbox("🔎 RAG 2 : Base technique StackExchange", True)
    show_truth = c_r3.checkbox("Vérifier avec la vérité terrain", True)

    if st.button("🚀 Diagnostiquer la cause racine avec le LLM", type="primary", use_container_width=True):
        if offline_mode:
            dso3.BACKEND = "stub"
        with st.spinner("Analyse causale en cours via RAG + LLM…"):
            req = api.DiagnoseIn(alert_id=alert_id, alert_text=alert_text, mode="single", use_memory=use_mem, use_kb=use_kb)
            res = call(api.diagnose, req)
        if res:
            st.session_state["last_diag"] = res

    res = st.session_state.get("last_diag")
    if res:
        icon, advice = ROUTE.get(res["routing_hint"], ("⚪", ""))
        st.divider()
        st.success("🧠 **Diagnostic Causal Validé par le Système IA**")

        st.markdown(f"""
        ### 🔍 Cause Racine Identifiée : Commit `{res['suspect_commit']}`
        **Auteur** : `{res['author']}` | **Message** : *« {res['message']} »*  
        **Explication causale** :  
        > {res['reason']}
        """)

        kpi1, kpi2, kpi3 = st.columns(3)
        kpi1.metric("Score de Certitude Causale", f"{res['suspicion_score']:.0%}")
        kpi2.metric("Aiguillage de Décision", f"{icon} {res['routing_hint'].capitalize()}")
        llm_info = res.get("llm", {})
        backend_str = str(llm_info.get("backend", "local")).upper()
        model_str = llm_info.get("model") or llm_info.get("model_requested") or "Agent1-Engine"
        kpi3.metric("Backend Utilisé", f"{backend_str} ({model_str})")

        with st.expander("📋 Top 3 des Commits Suspects Analysés"):
            show_table(res.get("top3", []), rename={"sha": "Commit SHA", "score": "Probabilité Causale", "message": "Message Git"})

# =============================================================================
# ONGLET 6 : PROMPT ENGINEERING STUDIO
# =============================================================================
with tab_prompt:
    st.subheader("🔬 Prompt Engineering Studio (Spécialisé A1)")
    st.caption("Conception, inspection et benchmark des techniques de prompt engineering : Zero-Shot, Few-Shot Dynamique, CoT et OpenTelemetry.")

    pr_variant = st.radio("Technique de Prompting", ["P0_zero_shot", "P1_role_rules", "P2_fewshot", "P3_chain_of_thought", "P4_opentelemetry_observability"],
                          index=4, horizontal=True)
    sample_alert = st.text_input("Alerte de test pour le Prompt Studio", "OOMKilled: container 'trainer' exceeded 3MiB memory limit (peak 5.0MiB)")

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
    chain_of_thought: Optional[str]
    reasoning: str
    suspects: List[Suspect]
    confidence: float
        """, language="python")

# =============================================================================
# ONGLET 7 : MOTEUR RAG HYBRIDE MULTI-SOURCES
# =============================================================================
with tab_rag:
    st.subheader("🧩 Moteur RAG Hybride Multi-Sources")
    st.caption("Dense (TF-IDF sublinéaire / BGE) + Lexical (BM25) + Fusion RRF sur Incidents résolus et Base technique StackExchange.")

    q_rag = st.text_input("Requête d'erreur ou symptôme à chercher dans le RAG", "Data drift detected: PSI=0.35 on model input features")

    col_k1, col_k2 = st.columns(2)
    top_p = col_k1.slider("Nombre de rappels Incidents passés", 1, 5, 2)
    top_k = col_k2.slider("Nombre de rappels Base StackExchange", 1, 5, 2)

    if st.button("🔎 Interroger le Moteur RAG Hybride", type="primary"):
        with st.spinner("Recherche dense + lexicale + fusion RRF en cours…"):
            res_rag = rag_engine.RAG.query(q_rag, top_past=top_p, top_kb=top_k)
            st.session_state["rag_results"] = res_rag

    res_rag = st.session_state.get("rag_results")
    if res_rag:
        st.divider()
        st.success(f"✅ {res_rag['total_context_items']} éléments pertinents rappelés avec succès.")

        c_src1, c_src2 = st.columns(2)
        with c_src1:
            st.markdown("#### 📚 Base Technique Externe (StackExchange)")
            if res_rag["external_kb"]:
                for hit in res_rag["external_kb"]:
                    it = hit["item"]
                    with st.expander(f"[{it['category']}] {it['question'][:70]}... (Score RRF: {hit['hybrid_score']})"):
                        st.markdown(f"**Signature :** `{it['signature']}`")
                        st.markdown(f"**Explication / Correctif :**\n{it['explanation_and_fix']}")
            else:
                st.caption("Aucune correspondance dans la base technique.")

        with c_src2:
            st.markdown("#### 🛡️ Mémoire des Incidents Passés Résolus")
            if res_rag["past_incidents"]:
                for h in res_rag["past_incidents"]:
                    it = h["item"]
                    with st.expander(f"Incident #{it.get('incident_id', '?')} — {it['alert_text'][:60]} (Score RRF: {h['hybrid_score']})"):
                        st.markdown(f"**Coupable :** `{it['culprit_sha']}` — *{it['culprit_message']}*")
                        st.markdown(f"**Cause Racine :** `{it['root_cause']}`")
            else:
                st.caption("Aucun incident passé correspondant.")

# =============================================================================
# ONGLET 8 : FINE-TUNING LORA HUB (A1)
# =============================================================================
with tab_finetune:
    st.subheader("🎯 Fine-Tuning LoRA / QLoRA Hub (A1 Observabilité)")
    st.caption("Entraînement et adaptation de petits modèles ouverts (Qwen2.5-0.5B / SmolLM2) pour analyser des traces OpenTelemetry.")

    ft_tab1, ft_tab2, ft_tab3 = st.tabs(["📂 Données d'Entraînement", "🚀 Entraînement LoRA", "📊 Benchmark Modèle Affiné vs Base"])

    with ft_tab1:
        st.markdown("#### Export des Jeux d'Instruction (Chat Format JSONL)")
        c_ft1, c_ft2 = st.columns(2)
        with c_ft1:
            target_t = st.selectbox("Tâche d'Affinement", ["a1_observability", "agent1"],
                                    format_func={"a1_observability": "📡 A1 — Détection & Traces OpenTelemetry",
                                                 "agent1": "🎯 Agent 1 — Corrélation Commit ➔ Alerte"}.get)
        with c_ft2:
            split_r = st.slider("Ratio Découpage Entraînement / Validation", 0.5, 0.9, 0.8, 0.05)

        if st.button("📦 Générer les Jeux de Données (train.jsonl & val.jsonl)"):
            with st.spinner("Génération des paires prompt-réponse en cours…"):
                d_info = fine_tune_hub.generate_finetune_datasets(target_agent=target_t, split_ratio=split_r)
            st.success(f"Génération terminée : {d_info['train_count']} exemples d'entraînement · {d_info['val_count']} de validation pour {target_t}.")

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
                    st.info(f"Époque {stat['epoch']}/{epochs} | Perte : {stat['train_loss']} | Validité JSON : {stat['val_json_valid']:.0%}")

            res_ft = fine_tune_hub.run_lora_training_simulation(
                base_model=b_model,
                lora_r=lora_r,
                epochs=int(epochs),
                on_epoch_callback=on_epoch_update
            )
            st.success(f"✅ Entraînement LoRA terminé avec succès (`{res_ft['exp_id']}`) ! Adaptateur validé.")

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
# ONGLET 9 : BASE DE DONNÉES TÉLÉMÉTRIQUE (SQLITE)
# =============================================================================
with tab_db:
    st.subheader("🗄️ Registre Persistant des Données Télémétriques (SQLite)")
    st.caption("Stockage relationnel indexé : otel_spans, otel_anomalies (AnomalyEvents), otel_early_warnings (EarlyWarnings).")

    db_stats = db.get_stats()
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Commits VCS", db_stats.get("commits", 0))
    k2.metric("Alertes Prod", db_stats.get("alerts", 0))
    k3.metric("Incidents Post-Mortems", db_stats.get("incidents", 0))
    k4.metric("Entrées KB StackExchange", db_stats.get("kb_errors", 0))

    st.divider()
    c_tbl1, c_tbl2 = st.columns([1, 2])
    with c_tbl1:
        tbl_choice = st.selectbox("Sélectionner la table télémétrique",
                                  ["otel_spans", "otel_anomalies", "otel_early_warnings", "commits", "alerts", "kb_errors", "llm_cache", "quota_tracker", "finetune_experiments"])
    with c_tbl2:
        search_kw = st.text_input("Recherche instantanée dans la table", "")

    try:
        rows = db.query_table(tbl_choice, limit=100, offset=0, search=search_kw if search_kw else None)
    except Exception as e:
        st.warning(f"Chargement de la table {tbl_choice} : {e}")
        rows = []
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.info("Aucun enregistrement trouvé dans cette table.")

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
