"""Agent BO07 : Intelligent Performance & FinOps Optimizer.

Agent multi-modules intégrant :
  - M1 : Prédiction de durée & ressources (LightGBM Quantile)
  - M2 : Conseiller FinOps (Catalogue GitHub/Azure & Amdahl)
  - M3 : Sélection intelligente de tests (Test Impact Analysis)
  - M4 : Optimiseur de Dockerfile (AST & règles de build)
  - M5 : Optimiseur de cache CI & dépendances (GHA native cache)
  - M6 : Planificateur Carbone (NESO UK Intensity 48h)
  - M7 : Dimensionnement prédictif des runners (Autoscaler)
  - Cerveau IA : LLM (Claude 3.5 Sonnet / GPT-4o), RAG, Mémoire multi-niveaux et gouvernance HITL.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional
import yaml

from schemas import (
    DurationPrediction,
    ExpectedGain,
    JobFeatures,
    JobType,
    OptimizationProposal,
    ProposalType,
)
from llm.client import LLMClient
from llm.memory import AgentMemory
from llm.rag import KnowledgeRetriever
from modules.duration_predictor.predictor import DurationPredictor
from modules.finops_advisor.advisor import WorkflowProfile, recommend as recommend_finops
from modules.test_selector.selector import propose_test_selection
from modules.docker_optimizer.proposal import propose_docker_optimization
from modules.cache_optimizer.proposal import propose_cache_optimization
from modules.carbon_scheduler.scheduler import schedule_job
from modules.runner_autoscaler.scaler import propose_runner_autoscaling


class OptimizerAgent:
    """Agent central BO07 d'optimisation intelligente et de gouvernance FinOps."""

    def __init__(self, config_path: str = "config.yaml"):
        self.config_path = config_path
        self.config = self._load_config(config_path)
        self.memory = AgentMemory(session_id="agent_optimizer_session")
        self.llm = LLMClient()
        self.rag = KnowledgeRetriever()
        self._m1_predictor: Optional[DurationPredictor] = None

    def _load_config(self, path: str) -> dict:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except Exception:
            return {}

    @property
    def m1(self) -> DurationPredictor:
        if self._m1_predictor is None:
            self._m1_predictor = DurationPredictor(
                model_path=self.config.get("duration_predictor", {}).get("model_path", "data/models/duration_lgbm.joblib"),
            )
        return self._m1_predictor

    def run_m1_duration(self, features: JobFeatures) -> DurationPrediction:
        """M1 : Prédiction de durée quantile [q10, q50, q90]."""
        self.memory.working.log_step("Exécution de M1 (Durée & Ressources)")
        return self.m1.predict(features)

    def run_m2_finops(
        self,
        repo: str,
        workflow: str,
        q50_duration: float,
        job_type: str = "test",
        current_runner: str = "linux_2_core",
    ) -> Optional[OptimizationProposal]:
        """M2 : Recommandation FinOps de runner."""
        self.memory.working.log_step("Exécution de M2 (Smart FinOps Advisor)")
        prof = WorkflowProfile(
            repo=repo,
            workflow=workflow,
            job_type=job_type,
            q10=q50_duration * 0.7,
            q50=q50_duration,
            q90=q50_duration * 1.4,
            current_runner=current_runner,
            n_prev_runs=30,
            runs_per_month=1200,
        )
        prop = recommend_finops(prof, self.config.get("finops", {}))
        if prop:
            self.memory.audit.record_proposal(prop)
        return prop

    def run_m3_test_selection(
        self,
        modified_files: List[str],
        all_tests: Optional[List[str]] = None,
        repo_name: str = "owner/repo",
        baseline_time_s: float = 600.0,
    ) -> OptimizationProposal:
        """M3 : Sélection Intelligente de Tests (Test Impact Analysis)."""
        self.memory.working.log_step("Exécution de M3 (Smart Test Selection)")
        prop = propose_test_selection(modified_files, all_tests=all_tests, repo_name=repo_name, baseline_test_time_s=baseline_time_s)
        if prop:
            self.memory.audit.record_proposal(prop)
        return prop

    def run_m4_docker(
        self,
        dockerfile_path: Optional[str] = "Dockerfile.original",
        docker_content: Optional[str] = None,
        repo: str = "local/repo",
        files_list: Optional[List[str]] = None,
    ) -> Optional[OptimizationProposal]:
        """M4 : Optimiseur de Build Docker."""
        self.memory.working.log_step(f"Exécution de M4 (Docker Optimizer sur {dockerfile_path or 'Dockerfile'})")
        prop = propose_docker_optimization(
            dockerfile_path=dockerfile_path,
            repo=repo,
            content=docker_content,
            files_list=files_list,
        )
        if prop:
            self.memory.audit.record_proposal(prop)
        return prop

    def run_m5_cache(
        self,
        workflow_path: str = "ci.yml",
        workflow_content: Optional[str] = None,
        repo: str = "local/repo",
        files_list: Optional[List[str]] = None,
    ) -> Optional[OptimizationProposal]:
        """M5 : Optimiseur de Cache CI GitHub Actions."""
        self.memory.working.log_step(f"Exécution de M5 (Cache Optimizer sur {workflow_path})")
        prop = propose_cache_optimization(
            workflow_path=workflow_path,
            repo=repo,
            content=workflow_content,
            files_list=files_list,
        )
        if prop:
            self.memory.audit.record_proposal(prop)
        return prop

    def run_m6_carbon(
        self,
        duration_s: float = 1200.0,
        urgency: str = "low",
        job_id: str = "job-ci-green-1",
    ) -> Optional[OptimizationProposal]:
        """M6 : Planificateur Carbone."""
        self.memory.working.log_step(f"Exécution de M6 (Carbon Scheduler : {urgency})")
        prop = schedule_job(duration_s=duration_s, urgency=urgency, job_id=job_id)
        if prop:
            self.memory.audit.record_proposal(prop)
        return prop

    def run_m7_autoscaler(
        self,
        current_pool: int = 15,
        queue_pending: int = 2,
    ) -> Optional[OptimizationProposal]:
        """M7 : Dimensionnement prédictif des runners."""
        self.memory.working.log_step(f"Exécution de M7 (Runner Autoscaler : pool={current_pool})")
        prop = propose_runner_autoscaling(current_pool=current_pool, queue_pending=queue_pending)
        if prop:
            self.memory.audit.record_proposal(prop)
        return prop

    def analyze_full_pipeline(
        self,
        repo: str = "agentdeploy/core-service",
        workflow: str = ".github/workflows/ci.yml",
        dockerfile: Optional[str] = "Dockerfile.original",
        modified_files: Optional[List[str]] = None,
        job_type: JobType = JobType.TEST,
        features: Optional[JobFeatures] = None,
        workflow_content: Optional[str] = None,
        docker_content: Optional[str] = None,
        files_list: Optional[List[str]] = None,
        current_runner: str = "linux_2_core",
    ) -> Dict[str, Any]:
        """Exécute l'analyse globale et orchestre tous les modules d'optimisation."""
        self.memory.working.clear()
        self.memory.working.target_repo = repo
        self.memory.working.workflow_path = workflow

        # 1. M1 : Prédiction de durée basée sur les features réelles
        if features is not None:
            feats = features
        else:
            mod_files = modified_files or ["modules/docker_optimizer/proposal.py", "config.yaml"]
            feats = JobFeatures(
                job_type=job_type,
                workflow_path=workflow,
                branch="feature/opt-pipeline",
                is_pr=True,
                num_jobs=2,
                commit_size=120,
                files_changed=len(mod_files),
            )
        duration_pred = self.run_m1_duration(feats)

        # 2. M2 : FinOps
        jtype_str = feats.job_type.value if hasattr(feats.job_type, "value") else str(feats.job_type)
        finops_prop = self.run_m2_finops(
            repo,
            workflow,
            q50_duration=duration_pred.q50,
            job_type=jtype_str,
            current_runner=current_runner,
        )

        # 3. M3 : Sélection de tests
        all_proj_tests = [f for f in (files_list or []) if "test" in f.lower() or "spec" in f.lower()]
        source_files = [f for f in (files_list or []) if f not in all_proj_tests and any(f.endswith(ext) for ext in [".py", ".ts", ".js", ".c", ".cpp"])]
        selected_mods = modified_files or (source_files[:5] if source_files else ["src/main.py"])
        test_prop = self.run_m3_test_selection(
            modified_files=selected_mods,
            all_tests=all_proj_tests if all_proj_tests else None,
            repo_name=repo,
            baseline_time_s=duration_pred.q50,
        )

        # 4. M4 : Docker (Optimisation si existant ou Génération sur-mesure si absent)
        docker_prop = self.run_m4_docker(
            dockerfile_path=dockerfile,
            docker_content=docker_content,
            repo=repo,
            files_list=files_list or modified_files,
        )

        # 5. M5 : Cache (Optimisation AST du workflow réel ou du contenu fourni)
        cache_prop = self.run_m5_cache(
            workflow_path=workflow,
            workflow_content=workflow_content,
            repo=repo,
            files_list=files_list or modified_files,
        )

        # 6. M6 : Carbone
        carbon_prop = self.run_m6_carbon(duration_s=duration_pred.q50, urgency="low", job_id=f"{repo}-run")

        # 7. M7 : Autoscaler (dimensionné sur les caractéristiques réelles de la file)
        pool_size = max(6, feats.num_jobs * 3)
        pending_queue = max(1, feats.files_changed // 8)
        autoscaler_prop = self.run_m7_autoscaler(current_pool=pool_size, queue_pending=pending_queue)

        proposals = [p for p in [finops_prop, test_prop, docker_prop, cache_prop, carbon_prop, autoscaler_prop] if p is not None]

        # Filtrage HITL
        auto_proposals = [p for p in proposals if p.is_auto_executable()]
        review_proposals = [p for p in proposals if not p.is_auto_executable()]

        return {
            "session_id": self.memory.working.session_id,
            "target_repo": repo,
            "target_workflow": workflow,
            "m1_predicted_duration": duration_pred.model_dump(mode="json"),
            "proposals_count": len(proposals),
            "auto_executable_count": len(auto_proposals),
            "hitl_review_required_count": len(review_proposals),
            "proposals": [p.model_dump(mode="json") for p in proposals],
            "execution_trace": self.memory.working.execution_trace,
        }


def main():
    parser = argparse.ArgumentParser(description="Agent BO07 Optimizer CLI")
    parser.add_argument("--run-all", action="store_true", help="Lancer l'orchestration complète de l'agent")
    args = parser.parse_args()

    agent = OptimizerAgent()
    res = agent.analyze_full_pipeline()
    print(json.dumps(res, indent=2, default=str))


if __name__ == "__main__":
    main()
