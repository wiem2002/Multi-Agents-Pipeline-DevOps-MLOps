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
from llm.a7_explainer import explain


def _enrich_proposal(
    prop: Optional[OptimizationProposal],
    module: str,
    metrics: dict,
    diff_text: str = "",
    rag_passages: Optional[List[Dict[str, str]]] = None,
    repo_context: str = "",
) -> Optional[OptimizationProposal]:
    """Connecte le système d'explications et de validation a7_explainer au contrat A2A."""
    if not prop:
        return None
    try:
        expl = explain(
            module=module,
            metrics=metrics,
            diff_text=diff_text,
            rag_passages=rag_passages or [],
            repo_context=repo_context,
        )
        prop.origin = expl.origin
        prop.payload["explanation"] = expl.summary
        prop.payload["llm_explanation"] = expl.summary
        prop.payload["origin"] = expl.origin
        prop.payload["hitl_recommendation"] = expl.hitl_recommendation
        prop.payload["hitl_reason"] = expl.hitl_reason
        prop.payload["changes"] = [c.model_dump() for c in expl.changes]
        prop.payload["risks"] = expl.risks
        prop.payload["unknowns"] = expl.unknowns
        prop.payload["rag_passages"] = rag_passages or []
    except Exception as e:
        print(f"[Agent A7] Explainer fallback on {module}: {e}")
    return prop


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
        current_runner: Optional[str] = None,
        runs_per_month: Optional[int] = None,
        enrich: bool = True,
    ) -> Optional[OptimizationProposal]:
        """M2 : Recommandation FinOps de runner."""
        self.memory.working.log_step("Exécution de M2 (Smart FinOps Advisor)")
        from assumptions import get_assumption_value
        resolved_runner = current_runner or str(get_assumption_value("m2_finops", "default_runner", "ubuntu-latest"))
        resolved_runs = runs_per_month if runs_per_month is not None else int(get_assumption_value("m2_finops", "runs_per_month", 1200))
        prof = WorkflowProfile(
            repo=repo,
            workflow=workflow,
            job_type=job_type,
            q10=q50_duration * 0.7,
            q50=q50_duration,
            q90=q50_duration * 1.4,
            current_runner=resolved_runner,
            n_prev_runs=30,
            runs_per_month=resolved_runs,
        )
        prop = recommend_finops(prof, self.config.get("finops", {}))
        if prop and enrich:
            monthly_val = prop.payload.get("monthly_saving") or getattr(prop.expected_gain, "monthly_saving_usd", 0.0) or 0.0
            rec_runner = prop.payload.get("recommended_runner", "azure_f2s_v2_spot")
            metrics = {
                "current_runner": current_runner,
                "runner_current": current_runner,
                "recommended_runner": rec_runner,
                "runner_recommended": rec_runner,
                "cost_saving_pct": round(prop.expected_gain.cost_pct, 1),
                "monthly_saving": monthly_val,
                "monthly_saving_usd": monthly_val,
            }
            rag_passages = [
                {"source": "FinOps Best Practices (Cloud Foundation)", "text": "Le dimensionnement des runners CI/CD basé sur la loi d'Amdahl permet d'arbitrer le gain CPU vs les accès réseau et mémoire sans dégradation de SLA."},
                {"source": "GitHub Actions Runner Pricing", "text": "Les runners Spot et instances adaptées permettent des économies substantielles pour les charges asynchrones et résilientes."}
            ]
            prop = _enrich_proposal(prop, "M2", metrics, rag_passages=rag_passages, repo_context=f"Repo {repo}")
            self.memory.audit.record_proposal(prop)
        return prop

    def run_m3_test_selection(
        self,
        modified_files: List[str],
        all_tests: Optional[List[str]] = None,
        repo_name: str = "owner/repo",
        baseline_time_s: float = 600.0,
        repo_root: Optional[str] = None,
        enrich: bool = True,
    ) -> OptimizationProposal:
        """M3 : Sélection Intelligente de Tests (Test Impact Analysis)."""
        self.memory.working.log_step("Exécution de M3 (Smart Test Selection)")
        prop = propose_test_selection(
            modified_files,
            all_tests=all_tests,
            repo_name=repo_name,
            baseline_test_time_s=baseline_time_s,
            repo_root=repo_root,
        )
        if prop and enrich:
            metrics = {
                "all_tests_count": prop.payload.get("all_tests_count", 0),
                "selected_tests_count": prop.payload.get("selected_tests_count", 0),
                "time_saving_pct": round(prop.expected_gain.time_pct, 1),
            }
            rag_passages = [
                {"source": "Test Impact Analysis via AST", "text": "L'analyse statique des imports Python identifie les tests couvrant directement les modules modifiés dans le commit."}
            ]
            prop = _enrich_proposal(prop, "M3", metrics, rag_passages=rag_passages, repo_context=f"Repo {repo_name}")
            self.memory.audit.record_proposal(prop)
        return prop

    def run_m4_docker(
        self,
        dockerfile_path: Optional[str] = "Dockerfile.original",
        docker_content: Optional[str] = None,
        repo: str = "local/repo",
        files_list: Optional[List[str]] = None,
        enrich: bool = True,
    ) -> Optional[OptimizationProposal]:
        """M4 : Optimiseur de Build Docker."""
        self.memory.working.log_step(f"Exécution de M4 (Docker Optimizer sur {dockerfile_path or 'Dockerfile'})")
        prop = propose_docker_optimization(
            dockerfile_path=dockerfile_path,
            repo=repo,
            content=docker_content,
            files_list=files_list,
        )
        if prop and enrich:
            metrics = {
                "size_reduction_pct": round(prop.expected_gain.cost_pct, 1),
                "build_speedup_pct": round(prop.expected_gain.time_pct, 1),
            }
            rag_passages = [
                {"source": "Docker Best Practices Guide", "text": "Ordonner les instructions COPY pour placer les dépendances stables avant le code source afin de maximiser le cache de couches Docker."},
                {"source": "CIS Docker Benchmark", "text": "Éviter l'exécution de conteneurs sous le super-utilisateur root pour mitiger les risques de sécurité et d'échappement."}
            ]
            diff_text = prop.payload.get("diff", "")
            prop = _enrich_proposal(prop, "M4", metrics, diff_text=diff_text, rag_passages=rag_passages, repo_context=f"Repo {repo}")
            self.memory.audit.record_proposal(prop)
        return prop

    def run_m5_cache(
        self,
        workflow_path: str = "ci.yml",
        workflow_content: Optional[str] = None,
        repo: str = "local/repo",
        files_list: Optional[List[str]] = None,
        runner: str = "ubuntu-latest",
        enrich: bool = True,
    ) -> Optional[OptimizationProposal]:
        """M5 : Optimiseur de Cache CI GitHub Actions."""
        self.memory.working.log_step(f"Exécution de M5 (Cache Optimizer sur {workflow_path})")
        prop = propose_cache_optimization(
            workflow_path=workflow_path,
            repo=repo,
            content=workflow_content,
            files_list=files_list,
            runner=runner,
        )
        if prop and enrich:
            metrics = {
                "cache_hit_ratio_target": 0.9,
                "time_saving_pct": round(prop.expected_gain.time_pct, 1),
            }
            rag_passages = [
                {"source": "actions/cache@v4 Documentation", "text": "L'utilisation de hashFiles pour les lockfiles et la spécification de restore-keys préfixées garantit un taux de cache-hit maximal."},
                {"source": "GitHub Workflow Performance Guide", "text": "La directive concurrency: cancel-in-progress évite le gaspillage de minutes de build sur les commits obsolètes."}
            ]
            diff_text = prop.payload.get("diff", "")
            prop = _enrich_proposal(prop, "M5", metrics, diff_text=diff_text, rag_passages=rag_passages, repo_context=f"Repo {repo}")
            self.memory.audit.record_proposal(prop)
        return prop

    def run_m6_carbon(
        self,
        duration_s: float = 1200.0,
        urgency: str = "low",
        job_id: str = "job-ci-green-1",
        enrich: bool = True,
    ) -> Optional[OptimizationProposal]:
        """M6 : Planificateur Carbone."""
        self.memory.working.log_step(f"Exécution de M6 (Carbon Scheduler : {urgency})")
        prop = schedule_job(duration_s=duration_s, urgency=urgency, job_id=job_id)
        if prop and enrich:
            metrics = {
                "co2_reduction_g": round(prop.expected_gain.co2_g, 1),
                "delay_minutes": prop.payload.get("delay_minutes", 0),
            }
            rag_passages = [
                {"source": "Green Software Foundation Specification", "text": "Le décalage des tâches batch non urgentes vers les fenêtres d'intensité carbone minimale réduit l'empreinte CO2 du pipeline."}
            ]
            prop = _enrich_proposal(prop, "M6", metrics, rag_passages=rag_passages)
            self.memory.audit.record_proposal(prop)
        return prop

    def run_m7_autoscaler(
        self,
        current_pool: int = 15,
        queue_pending: int = 2,
        m1_duration_s: float = 180.0,
        workflow_triggers: Optional[list[str]] = None,
        is_self_hosted: bool = False,
        enrich: bool = True,
    ) -> Optional[OptimizationProposal]:
        """M7 : Dimensionnement prédictif des runners."""
        self.memory.working.log_step(f"Exécution de M7 (Runner Autoscaler : pool={current_pool})")
        prop = propose_runner_autoscaling(
            current_pool=current_pool,
            queue_pending=queue_pending,
            m1_duration_s=m1_duration_s,
            workflow_triggers=workflow_triggers,
            is_self_hosted=is_self_hosted,
        )
        if prop and enrich:
            metrics = {
                "current_pool": current_pool,
                "target_capacity": prop.payload.get("target_capacity", current_pool),
                "predicted_queue": prop.payload.get("predicted_queue", 0.0),
            }
            rag_passages = [
                {"source": "Little's Law & Queueing Theory (M/M/c)", "text": "Le maintien de L_q <= 1 garantit l'absence d'engorgement de file tout en éliminant les instances de runners inactives."}
            ]
            prop = _enrich_proposal(prop, "M7", metrics, rag_passages=rag_passages)
            self.memory.audit.record_proposal(prop)
        return prop

    def analyze_full_pipeline(
        self,
        repo: str = "custom-repo",
        workflow: str = ".github/workflows/ci.yml",
        dockerfile: Optional[str] = "Dockerfile",
        modified_files: Optional[List[str]] = None,
        job_type: JobType = JobType.TEST,
        features: Optional[JobFeatures] = None,
        workflow_content: Optional[str] = None,
        docker_content: Optional[str] = None,
        files_list: Optional[List[str]] = None,
        current_runner: Optional[str] = None,
        workspace_path: Optional[str] = None,
        analysis_id: Optional[str] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """Exécute l'analyse globale et orchestre tous les modules d'optimisation."""
        import uuid
        effective_analysis_id = analysis_id or kwargs.get("analysis_id") or f"ANL-{uuid.uuid4().hex[:8].upper()}"
        self.memory.working.clear()
        self.memory.working.target_repo = repo
        self.memory.working.workflow_path = workflow

        # Détection dynamique du runner depuis le workflow si non passé
        detected_runner = current_runner
        if not detected_runner and workflow_content:
            for line in workflow_content.splitlines():
                if "runs-on:" in line:
                    detected_runner = line.split("runs-on:")[1].strip().strip("'\"[]")
                    break
        resolved_runner = detected_runner or "ubuntu-latest"

        # 1. M1 : Prédiction de durée basée sur les caractéristiques réelles du dépôt
        from assumptions import get_assumption_value, make_computed, make_measured, make_estimated
        if features is not None:
            feats = features
        else:
            mod_files = modified_files or (files_list[:10] if files_list else ["src/api.py"])
            wf_str = workflow_content or ""
            wf_lower = wf_str.lower()
            detected_job_type = job_type
            if "pytest" in wf_lower or "test" in wf_lower:
                detected_job_type = JobType.TEST
            elif "docker" in wf_lower or "buildx" in wf_lower or "container" in wf_lower or docker_content:
                detected_job_type = JobType.DOCKER
            elif "deploy" in wf_lower or "azure" in wf_lower:
                detected_job_type = JobType.DEPLOY
            elif "build" in wf_lower or "compile" in wf_lower:
                detected_job_type = JobType.BUILD
            elif "lint" in wf_lower or "flake8" in wf_lower:
                detected_job_type = JobType.LINT
            else:
                detected_job_type = JobType.OTHER

            import re
            runs_on_count = len(re.findall(r"runs-on:", wf_str))
            detected_num_jobs = max(1, runs_on_count if runs_on_count > 0 else 1)
            f_count = len(mod_files)
            median_commit = int(get_assumption_value("m1_duration", "commit_size_median", 120))
            c_size = max(median_commit, f_count * 25)

            feats = JobFeatures(
                job_type=detected_job_type,
                workflow_path=workflow,
                branch="main",
                is_pr=True,
                num_jobs=detected_num_jobs,
                commit_size=c_size,
                files_changed=f_count,
            )
        duration_pred = self.run_m1_duration(feats)

        # Extraction des triggers pour M7
        wf_triggers = []
        if workflow_content:
            for trig in ["push", "pull_request", "schedule", "matrix", "workflow_dispatch"]:
                if trig in workflow_content:
                    wf_triggers.append(trig)

        # 2. M2 : FinOps
        jtype_str = feats.job_type.value if hasattr(feats.job_type, "value") else str(feats.job_type)
        finops_prop = self.run_m2_finops(
            repo,
            workflow,
            q50_duration=duration_pred.q50,
            job_type=jtype_str,
            current_runner=resolved_runner,
            enrich=False,
        )

        # 3. M3 : Sélection de tests
        # Filtrer strictement pour ne retenir que les fichiers de tests unitaires Python réels (.py)
        all_proj_tests = [
            f for f in (files_list or [])
            if f.endswith(".py") and (
                "test_" in Path(f).name.lower() or
                Path(f).name.lower().endswith("_test.py") or
                "/tests/" in f.replace("\\", "/").lower() or
                "/test/" in f.replace("\\", "/").lower()
            )
        ]
        source_files = [
            f for f in (files_list or [])
            if f not in all_proj_tests and any(f.endswith(ext) for ext in [".py", ".ts", ".js", ".c", ".cpp"])
        ]
        selected_mods = modified_files or (source_files[:5] if source_files else ["src/main.py"])
        test_prop = self.run_m3_test_selection(
            modified_files=selected_mods,
            all_tests=all_proj_tests if all_proj_tests else None,
            repo_name=repo,
            baseline_time_s=duration_pred.q50,
            repo_root=workspace_path,
            enrich=False,
        )

        # 4. M4 : Docker (Optimisation si existant ou Génération sur-mesure si absent)
        docker_prop = self.run_m4_docker(
            dockerfile_path=dockerfile,
            docker_content=docker_content,
            repo=repo,
            files_list=files_list or modified_files,
            enrich=False,
        )

        # 5. M5 : Cache (Optimisation AST du workflow réel ou du contenu fourni)
        cache_prop = self.run_m5_cache(
            workflow_path=workflow,
            workflow_content=workflow_content,
            repo=repo,
            files_list=files_list or modified_files,
            runner=current_runner,
            enrich=False,
        )

        # 6. M6 : Carbone (Évaluation de la grille NESO 48h, conserve le rapport même si run_now)
        carbon_prop = self.run_m6_carbon(
            duration_s=duration_pred.q50,
            urgency="low",
            job_id=f"{repo}-run",
            enrich=False,
        )

        # 7. M7 : Autoscaler (File d'attente M/M/c Erlang C, conserve le rapport même si maintain)
        pool_size = max(4, feats.num_jobs * 2)
        pending_queue = max(1, feats.files_changed // 8)
        autoscaler_prop = self.run_m7_autoscaler(
            current_pool=pool_size,
            queue_pending=pending_queue,
            m1_duration_s=duration_pred.q50,
            workflow_triggers=wf_triggers,
            enrich=False,
        )

        # Exécution concurrente rapide de l'enrichissement RAG + LLM pour éviter tout blocage séquentiel
        from concurrent.futures import ThreadPoolExecutor

        enrich_jobs = [
            (finops_prop, "M2", {
                "runner_current": resolved_runner,
                "recommended_runner": (finops_prop.payload.get("recommended_runner") if finops_prop else ""),
                "cost_saving_pct": getattr(getattr(finops_prop, "expected_gain", None), "cost_pct", 0),
                "monthly_saving": (finops_prop.payload.get("monthly_saving") if finops_prop else 0.0),
            }, "", [
                {"source": "FinOps Best Practices (Cloud Foundation)", "text": "Le dimensionnement des runners CI/CD basé sur la loi d'Amdahl permet d'arbitrer le gain CPU vs les accès réseau et mémoire sans dégradation de SLA."},
                {"source": "GitHub Actions Runner Pricing", "text": "Les runners Spot et instances adaptées permettent des économies substantielles pour les charges asynchrones et résilientes."}
            ], f"Repo {repo}"),
            (test_prop, "M3", {
                "all_tests_count": test_prop.payload.get("all_tests_count", 0) if test_prop else 0,
                "selected_tests_count": test_prop.payload.get("selected_tests_count", 0) if test_prop else 0,
                "time_saving_pct": getattr(getattr(test_prop, "expected_gain", None), "time_pct", 0),
            }, "\n".join([f"+ test: {t}" for t in (test_prop.payload.get("selected_tests") or [])]) if test_prop else "", [
                {"source": "Test Impact Analysis via AST", "text": "L'analyse statique des imports Python identifie les tests couvrant directement les modules modifiés dans le commit."}
            ], f"Repo {repo}"),
            (docker_prop, "M4", {
                "size_reduction_pct": getattr(getattr(docker_prop, "expected_gain", None), "cost_pct", 0),
                "build_speedup_pct": getattr(getattr(docker_prop, "expected_gain", None), "time_pct", 0),
            }, docker_prop.payload.get("diff", "") if docker_prop else "", [
                {"source": "Docker Best Practices Guide", "text": "Ordonner les instructions COPY pour placer les dépendances stables avant le code source afin de maximiser le cache de couches Docker."},
                {"source": "CIS Docker Benchmark", "text": "Éviter l'exécution de conteneurs sous le super-utilisateur root pour mitiger les risques de sécurité et d'échappement."}
            ], f"Repo {repo}"),
            (cache_prop, "M5", {
                "cache_hit_ratio_target": 0.9,
                "time_saving_pct": getattr(getattr(cache_prop, "expected_gain", None), "time_pct", 0),
            }, cache_prop.payload.get("diff", "") if cache_prop else "", [
                {"source": "actions/cache@v4 Documentation", "text": "L'utilisation de hashFiles pour les lockfiles et la spécification de restore-keys préfixées garantit un taux de cache-hit maximal."},
                {"source": "GitHub Workflow Performance Guide", "text": "La directive concurrency: cancel-in-progress évite le gaspillage de minutes de build sur les commits obsolètes."}
            ], f"Repo {repo}"),
            (carbon_prop, "M6", {
                "co2_reduction_g": getattr(getattr(carbon_prop, "expected_gain", None), "co2_g", 0),
                "delay_minutes": carbon_prop.payload.get("delay_minutes", 0) if carbon_prop else 0,
            }, "", [
                {"source": "Green Software Foundation Specification", "text": "Le décalage des tâches batch non urgentes vers les fenêtres d'intensité carbone minimale réduit l'empreinte CO2 du pipeline."}
            ], f"Repo {repo}"),
            (autoscaler_prop, "M7", {
                "current_pool": pool_size,
                "target_capacity": (autoscaler_prop.payload.get("target_capacity", {}).get("value") if isinstance(autoscaler_prop.payload.get("target_capacity"), dict) else autoscaler_prop.payload.get("target_capacity", pool_size)) if autoscaler_prop else pool_size,
                "predicted_queue": (autoscaler_prop.payload.get("predicted_queue_lq", {}).get("value") if isinstance(autoscaler_prop.payload.get("predicted_queue_lq"), dict) else 0.0) if autoscaler_prop else 0.0,
            }, "", [
                {"source": "Little's Law & Queueing Theory (M/M/c)", "text": "Le maintien de L_q <= 1 garantit l'absence d'engorgement de file tout en éliminant les instances de runners inactives."}
            ], f"Repo {repo}")
        ]

        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [
                pool.submit(_enrich_proposal, p, mod, met, diff, rag, ctx)
                for p, mod, met, diff, rag, ctx in enrich_jobs if p is not None
            ]
            for f in futures:
                try:
                    f.result(timeout=25)
                except Exception:
                    pass

        for p in [finops_prop, test_prop, docker_prop, cache_prop, carbon_prop, autoscaler_prop]:
            if p:
                self.memory.audit.record_proposal(p)

        proposals = [p for p in [finops_prop, test_prop, docker_prop, cache_prop, carbon_prop, autoscaler_prop] if p is not None]

        # Règle HITL : Les propositions actives avec modification nécessitent validation humaine ('pending_review')
        # Les décisions 'maintain' ou 'already_compliant' sont enregistrées avec mention explicite.
        formatted_proposals = []
        for p in proposals:
            dump = p.model_dump(mode="json")
            act = dump.get("payload", {}).get("action") or dump.get("payload", {}).get("action_type") or ""
            is_maintain = act in ("maintain", "already_compliant", "VERIFY_DOCKERFILE", "VERIFY_WORKFLOW")
            dump["review_required"] = not is_maintain
            dump["status"] = "applied" if is_maintain else "pending_review"
            formatted_proposals.append(dump)

        pending_review_cnt = sum(1 for p in formatted_proposals if p.get("review_required"))
        return {
            "analysis_id": effective_analysis_id,
            "session_id": self.memory.working.session_id,
            "target_repo": repo,
            "target_workflow": workflow,
            "m1_predicted_duration": duration_pred.model_dump(mode="json"),
            "proposals_count": len(formatted_proposals),
            "review_required_count": pending_review_cnt,
            "auto_executable_count": len(formatted_proposals) - pending_review_cnt,
            "hitl_review_required_count": pending_review_cnt,
            "proposals": formatted_proposals,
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
