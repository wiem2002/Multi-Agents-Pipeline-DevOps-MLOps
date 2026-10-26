# Multi-Agents Pipeline DevOps / MLOps (AgentDeploy v2.0)

Plateforme collaborative multi-agents pour l'observabilité, la résilience, le diagnostic, l'optimisation FinOps et le déploiement continu des pipelines DevOps/MLOps avec Human-in-the-Loop (HITL).

---

## 🏛️ Architecture Multi-Agents Globale (v2.0)

```text
Sources & Outils (Logs, Métriques, Traces OpenTelemetry, CI/CD, Git...)
       │
       ▼
[ A1 - Observability & Detection ] (Port 8603)
       │
       ├──► EarlyWarning (tendances, dérive) ────────► [ A6 - Reliability & Drift ] (Port 8600)
       │                                                         │ (SLO & drift)
       ▼                                                         ▼
[ AnomalyEvent (contexte enrichi) ] ──────────────► [ Orchestrateur Central ]
                                                                 │
       ┌────────────────────────┬────────────────────────────────┤
       ▼                        ▼                                ▼
[ A2 - Diagnosis & RCA ]  [ A7 - CI/CD & FinOps ]        [ Policy / HITL Gate ]
(Port 8601)               (Port 8602)                    (Validation humaine)
Root cause & RAG          Optimisation M1-M7 & Coûts            │
                                                                 ▼
                                                         [ A5 - Déploiement ]
```

### 📂 Arborescence du Projet

```text
Multi-Agents-Pipeline-DevOps-MLOps/
│
├── Backend/
│   └── Agents/
│       ├── Agent-A1-Observability and detection/ ← Agent A1 : Observabilité & Détection (Port 8603)
│       │   ├── api_a1.py                         ← API FastAPI A1 (Routes A2A & Front-end)
│       │   ├── agent1_observability_detection.py ← Cœur algorithmique détection & corrélation
│       │   ├── agent1_observability_detection.db ← Base SQLite (traces, anomalies, alertes)
│       │   ├── otel_observability.py             ← SDK OpenTelemetry, W3C TraceContext, seuils SLA
│       │   ├── rag_engine.py                     ← Moteur RAG hybride multi-sources
│       │   ├── prompt_engine.py                  ← Prompt engineering (CoT, few-shot dynamique)
│       │   ├── fine_tune_hub.py                  ← Hub de Fine-tuning LoRA
│       │   ├── db.py                             ← Gestionnaire SQLite 11 tables
│       │   ├── requirements-api.txt
│       │   ├── lancer_a1.ps1 / .sh
│       │   └── .env.example
│       │
│       ├── Agent-A6-Reliability-Drift/           ← Agent A6 : Fiabilité & Dérive SLO (Port 8600)
│       │   ├── agents/ (sentinel)
│       │   ├── agentkit/
│       │   ├── api_a6.py
│       │   ├── lancer_a6.ps1 / .sh
│       │   └── .env.example
│       │
│       ├── Agent-A2-Diagnosis-RCA/               ← Agent A2 : Diagnostic & Cause Racine (Port 8601)
│       │   ├── agents/ (diagnostic)
│       │   ├── agentkit/
│       │   ├── api_a2.py
│       │   ├── lancer_a2.ps1 / .sh
│       │   └── .env.example
│       │
│       └── Agent-CI-CD-Efficiency-FinOps/        ← Agent A7 : FinOps & Efficience CI/CD (Port 8602)
│           ├── modules/ (M1 à M7)
│           ├── ingestion/
│           ├── api_a7.py                         ← API A7 & Orchestrateur central
│           ├── agent.py
│           ├── schemas.py
│           ├── lancer_a7.ps1 / .sh
│           └── .env.example
│
├── frontend/                                     ← Interface Web React / Vite / Tailwind
│   ├── src/
│   │   ├── pages/
│   │   │   ├── Dashboard.tsx                     ← Workflow Orchestré + Ingestion Git/Zip + Input Télémétrie A1 + HITL
│   │   │   ├── Collaboration.tsx                 ← Topologie Multi-Agents A1-A6-A2-A7-Orchestrateur & Probes A2A
│   │   │   ├── a1/                               ← Pages A1 (Observability, Anomalies, Sources)
│   │   │   ├── a6/                               ← Pages A6 (Services, SLO, Cascade, History)
│   │   │   ├── a2/                               ← Pages A2 (Incidents, Review HITL)
│   │   │   └── a7/                               ← Pages A7 (Optimizer M1-M7, Proposals, FinOps)
│   │   ├── lib/api.ts                            ← Registre dynamique des agents & découverte des pairs
│   ├── package.json
│   └── dist/                                     ← Frontend pré-compilé prêt à l'emploi
│
├── start_all.ps1 / start_all.sh                  ← Lance les 4 agents et le frontend en 1 clic
├── installer.ps1 / installer.sh                  ← Installe toutes les dépendances Python & Node
├── configurer_connexion.py                       ← Configuration réseau multi-agents (local ou LAN)
├── .gitignore
└── README.md
```

