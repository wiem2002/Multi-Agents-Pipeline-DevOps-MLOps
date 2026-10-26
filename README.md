# Multi-Agents Pipeline DevOps / MLOps

Plateforme collaborative multi-agents pour l'optimisation, la résilience, le diagnostic et le déploiement continu des pipelines DevOps/MLOps avec Human-in-the-Loop (HITL).

---

## 🏛️ Architecture du Projet

```text
Multi-Agents-Pipeline-DevOps-MLOps/
│
├── Backend/
│   └── Agents/
│       ├── Agent-A2-Diagnosis-RCA/           ← Agent A2 : Diagnostic & Cause Racine (Port 8601)
│       │   ├── agents/
│       │   ├── agentkit/
│       │   ├── api_a2.py
│       │   ├── platform_agents.py
│       │   ├── requirements.txt
│       │   ├── requirements-api.txt
│       │   ├── lancer_a2.ps1 / .sh
│       │   └── .env.example
│       │
│       ├── Agent-A6-Reliability-Drift/       ← Agent A6 : Fiabilité & Dérive SLO (Port 8600)
│       │   ├── agents/
│       │   ├── agentkit/
│       │   ├── api_a6.py
│       │   ├── platform_agents.py
│       │   ├── requirements.txt
│       │   ├── requirements-api.txt
│       │   ├── lancer_a6.ps1 / .sh
│       │   └── .env.example
│       │
│       └── Agent-CI-CD-Efficiency-FinOps/     ← Agent A7 : FinOps & Efficience CI/CD (Port 8602)
│           ├── modules/ (M1 à M7)
│           ├── ingestion/
│           ├── api_a7.py
│           ├── agent.py
│           ├── schemas.py
│           ├── requirements-data.txt
│           ├── lancer_a7.ps1 / .sh
│           └── .env.example
│
├── frontend/                                 ← Interface Web React / Vite / Tailwind
│   ├── src/
│   │   ├── pages/
│   │   │   ├── Dashboard.tsx                 ← Workflow Orchestré + Ingestion Git/Zip + Board HITL
│   │   │   ├── Collaboration.tsx             ← Topologie Multi-Agents A2-A6-A7-Orchestrateur
│   │   │   ├── a7/                           ← Pages A7 (Optimizer, Proposals, FinOps M1-M7)
│   │   │   ├── a2/ & a6/                     ← Pages A2 et A6
│   │   ├── lib/api.ts                        ← Découverte et clients API (8600, 8601, 8602)
│   ├── package.json
│   └── dist/                                 ← Frontend pré-compilé
│
├── start_all.ps1 / start_all.sh              ← Lance toute la plateforme en 1 clic
├── installer.ps1 / installer.sh              ← Installe les dépendances Python & Node
├── configurer_connexion.py                   ← Outil de configuration réseau multi-postes
├── .gitignore                                ← Règles d'exclusion Git
└── README.md
```

---

## ⚡ Démarrage Rapide

### 1. Première installation (une seule fois)
```powershell
# Sous Windows PowerShell :
.\installer.ps1

# Sous Linux / macOS :
./installer.sh
```

### 2. Lancer toute la plateforme
```powershell
# Sous Windows :
.\start_all.ps1

# Sous Linux / macOS :
./start_all.sh
```

L'application démarre automatiquement :
- **A6 (Reliability & Drift) :** `http://127.0.0.1:8600`
- **A2 (Diagnosis & RCA) :** `http://127.0.0.1:8601`
- **A7 (CI/CD Efficiency & FinOps) :** `http://127.0.0.1:8602`
- **Tableau de bord Web :** `http://localhost:8600` (ou `http://localhost:5173` avec `.\start_all.ps1 -Dev`)

---

## 🔄 Workflow Automatisé et Validation HITL

1. Accédez au **Tableau de bord** (`/`).
2. Saisissez une URL GitHub (ex. `https://github.com/techiescamp/mlops-for-devops`) ou déposez une archive ZIP.
3. Cliquez sur **« 🚀 Démarrer le Workflow Orchestré »**.
4. Le **Process Board** exécute la chaîne multi-agents :
   - Ingestion & Scan du dépôt
   - Évaluation SLO (A6)
   - Diagnostic RCA (A2)
   - Optimisation FinOps M1-M7 (A7)
   - Policy Gate / Approbation HITL
5. Cliquez sur **« ✅ Accepter (HITL) & Déployer vers le Stage Final »** pour valider et déployer.

---

## 🤝 Intégration d'un Nouvel Agent

Pour ajouter un nouvel agent (ex: `Agent-A3-Security` ou `Agent-A4-Deploy`) :
1. Créez le dossier `Backend/Agents/Agent-AX-<Nom>/`.
2. Implémentez votre API FastAPI avec un endpoint `/health`, `/request` et `/api/card`.
3. Ajoutez votre port dans `configurer_connexion.py` et le démarrage dans `start_all.ps1`.
4. Ajoutez la liaison sur `src/lib/api.ts` et votre page de supervision dans le frontend.
