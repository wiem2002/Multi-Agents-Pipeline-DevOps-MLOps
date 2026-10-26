# 📘 Guide d'Exécution Complet — AgentDeploy v2.0 Multi-Agents

Ce guide explique pas-à-pas le fonctionnement, le démarrage, l'interaction inter-agents (A2A) et l'exécution du workflow automatisé avec l'intégration du nouvel **Agent A1 (Observability & Detection)**.

---

## 📑 Sommaire
1. [Vue d'Ensemble & Rôles des Agents](#1-vue-densemble--rôles-des-agents)
2. [Architecture des Flux & Protocole A2A](#2-architecture-des-flux--protocole-a2a)
3. [Prérequis & Installation](#3-prérequis--installation)
4. [Démarrage de la Plateforme](#4-démarrage-de-la-plateforme)
5. [Guide d'Utilisation du Workflow Orchestré](#5-guide-dutilisation-du-workflow-orchestré)
6. [Supervision & Pages Dédiées](#6-supervision--pages-dédiées)
7. [Vérification & Tests des Agents](#7-vérification--tests-des-agents)

---

## 1. Vue d'Ensemble & Rôles des Agents

Dans l'architecture AgentDeploy v2.0, chaque composant est un agent spécialisé autonome :

| Agent | Rôle Principal | Port HTTP | Entrées Clés | Sorties Clés |
|---|---|---|---|---|
| **A1 — Observability & Detection** | Collecte OpenTelemetry, évaluation des règles/seuils, détection d'anomalies | **8603** | 8 sources brutes (Logs, Métriques, Traces, Git, CI/CD, etc.) | `AnomalyEvent` (Orchestrateur) & `EarlyWarning` (A6) |
| **A6 — Reliability & Drift** | Suivi du drift statistique (PSI), prévision de latence OLS/LSTM, budget d'erreur SLO, analyse de cascade | **8600** | Télémétrie de services, `EarlyWarning` de A1 | Rapports de santé, alertes de dérive, SLO |
| **A2 — Diagnosis & RCA** | Corrélation causale, RAG sur incidents historiques, analyse de stacktraces | **8601** | Alertes, métriques de panne, contexte Git | `DiagnosisReport`, identification des causes racines |
| **A7 — CI/CD Efficiency & FinOps** | Optimisation des durées de build (M1), dimensionnement runners (M2), tests (M3), Docker (M4), cache (M5), carbone (M6), autoscaling (M7) | **8602** | Workflows GitHub Actions, Dockerfile, historique d'exécutions | `OptimizationProposal`, arbitrages coûts/durée |
| **Orchestrateur Central** | Routage intelligent, synchronisation des agents, mémoire de contexte, gestion du workflow de bout en bout | **8602** (co-hébergé avec A7) | Événements des agents A1, A6, A2, A7 | Pilotage du Process Board et de la porte HITL |
| **Policy / HITL Gate** | Validation humaine obligatoire pour les propositions d'optimisation à fort impact | **Interface Web** | Propositions FinOps / patchs | Approbation ou rejet par l'ingénieur |

---

## 2. Architecture des Flux & Protocole A2A

La communication entre les agents repose sur le standard **A2A (Agent-to-Agent)** via HTTP JSON :

```
                        ┌────────────────────────────────────────────────────────┐
                        │             Sources & Outils (Multi-sources)          │
                        │  Logs · Métriques · Traces OTel · Git · CI/CD · SLAs  │
                        └───────────────────────────┬────────────────────────────┘
                                                    │
                                                    ▼
                                  ┌───────────────────────────────────┐
                                  │ A1 - Observability & Detection    │
                                  │ (Port 8603)                       │
                                  └─────────┬───────────────┬─────────┘
                                            │               │
                   EarlyWarning (A2A direct)│               │ AnomalyEvent (contexte enrichi)
                                            ▼               ▼
                       ┌─────────────────────────┐    ┌─────────────────────────┐
                       │ A6 - Reliability & Drift│    │  Orchestrateur Central  │
                       │ (Port 8600)             │    │  (Port 8602)            │
                       └────────────┬────────────┘    └─────────────┬───────────┘
                                    │                               │
                                    │ Évaluation SLO                │ Coordination
                                    ▼                               ▼
                       ┌─────────────────────────┐    ┌─────────────────────────┐
                       │ A2 - Diagnosis & RCA    │    │ A7 - CI/CD & FinOps     │
                       │ (Port 8601)             │    │ (Port 8602)             │
                       └─────────────────────────┘    └─────────────┬───────────┘
                                                                    │
                                                                    ▼
                                                      ┌─────────────────────────┐
                                                      │  Portail Policy & HITL  │
                                                      │  (Validation humaine)   │
                                                      └─────────────┬───────────┘
                                                                    │
                                                                    ▼
                                                      ┌─────────────────────────┐
                                                      │  A5 - Déploiement Final │
                                                      └─────────────────────────┘
```

### Contrats A2A implémentés :
- **A1 ──► Orchestrateur :** `POST /request` avec `intent: "detect_and_enrich"` ou `intent: "anomaly_event"` : transmet l'`AnomalyEvent` normalisé avec l'identifiant de trace W3C (`w3c_traceparent`), le commit Git responsable, le diff réel et les solutions RAG associées.
- **A1 ──► A6 :** `POST /request` avec `intent: "early_warning"` : transmet directement à l'Agent A6 les tendances faibles de dérive (PSI entre 0.08 et 0.20), de dégradation progressive de latence ou de saturation mémoire avant la rupture du SLO.
- **Orchestrateur ──► A6 :** `POST /request` avec `intent: "drift"` : consulte l'état des services et le budget d'erreur.
- **Orchestrateur ──► A2 :** `POST /request` avec `intent: "service_status"` : vérifie s'il existe des incidents bloquants identifiés.
- **Orchestrateur ──► A7 :** `POST /request` avec `intent: "optimization_proposal"` : génère les modules FinOps M1 à M7.

---

## 3. Prérequis & Installation

### Prérequis
- **Python :** 3.10 ou supérieur (testé et validé sous Python 3.13)
- **Node.js :** v18 ou supérieur (testé sous v24)
- **Système d'exploitation :** Windows (PowerShell) ou Linux/macOS (Bash)

### Installation en une commande
Ouvrez un terminal dans le répertoire racine du projet et lancez :

```powershell
# Sous Windows PowerShell :
.\installer.ps1

# Sous Linux / macOS :
./installer.sh
```

Cette commande installe automatiquement les dépendances de chaque agent :
- Dépendances scientifiques et ML : `numpy`, `pandas`, `scikit-learn`, `scipy`, `statsmodels`, `networkx`
- Dépendances réseau & API : `fastapi`, `uvicorn`, `httpx`, `pydantic`
- Dépendances télémétriques : `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-semantic-conventions`
- Dépendances CI/CD & FinOps : `pyyaml`, `ruamel.yaml`, `lightgbm`, `joblib`
- Dépendances frontend : packages npm (`react`, `react-router-dom`, `lucide-react`, `tailwindcss`, `vite`)

---

## 4. Démarrage de la Plateforme

### Option A : Lancement automatisé en 1 clic (Recommandé)

Sous Windows, deux méthodes directes sont possibles :

```cmd
# Méthode 1 (Sans blocage PowerShell - Recommandé) :
.\start_all.bat
```

```powershell
# Méthode 2 (PowerShell direct avec Bypass) :
powershell -ExecutionPolicy Bypass -File .\start_all.ps1

# Ou autoriser la session en cours :
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\start_all.ps1
```

```bash
# Sous Linux / macOS :
./start_all.sh
```

Ce script démarre simultanément :
1. **Agent A6 (Reliability) :** `http://127.0.0.1:8600`
2. **Agent A2 (Diagnosis) :** `http://127.0.0.1:8601`
3. **Agent A7 (CI/CD FinOps) :** `http://127.0.0.1:8602`
4. **Agent A1 (Observability) :** `http://127.0.0.1:8603`
5. **Tableau de bord unifié :** ouvre automatiquement `http://localhost:8600`

> **Note mode développeur frontend :** Pour lancer le serveur de développement Vite avec hot-reload :
> `.\start_all.ps1 -Dev` (accessible sur `http://localhost:5173`).

---

### Option B : Lancement individuel de chaque agent

Si vous préférez exécuter chaque agent dans une fenêtre distincte :

```powershell
# Fenêtre 1 — Agent A1 (Observability & Detection)
cd "Backend\Agents\Agent-A1-Observability and detection"
.\lancer_a1.ps1

# Fenêtre 2 — Agent A6 (Reliability & Drift)
cd "Backend\Agents\Agent-A6-Reliability-Drift"
.\lancer_a6.ps1

# Fenêtre 3 — Agent A2 (Diagnosis & RCA)
cd "Backend\Agents\Agent-A2-Diagnosis-RCA"
.\lancer_a2.ps1

# Fenêtre 4 — Agent A7 (CI/CD Efficiency & FinOps)
cd "Backend\Agents\Agent-CI-CD-Efficiency-FinOps"
.\lancer_a7.ps1
```

---

## 5. Guide d'Utilisation du Workflow Orchestré

Le workflow automatisé s'exécute directement depuis la page d'accueil du **Tableau de bord** (`http://localhost:8600` ou `http://localhost:5173`) :

### Étape 1 : Fournir les entrées initiales du workflow
Dans le panneau supérieur **« Orchestrateur Central · Workflow Automatisé de Déploiement »** :

1. **Source de code (Partie A) :**
   - **Mode Git :** saisissez l'URL d'un dépôt GitHub public (ex : `https://github.com/techiescamp/mlops-for-devops`) et cliquez sur *« Cloner & Scanner »*.
   - **Mode ZIP :** déposez une archive de code `.zip`.
   - **Mode Presets :** cliquez sur un projet modèle pré-configuré (ex : `agentdeploy/core-service`).

2. **Signal Initial d'Observabilité A1 (Partie B) :**
   - Sélectionnez un scénario télémétrique selon la situation à simuler :
     - 🚀 **Dérive PSI (MLOps) :** PSI = 0.24 (seuil = 0.20) ➔ déclenche une alerte de dérive et un EarlyWarning vers A6.
     - ⚡ **Pic Mémoire OOM :** 3.5 MiB (seuil = 3.0 MiB) ➔ déclenche une anomalie critique OOMKilled.
     - ⏱️ **Régression de Latence :** p95 à 0.48 ms (+80%) ➔ déclenche une anomalie de non-respect du SLA de latence.
     - 🛡️ **Tests Flaky CI :** 2 échecs sur 10 ➔ déclenche une anomalie d'instabilité de test pytest.
     - ✅ **Télémétrie Nominale :** p95 = 0.16 ms, PSI = 0.04 ➔ état nominal sain.
   - Les curseurs numériques permettent d'ajuster précisément les valeurs si souhaité.

### Étape 2 : Lancer l'exécution
Cliquez sur le bouton **« 🚀 Démarrer le Workflow Orchestré »**.

Le Process Board affiche en temps réel l'avancement des 6 étapes :
1. **1. Ingestion & Analyse A1 Observabilité :**
   - A1 analyse les flux OpenTelemetry et évalue les règles/seuils.
   - Un identifiant de trace W3C (`#trace_id`) est créé.
   - Si une anomalie ou dérive est détectée, A1 génère l'`AnomalyEvent` pour l'Orchestrateur et transmet l'`EarlyWarning` à A6 via A2A.
2. **2. Fiabilité & SLO (A6) :**
   - A6 consulte la dérive statistique des modèles et le budget d'erreur restant.
3. **3. Diagnostic Préventif (A2) :**
   - A2 effectue un contrôle RAG sur les incidents historiques pour détecter d'éventuelles régressions connues.
4. **4. Optimisation CI/CD (A7) :**
   - Les modules M1 à M7 s'exécutent (prédiction de durée, dimensionnement des runners, cache, optimisation Docker, calcul carbone).
5. **5. Portail Policy & HITL Gate :**
   - Si des propositions ont un impact financier ou technique significatif (ex : changement de type de runner), le workflow s'arrête en attente de décision humaine.
6. **6. Validation & Déploiement :**
   - Cliquez sur **« ✅ Accepter (HITL) & Déployer vers le Stage Final »**.
   - Le workflow se termine avec succès et applique les optimisations validées.

---

## 6. Supervision & Pages Dédiées

La barre de navigation latérale donne accès à toutes les vues spécialisées :

- **Tableau de bord (`/`) :** vue globale de la plateforme, statut temps réel des 4 agents, suivi de la latence p95, santé des microservices et lanceur de workflow.
- **Collaboration Multi-Agents (`/collab`) :** diagramme topologique interactif montrant les connexions A2A, les temps de réponse de chaque agent, le journal des échanges et des sondes de test directes.
- **Observabilité · A1 :**
  - **Métriques & OTel (`/a1/observability`) :** visualiseur des traces/spans OpenTelemetry OTLP en direct, état des seuils SLA et injecteur de scénarios télémétriques.
  - **Anomalies & Alertes (`/a1/anomalies`) :** liste des `AnomalyEvent`s avec contexte enrichi déployable (commit Git, diff, RAG) et liste des `EarlyWarning`s de dérive.
  - **Sources Brutes (`/a1/sources`) :** explorateur des 8 flux d'ingestion bruts (Logs, Métriques, Traces, Déploiements, Artefacts, Code, Pipelines, SLAs).
- **Fiabilité · A6 (`/a6/services`) :** surveillance des SLOs, dérive PSI, budget d'erreur, simulation de cascade de pannes et requêtes en langage naturel.
- **Diagnostic · A2 (`/a2/incidents`) :** revue des incidents, diagnostics RAG et post-mortems assistés par IA.
- **CI/CD & FinOps · A7 (`/a7/optimizer`) :** analyseur complet M1 à M7, calcul des économies mensuelles FinOps et propositions en attente.

---

## 7. Vérification & Tests des Agents

### Test de santé (Health check)
Vous pouvez tester chaque agent depuis n'importe quel navigateur ou terminal :

```bash
# Vérifier A1
curl http://127.0.0.1:8603/health

# Vérifier A6
curl http://127.0.0.1:8600/health

# Vérifier A2
curl http://127.0.0.1:8601/health

# Vérifier A7
curl http://127.0.0.1:8602/health
```

Chaque agent renvoie son identifiant, son statut `"ok"` et ses capacités.

### Test de la liaison réseau locale
```powershell
python configurer_connexion.py --check
```

Cette commande teste instantanément la connectivité croisée entre tous les agents et affiche leur disponibilité.

---

## 8. Dépannage Fréquent & Résolution Rapide

### ❓ Problème : `http://localhost:8600` affiche `{"detail":"Not Found"}`
- **Cause :** L'Agent A6 a été démarré avant la compilation du frontend, ou le bundle `frontend/dist` n'était pas encore généré au moment où le serveur Python a démarré.
- **Solution en 2 étapes :**
  1. Générer le bundle frontend si ce n'est pas déjà fait :
     ```powershell
     cd frontend
     npm run build
     cd ..
     ```
  2. Relancer la plateforme via :
     ```powershell
     .\start_all.ps1
     ```
  *(Alternative en mode développeur avec rechargement à chaud : `.\start_all.ps1 -Dev`, accessible sur `http://localhost:5173`)*.

### ❓ Problème : Un port est déjà occupé (8600, 8601, 8602, 8603)
- Fermez les anciennes fenêtres PowerShell d'agents ouvertes ou exécutez sous PowerShell :
  ```powershell
  Stop-Process -Name "python" -Force
  ```
  puis relancez `.\start_all.ps1`.

