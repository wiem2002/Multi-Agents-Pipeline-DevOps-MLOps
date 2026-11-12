"""Schémas Pydantic v2 de l'agent Optimizer (BO07)."""
from __future__ import annotations
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional
from uuid import uuid4
from pydantic import BaseModel, Field, field_validator, model_validator


class JobType(str, Enum):
    BUILD = "build"
    TEST = "test"
    LINT = "lint"
    DEPLOY = "deploy"
    DOCKER = "docker"
    OTHER = "other"


class RunStatus(str, Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    CANCELLED = "cancelled"
    OTHER = "other"


class CIRunRecord(BaseModel):
    """Enregistrement unifié (GHALogs / TravisTorrent / API GitHub)."""
    source: Literal["travistorrent", "ghalogs", "github_api"]
    run_id: str
    repo: str                                   # "owner/name"
    job_type: JobType = JobType.OTHER
    branch: Optional[str] = None
    event: Optional[str] = None                 # push / pull_request / schedule
    is_pr: bool = False
    language: Optional[str] = None
    status: RunStatus = RunStatus.OTHER
    started_at: datetime
    duration_s: float = Field(gt=0)

    # features liées au commit
    commit_size: int = Field(default=0, ge=0)   # churn src + test (lignes)
    files_changed: int = Field(default=0, ge=0)
    src_files: int = Field(default=0, ge=0)
    test_files: int = Field(default=0, ge=0)
    doc_files: int = Field(default=0, ge=0)
    tests_run: Optional[int] = Field(default=None, ge=0)
    tests_failed: Optional[int] = Field(default=None, ge=0)

    # infos run-level (GHALogs)
    workflow_path: Optional[str] = None
    run_attempt: int = Field(default=1, ge=1)
    num_jobs: int = Field(default=0, ge=0)
    logs_size_bytes: Optional[float] = Field(default=None, ge=0)

    # ressources / runner (API GitHub uniquement)
    runner_os: Optional[str] = None
    runner_labels: list[str] = Field(default_factory=list)

    @field_validator("repo")
    @classmethod
    def _repo_fmt(cls, v: str) -> str:
        return v.strip().lower().replace("@", "/", 1) if "/" not in v else v.strip().lower()

    @model_validator(mode="after")
    def _tests_coherent(self):
        if self.tests_run is not None and self.tests_failed is not None:
            if self.tests_failed > self.tests_run:
                raise ValueError("tests_failed > tests_run")
        return self


class JobFeatures(BaseModel):
    """Features d'entrée de M1 (durée et ressources)."""
    commit_size: int = Field(default=0, ge=0)
    files_changed: int = Field(default=0, ge=0)
    job_type: JobType = JobType.OTHER
    workflow_path: Optional[str] = None
    branch: str = "main"
    event: Optional[str] = "push"
    is_pr: bool = False
    num_jobs: int = Field(default=1, ge=0)
    run_attempt: int = Field(default=1, ge=1)
    hist_mean_duration: Optional[float] = Field(default=None, ge=0)
    hist_std_duration: Optional[float] = Field(default=0.0, ge=0)
    hist_median_duration: Optional[float] = Field(default=None, ge=0)
    hist_fail_rate: Optional[float] = Field(default=0.0, ge=0, le=1.0)
    lag1_duration: Optional[float] = Field(default=None, ge=0)
    lag2_duration: Optional[float] = Field(default=None, ge=0)
    n_prev_runs: Optional[int] = Field(default=0, ge=0)
    hour: Optional[int] = Field(default=None, ge=0, le=23)



class DurationPrediction(BaseModel):
    q10: float
    q50: float
    q90: float
    cpu_cores: Optional[float] = None
    ram_gb: Optional[float] = None
    provenance: str = "computed"
    imputed_features_count: int = 0
    imputed_features: list[str] = Field(default_factory=list)
    measured_features: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _ordered(self):
        if not (self.q10 <= self.q50 <= self.q90):
            raise ValueError("quantiles non ordonnés")
        return self


class ProposalType(str, Enum):
    DOWNSIZE_RUNNER = "downsize_runner"
    CHANGE_RUNNER = "change_runner"
    SELECT_TESTS = "select_tests"
    PATCH_DOCKERFILE = "patch_dockerfile"
    PATCH_CACHE = "patch_cache"
    DELAY_JOB = "delay_job"
    SCALE_RUNNERS = "scale_runners"


class ExpectedGain(BaseModel):
    cost_pct: float = 0.0
    time_pct: float = 0.0
    co2_g: float = 0.0


class OptimizationProposal(BaseModel):
    """Contrat A2A envoyé à l'orchestrateur."""
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    trace_id: str = Field(default_factory=lambda: str(uuid4()))
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source_agent: Literal["optimizer"] = "optimizer"
    intent: Literal["optimization_proposal"] = "optimization_proposal"
    proposal_type: ProposalType
    payload: dict[str, Any]
    expected_gain: ExpectedGain
    confidence: float = Field(ge=0, le=1)
    risk: float = Field(ge=0, le=1)
    evidence: list[str] = Field(default_factory=list)
    origin: Literal["llm_rag", "llm_only", "static_rule"] = "llm_rag"

    def is_auto_executable(self, risk_max: float = 0.40, conf_min: float = 0.80) -> bool:
        if self.proposal_type in (ProposalType.PATCH_DOCKERFILE, ProposalType.PATCH_CACHE, ProposalType.CHANGE_RUNNER, ProposalType.DOWNSIZE_RUNNER):
            return False
        return self.risk <= risk_max and self.confidence >= conf_min

    def review_required(self) -> bool:
        """Toute proposition de modification (code, CI/CD, runners, scaling) exige une revue humaine."""
        return True