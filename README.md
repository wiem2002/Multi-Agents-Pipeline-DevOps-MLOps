# 🔭 DSO 3 — Studio Dédié : A1 — Observability & Detection

Plateforme MLOps & SRE de référence dédiée au composant **A1 — Observability & Detection** :

```
Données brutes (multi-sources) ──►  [ A1 - Observability & Detection ]  ──► AnomalyEvent (contexte enrichi)
Logs, métriques, traces,             Collecte · normalisation · détection    │
événements, artefacts, code,         • OpenTelemetry                         ▼
pipelines, contexte métier...        • règles, seuils                 EarlyWarning (tendances, dérive)
                                     • anomalies · enrichissement
```

### 🌟 Fonctionnalités Clés :
- 📥 **Données Brutes Multi-Sources** : Ingestion unifiée de 8 sources réelles (Logs, Métriques, Traces OpenTelemetry, Événements de déploiement, Artefacts de modèle, Code Git & Diffs, Pipelines CI/CD GitHub Actions, Contexte métier & SLAs).
- 🔄 **Normalisation OpenTelemetry (OTLP)** : Implémentation officielle du SDK OpenTelemetry (Python 1.45.1) avec propagation du contexte standard W3C `traceparent` (`00-{trace_id}-{span_id}-01`).
- 📏 **Moteur de Règles & Seuils d'Alerting** : Évaluation dynamique des seuils SLA (Mémoire OOM 3.0 MiB, Dérive de données PSI > 0.20, Dégradation de latence p95, Intégrité des dépendances, Stabilité CI).
- 🚨 **Sortie 1 : `AnomalyEvent` (Contexte Enrichi)** : Génération d'événements d'anomalies critiques enrichis automatiquement avec le commit Git responsable, le diff réel, les incidents passés résolus (RAG Mémoire) et la base technique StackExchange (RAG Externe).
- 📈 **Sortie 2 : `EarlyWarning` (Tendances & Dérive)** : Détection prédictive des signaux faibles (dérive PSI progressive, tendance de latence croissante, saturation mémoire progressive) avec recommandations d'actions préventives.
- 🧠 **IA Détecteur & LLM Studio (A1)** : Analyse des traces OpenTelemetry et diagnostic causal assisté par LLM (P4 OTel CoT) avec validation Pydantic stricte.
- 🗄️ **Base de Données Télémétrique Unifiée SQLite** (`dso3.db`) : Persistance des traces OTel (`otel_spans`), anomalies critiques (`otel_anomalies`) et alertes précoces (`otel_early_warnings`).

---

## 🚀 Démarrage Rapide

### Interface Streamlit Dédiée A1
Double-cliquez sur `start_streamlit.bat` (ou dans le terminal) :
```bash
.\start_streamlit.bat
```
L'interface s'ouvre à l'adresse **http://localhost:8501**.

### Option 2 : API FastAPI Back-End
Dans `dso3_final` :
```bash
cd dso3_final
.\start_api.bat
```
Documentation Swagger interactive : **http://127.0.0.1:8000/docs**.

### Option 3 : Évaluation en Ligne de Commande
```bash
cd dso3_final
python agent2.py --eval --n 5
```

---

## 📂 Architecture des Fichiers

| Fichier | Rôle |
|---|---|
| `dso3_final/app_streamlit.py` | Interface Streamlit complète à 9 onglets (Détection, Correction, Immunité, DB, RAG, Prompts, LoRA, Évaluation, Quota). |
| `dso3_final/agent3.py` | Agent 3 d'immunité CI/CD, post-mortem SRE blameless et déploiement progressif Canary. |
| `dso3_final/agent2.py` | Agent 2 de correction vérifiée en bac à sable (revert + patch chirurgical + `monitor.py` replay). |
| `dso3_final/dso3.py` | Cœur algorithmique de l'Agent 1 (corrélation commit -> alerte, ablations et statistiques). |
| `dso3_final/db.py` | Gestionnaire de la base SQLite (`dso3.db`), synchronisation JSONL, historique, quota tracker, post-mortems et tests d'immunité. |
| `dso3_final/monitor.py` | Contrôles réels d'observabilité (import, latence p95, dérive PSI, mémoire OOM, tests flaky). |
| `dso3_final/finetune_colab.ipynb` | Notebook Jupyter prêt pour Google Colab avec GPU T4 gratuit. |
