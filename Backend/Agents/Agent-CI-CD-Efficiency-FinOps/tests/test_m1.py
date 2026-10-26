"""Tests unitaires pour M1 - Duration Predictor."""
import pytest
from schemas import DurationPrediction, JobFeatures, JobType
from modules.duration_predictor.predictor import DurationPredictor, format_duration


@pytest.fixture(scope="module")
def predictor():
    return DurationPredictor()


def test_format_duration():
    assert format_duration(45) == "45 s"
    assert format_duration(125) == "2 min 05 s"
    assert format_duration(3600) == "60 min 00 s"


def test_predict_standard_job(predictor):
    feat = JobFeatures(
        workflow_path=".github/workflows/ci.yml",
        job_type=JobType.TEST,
        event="push",
        branch="main",
        num_jobs=2,
        is_pr=False,
        hist_mean_duration=300.0,
    )
    pred = predictor.predict(feat)
    assert isinstance(pred, DurationPrediction)
    assert pred.q10 <= pred.q50 <= pred.q90
    assert pred.q10 >= 5.0
    assert pred.q90 <= 6 * 3600


def test_predict_with_defaults(predictor):
    # Test avec dictionnaire minimal sans historique
    pred = predictor.predict({"job_type": "build", "branch": "feature/test"})
    assert pred.q10 <= pred.q50 <= pred.q90
    assert pred.q10 > 0


def test_predict_pr_vs_push(predictor):
    push_feat = JobFeatures(job_type=JobType.BUILD, is_pr=False)
    pr_feat = JobFeatures(job_type=JobType.BUILD, is_pr=True)
    pred_push = predictor.predict(push_feat)
    pred_pr = predictor.predict(pr_feat)
    assert pred_push.q50 > 0
    assert pred_pr.q50 > 0