---

## ⚡ Démarrage Rapide

### 1. Première installation (une seule fois)
```powershell
# Sous Windows (au choix) :
.\installer.bat
# ou en PowerShell : powershell -ExecutionPolicy Bypass -File .\installer.ps1

# Sous Linux / macOS :
./installer.sh
```

### 2. Configurer les liaisons locales entre agents
```powershell
python configurer_connexion.py --local
```

### 3. Lancer toute la plateforme
```powershell
# Sous Windows (au choix) :
.\start_all.bat
# ou en PowerShell : powershell -ExecutionPolicy Bypass -File .\start_all.ps1

# Sous Linux / macOS :
./start_all.sh
```

L'application démarre automatiquement les 4 agents et l'interface :
- **Agent A1 (Observability & Detection) :** `http://127.0.0.1:8603` (Docs : `/docs`)
- **Agent A6 (Reliability & Drift) :** `http://127.0.0.1:8600` (Docs : `/docs`)
- **Agent A2 (Diagnosis & RCA) :** `http://127.0.0.1:8601` (Docs : `/docs`)
- **Agent A7 (CI/CD Efficiency & FinOps) :** `http://127.0.0.1:8602` (Docs : `/docs`)
- **Tableau de bord Web unifié :** `http://localhost:8600` (ou `http://localhost:5173` avec `.\start_all.ps1 -Dev`)

---

## 🔄 Workflow Automatisé de Bout en Bout

1. Accédez au **Tableau de bord** (`/`).
2. **Fournir les entrées initiales du workflow :**
   - **Code Source :** saisissez une URL GitHub, déposez une archive ZIP, ou sélectionnez un projet type.
   - **Signal d'Observabilité A1 :** choisissez un scénario télémétrique (Dérive PSI MLOps, Pic Mémoire OOM, Régression Latence, Flaky CI, ou Nominale) et ajustez les métriques observées.
3. Cliquez sur **« 🚀 Démarrer le Workflow Orchestré »**.
4. Le **Process Board** exécute la chaîne multi-agents :
   - **Étape 1 : A1 Observabilité & Détection** : évaluation des règles OTel, émission de l'`AnomalyEvent` enrichi vers l'Orchestrateur et transmission directe de l'`EarlyWarning` vers A6 via le protocole A2A.
   - **Étape 2 : A6 Fiabilité & SLO** : intégration des alertes de dérive, calcul du budget d'erreur et prévision de latence.
   - **Étape 3 : A2 Diagnostic Préventif** : corrélation RAG avec les incidents historiques et identification des causes racines.
   - **Étape 4 : A7 Optimisation CI/CD (M1-M7)** : prédiction de durée, dimensionnement des runners, cache et économies FinOps/carbone.
   - **Étape 5 : Portail Policy & HITL Gate** : revue humaine des propositions sensibles.
   - **Étape 6 : A5 Déploiement & Clôture** : application finale des patchs validés.
5. Cliquez sur **« ✅ Accepter (HITL) & Déployer vers le Stage Final »** pour valider l'étape de contrôle.
