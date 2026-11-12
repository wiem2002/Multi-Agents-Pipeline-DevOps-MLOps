# AgentDeploy v2.0: Autonomous Multi-Agent Orchestration for Resilient MLOps & DevOps

[![Architecture](https://img.shields.io/badge/Architecture-Multi--Agent_StateGraph-blue.svg)](./AgentDeploy_Technical_Report.pdf)
[![Python](https://img.shields.io/badge/Python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-Proprietary-red.svg)]()
[![Documentation](https://img.shields.io/badge/Technical_Report-22_Pages_PDF-green.svg)](./AgentDeploy_Technical_Report.pdf)

**AgentDeploy v2.0** is an enterprise-grade autonomous multi-agent platform designed to monitor, diagnose, patch, optimize, and safely recover cloud-native and machine learning deployments. It bridges the gap between AI-driven operational assistance and mission-critical production safety through deterministic execution algorithms, strongly typed Agent-to-Agent (A2A) data contracts, and mandatory **Human-in-the-Loop (HITL)** policy gating.

---

## 📑 Technical Deliverables

1. **Comprehensive Technical Report (PDF):** [`AgentDeploy_Technical_Report.pdf`](./AgentDeploy_Technical_Report.pdf) (22 pages, publication-grade academic and technical document covering problem statement, state of the art, global architecture, detailed specifications for all 6 agents, LangGraph orchestration, empirical ablation benchmarks, statistical confidence intervals, and limitations).
2. **Dedicated Individual Agent Technical Reports (PDF):**
   - [`Report_Observability_and_Detection_Agent.pdf`](./Report_Observability_and_Detection_Agent.pdf): Telemetry normalization, 24h Git correlation, 3σ anomaly gating, and dense neural context retrieval.
   - [`Report_Diagnosis_and_Root_Cause_Analysis_Agent.pdf`](./Report_Diagnosis_and_Root_Cause_Analysis_Agent.pdf): Drain3 log clustering, Bayesian evidence scoring, A2A drift probing, and episodic ChromaDB memory.
   - [`Report_Automated_Code_Repair_Agent.pdf`](./Report_Automated_Code_Repair_Agent.pdf): AST triage, Qwen2.5-Coder QLoRA minimal diff generation, Pytest sandbox, and reflection loops.
   - [`Report_Execution_and_Safe_Recovery_Agent.pdf`](./Report_Execution_and_Safe_Recovery_Agent.pdf): 100% deterministic execution (zero-LLM invariant), Saga compensations, canary evaluation, and HMAC receipts.
   - [`Report_Reliability_and_Drift_Assessment_Agent.pdf`](./Report_Reliability_and_Drift_Assessment_Agent.pdf): PSI, 1st Wasserstein distance, Poisson recurrence, cascade DAGs, and `POL-DEPLOY-GATE`.
   - [`Report_CICD_Efficiency_and_FinOps_Optimizer_Agent.pdf`](./Report_CICD_Efficiency_and_FinOps_Optimizer_Agent.pdf): Modules M1-M7, LightGBM pinball loss, Amdahl scaling, TIA AST pruning, NESO UK carbon, and Erlang C.
3. **Dedicated Orchestration & Communication Protocol Technical Report (PDF):**
   - [`Report_LangGraph_Orchestration_and_Communication_Protocols.pdf`](./Report_LangGraph_Orchestration_and_Communication_Protocols.pdf): LangGraph StateGraph, FlowState schema, SQLite checkpointer, native `interrupt()` HITL gate, A2A REST contracts, and forensic trace of `INC-042`.
4. **Complete Source Code Repository:** Fully modularized codebase with reproducible benchmark scripts, FastAPI services, LangGraph StateGraph engine, and React/TypeScript web dashboard.

---

## 🏛️ System Architecture

AgentDeploy v2.0 orchestrates **six specialized autonomous agents** coordinated by a central **LangGraph StateGraph**:

```
[ Sources: OTel / Git / K8s / CI Logs ]
                     │
                     ▼
  [ Observability & Anomaly Detection Agent ] (Port 8603)
                     │ AnomalyEvent
                     ▼
  [ Diagnosis & Root Cause Analysis Agent ] (Port 8601) ── (A2A: intent="drift") ──► [ Reliability & Drift Assessment Agent ] (Port 8600)
                     │ DiagnosisReport                                                 (PSI, Wasserstein, ROC-AUC, Poisson)
                     ▼
  [ Automated Code Repair Agent ] (Port 8605)
                     │ PatchProposal (AST Scoped, Pytest Sandbox Tested)
                     ▼
  ┌─────────────────────────────────────────────────────────┐
  │         CENTRAL LANGGRAPH ORCHESTRATOR                  │
  │  (FlowState, SQLite Checkpointing, Per-Flow Locks)      │
  └──────────────────────────┬──────────────────────────────┘
                             │
            ┌────────────────┴────────────────┐
            ▼                                 ▼
  [ CI/CD FinOps Optimizer Agent ]     [ POLICY & HITL GATE ]
  (Modules M1-M7: Duration, Spot,      (Human Reviewer Authorization,
   TIA AST Pruning, Docker, NESO)       HMAC-SHA256 Token Issuance)
                                              │
                                              ▼ (ApprovedAction)
                               [ Execution & Safe Recovery Agent ] (Port 8604)
                               (Canary Rollout, Auto-Rollback, Idempotent Saga)
```

*(Note: Agent 4 Action Planning & Risk is deliberately excluded from this deployment per system safety constraints, with risk scoring and validation enforced deterministically within the Policy Gate and Code Repair Sandbox).*

---

## 🤖 The Six Autonomous Agents

| Agent Name | Primary Responsibility | Core Algorithms & Mechanisms | Models & Tools | Data Provenance |
| :--- | :--- | :--- | :--- | :--- |
| **Observability & Anomaly Detection** | Ingests OTel traces, metrics & Git history; detects 3σ deviations | Dense BGE Cosine Similarity, Z-score anomaly windowing | `bge-small-en-v1.5`, OTel SDK, Git CLI, SQLite | `[MESURÉ]` |
| **Diagnosis & Root Cause Analysis** | Clusters logs, induces causal graphs, isolates failure causes | Drain3 prefix tree clustering, Bayesian evidence scoring | Drain3, ChromaDB episodic memory, Llama 3.1 | `[MESURÉ]` / `[CALCULÉ]` |
| **Automated Code Repair** | Generates minimal unified diffs; verifies in isolated sandbox | Minimal edit distance, AST scoping, Pytest reflection loop | `Qwen/Qwen2.5-Coder` (QLoRA), Pytest, AST | `[CALCULÉ]` |
| **Execution & Safe Recovery** | Executes approved rollouts, rollbacks & configuration restores | Canary sliding-window stabilization, Exponential backoff jitter | Kubernetes API, Docker API, HMAC-SHA256 Saga | `[CALCULÉ]` |
| **Reliability & Drift Assessment** | Monitors feature drift, SLO burn rates, and cascading risks | PSI, Normalized 1st Wasserstein ($W_1$), Poisson $\lambda(t)$ | `scipy.stats`, RandomForest (Classifier AUC), NetworkX | `[CALCULÉ]` / `[ESTIMÉ]` |
| **CI/CD Efficiency & FinOps Optimizer** | Predicts CI durations, selects tests, recommends spot runners | LightGBM Pinball Loss, Amdahl's Law, Erlang C, Little's Law | LightGBM, UK NESO API, Llama 3.1 Explainer + Regex | `[CALCULÉ]` / `[ESTIMÉ]` |

---

## 📁 Repository Structure

```
AgentDeploy 2/
├── AgentDeploy_Technical_Report.pdf    # 22-page formal technical report (PDF)
├── PROGRESS.md                          # Engineering progress log and empirical benchmarks
├── assumptions.yaml                     # Single source of truth for empirical assumptions
├── Multi-Agents-Pipeline-DevOps-MLOps/
│   ├── installer.bat / installer.ps1   # Automated environment setup scripts
│   ├── start_all.bat / start_all.ps1   # One-click startup script for all services
│   ├── Backend/
│   │   ├── Orchestrator-LangGraph/     # Central LangGraph StateGraph engine
│   │   │   └── orchestrator/
│   │   │       ├── graph.py            # StateGraph definition (FlowState, nodes, edges)
│   │   │       ├── planner.py          # Deterministic proposal synthesis
│   │   │       ├── policy.py           # HMAC-SHA256 PolicyStore & HITL permitting
│   │   │       ├── clients.py          # Typed A2A HTTP client with circuit breakers
│   │   │       └── app.py              # Central orchestrator FastAPI gateway
│   │   └── Agents/
│   │       ├── Agent-A1-Observability and detection/  # Observability & Detection
│   │       ├── Agent-A2-Diagnosis-RCA/                # Diagnosis & Root Cause Analysis
│   │       ├── Agent-A3-Code-repair/                  # Automated Code Repair & Sandbox
│   │       ├── Agent-A5-Execution-Recovery/           # Execution & Safe Recovery
│   │       ├── Agent-A6-Reliability-Drift/            # Reliability & Drift Assessment
│   │       └── Agent-CI-CD-Efficiency-FinOps/         # FinOps & CI/CD Optimizer (M1-M7)
│   └── frontend/                                      # React/TypeScript web dashboard
│       ├── src/
│       │   ├── pages/                   # Role-oriented dashboards (Ops, Dev, FinOps)
│       │   ├── components/              # UI components (KV cards, Provenance badges)
│       │   └── lib/format.ts            # Provenance unpackers (val, numVal, fmt)
│       └── package.json
```

---

## 🚀 Quickstart & Installation

### Prerequisites
- **Operating System:** Windows 10/11, macOS, or Linux
- **Python:** Python 3.11 or higher
- **Node.js:** Node.js v18+ and npm v9+ (for frontend dashboard)
- **Git:** Git CLI on system PATH

### Automated One-Click Installation
```powershell
# In PowerShell (Windows)
cd "Multi-Agents-Pipeline-DevOps-MLOps"
.\installer.ps1
```

### Manual Installation
```bash
# 1. Clone the repository
git clone https://github.com/your-org/AgentDeploy.git
cd AgentDeploy/Multi-Agents-Pipeline-DevOps-MLOps

# 2. Setup Python virtual environment
python -m venv .venv
source .venv/bin/activate  # Or on Windows: .venv\Scripts\Activate.ps1

# 3. Install Backend Dependencies
pip install -r Backend/Agents/Agent-CI-CD-Efficiency-FinOps/requirements-data.txt
pip install -r Backend/Agents/Agent-A2-Diagnosis-RCA/requirements-api.txt
pip install -r Backend/Agents/Agent-A6-Reliability-Drift/requirements-api.txt
pip install -r Backend/Agents/Agent-A3-Code-repair/requirements.txt
pip install -r Backend/Agents/Agent-A5-Execution-Recovery/requirements-lock.txt

# 4. Install Frontend Dependencies
cd frontend
npm install
npm run build
cd ..
```

---

## 💻 Execution Instructions

### Option 1: One-Click Startup (All Services)
```powershell
# Launches all background agents, LangGraph orchestrator, and Vite frontend
.\start_all.ps1
```

### Option 2: Individual Agent Execution
```bash
# Start Reliability Agent (Port 8600)
python Backend/Agents/Agent-A6-Reliability-Drift/api_a6.py --port 8600

# Start Diagnosis Agent (Port 8601)
python Backend/Agents/Agent-A2-Diagnosis-RCA/api_a2.py --port 8601

# Start FinOps Optimizer Agent (Port 8602)
python Backend/Agents/Agent-CI-CD-Efficiency-FinOps/api_a7.py --port 8602

# Start Observability Agent (Port 8603)
python Backend/Agents/Agent-A1-Observability and detection/api_a1.py --port 8603

# Start LangGraph Orchestrator (Port 8000)
python Backend/Orchestrator-LangGraph/orchestrator/app.py --port 8000

# Start Frontend Development Server (Port 5173)
cd frontend && npm run dev
```

Navigate your browser to `http://localhost:5173` to access the interactive AgentDeploy dashboard.

---

## 📊 Reproducible Benchmarks & Empirical Scripts

To reproduce the empirical results presented in the Technical Report:

```bash
# 1. Run the CI/CD FinOps Explainer Ablation Benchmark (Table 2 in Report)
cd "Backend/Agents/Agent-CI-CD-Efficiency-FinOps"
python eval_llm.py
# Outputs results to results.json (validates 100% grounding across 21 modules)

# 2. Run the Multi-Repository Sensitivity Benchmark (Table 3 in Report)
pytest tests/test_modules.py -v

# 3. Run the Automated Code Repair Sandbox Test Suite
cd "../Agent-A3-Code-repair"
python a3_core.py demo --backend mock

# 4. Re-compile the Technical Report PDF
cd "../../.."
python generate_complete_report.py
```

---

## 🔒 Security & Data Provenance Standard

AgentDeploy enforces a strict mathematical provenance policy. Every metric displayed carries an origin badge:
- **`MESURÉ` (Measured):** Directly inspected from source files, AST parse trees, Dockerfiles, or live telemetry.
- **`CALCULÉ` (Computed):** Deterministically computed via closed-form equations (Amdahl, Erlang C, Little, NESO).
- **`ESTIMÉ` (Estimated):** Imputed from empirical baselines declared exclusively in [`assumptions.yaml`](./assumptions.yaml).

**Zero-Mutation Invariant:** Under human policy refusal (`DENIED`, `EXPIRED`, `STALE_TARGET`), the system enforces an absolute zero-mutation invariant: no production state is modified, and no git branch is merged.

---

## 📖 Citation & License

If you utilize AgentDeploy in academic or industry research, please cite the technical report:
```bibtex
@techreport{agentdeploy2026,
  title       = {AgentDeploy v2.0: Autonomous Multi-Agent Orchestration for Resilient MLOps and DevOps Pipelines},
  author      = {AgentDeploy Advanced Systems Engineering Team},
  institution = {Autonomous Systems Research},
  year        = {2026},
  number      = {AD-TR-2026-V2},
  url         = {./AgentDeploy_Technical_Report.pdf}
}
```
*Licensed under the AgentDeploy Academic & Research Project Agreement.*
