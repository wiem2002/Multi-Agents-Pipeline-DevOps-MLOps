"""M1 - Duration Predictor (Inference & API)
Charge le modèle LightGBM quantiles et prédit la durée d'un job CI (q10, q50, q90).
Usage CLI :
  python -m modules.duration_predictor.predictor --workflow .github/workflows/ci.yml --job-type test --num-jobs 2
"""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
from typing import Any, Union
import joblib, numpy as np, pandas as pd

from schemas import DurationPrediction, JobFeatures, JobType

DEFAULT_MODEL_PATH = Path("data/models/duration_lgbm.joblib")

# Médianes de repli par job_type (en secondes) si aucun historique n'est fourni
JOB_TYPE_MEDIANS = {
    JobType.BUILD.value: 280.0,
    JobType.TEST.value: 320.0,
    JobType.LINT.value: 120.0,
    JobType.DEPLOY.value: 180.0,
    JobType.DOCKER.value: 360.0,
    JobType.OTHER.value: 240.0,
}


def format_duration(seconds: float) -> str:
    """Formatte une durée en secondes en texte lisible (ex: 4 min 12 s)."""
    m, s = divmod(int(round(seconds)), 60)
    if m == 0:
        return f"{s} s"
    return f"{m} min {s:02d} s"


class DurationPredictor:
    def __init__(self, model_path: Union[str, Path] = DEFAULT_MODEL_PATH):
        self.model_path = Path(model_path)
        if not self.model_path.exists():
            raise FileNotFoundError(
                f"Modèle M1 introuvable à {self.model_path}. "
                "Exécutez d'abord: python -m modules.duration_predictor.train"
            )
        data = joblib.load(self.model_path)
        self.models = data["models"]
        self.wf_vocab = data["wf_vocab"]
        self.cat_levels = data["cat_levels"]
        self.num_cols = data["num"]
        self.cat_cols = data["cat"]

    def _prepare_features(self, feat_dict: dict[str, Any]) -> pd.DataFrame:
        """Prépare un dictionnaire de features pour l'inférence LightGBM."""
        jt = feat_dict.get("job_type", "other")
        if isinstance(jt, JobType):
            jt = jt.value
        default_hist = JOB_TYPE_MEDIANS.get(str(jt).lower(), 240.0)

        hist_mean = feat_dict.get("hist_mean_duration")
        if hist_mean is None or pd.isna(hist_mean):
            hist_mean = default_hist
        hist_mean = float(hist_mean)

        hist_med = feat_dict.get("hist_median_duration")
        if hist_med is None or pd.isna(hist_med):
            hist_med = hist_mean

        lag1 = feat_dict.get("lag1_duration")
        if lag1 is None or pd.isna(lag1):
            lag1 = hist_mean

        lag2 = feat_dict.get("lag2_duration")
        if lag2 is None or pd.isna(lag2):
            lag2 = lag1

        branch = str(feat_dict.get("branch", "main"))
        branch_kind = "default" if branch.lower() in ("main", "master") else "other"

        wf_path = str(feat_dict.get("workflow_path") or "rare")
        if wf_path not in self.wf_vocab:
            wf_path = "rare"

        row = {
            "num_jobs": int(feat_dict.get("num_jobs", 1)),
            "run_attempt": int(feat_dict.get("run_attempt", 1)),
            "is_pr": int(bool(feat_dict.get("is_pr", False))),
            "hist_mean_duration": hist_mean,
            "hist_std_duration": float(feat_dict.get("hist_std_duration", 0.0)),
            "hist_fail_rate": float(feat_dict.get("hist_fail_rate", 0.0)),
            "hist_median_duration": float(hist_med),
            "lag1_duration": float(lag1),
            "lag2_duration": float(lag2),
            "n_prev_runs": int(feat_dict.get("n_prev_runs", 0)),
            "repo_hist_mean": float(feat_dict.get("repo_hist_mean", hist_mean)),
            "repo_n_prev": int(feat_dict.get("repo_n_prev", 0)),
            "fname_hist_mean": float(feat_dict.get("fname_hist_mean", hist_mean)),
            "commit_size": int(feat_dict.get("commit_size", 0)),
            "files_changed": int(feat_dict.get("files_changed", 0)),
            "job_type": str(jt),
            "event": str(feat_dict.get("event", "push")),
            "branch_kind": branch_kind,
            "workflow_path": wf_path,
        }

        df = pd.DataFrame([row])
        for c in self.cat_cols:
            df[c] = pd.Categorical(df[c], categories=self.cat_levels[c])

        return df[self.num_cols + self.cat_cols]

    def predict(self, features: Union[JobFeatures, dict[str, Any]]) -> DurationPrediction:
        """Prédit la durée (q10, q50, q90) pour un ensemble de features."""
        if isinstance(features, JobFeatures):
            feat_dict = features.model_dump()
        else:
            feat_dict = dict(features)

        X = self._prepare_features(feat_dict)
        preds = [self.models[q].predict(X)[0] for q in (0.1, 0.5, 0.9)]
        preds_sorted = np.sort(preds)
        seconds = np.expm1(preds_sorted)

        # Garantir un minimum physique de 5 secondes
        q10, q50, q90 = [float(np.clip(s, 5.0, 6 * 3600)) for s in seconds]

        # Garantir l'ordre strict
        if q50 < q10:
            q50 = q10
        if q90 < q50:
            q90 = q50

        return DurationPrediction(
            q10=round(q10, 1),
            q50=round(q50, 1),
            q90=round(q90, 1),
            cpu_cores=float(X["num_jobs"].iloc[0]) if "num_jobs" in X else None,
            ram_gb=None,
        )


def main():
    ap = argparse.ArgumentParser(description="M1 Duration Predictor - Inférence de durée de CI")
    ap.add_argument("--workflow", type=str, default=".github/workflows/ci.yml", help="Chemin du workflow")
    ap.add_argument("--job-type", type=str, default="test", choices=["build", "test", "lint", "deploy", "docker", "other"])
    ap.add_argument("--event", type=str, default="push", help="Type d'événement (push, pull_request, schedule)")
    ap.add_argument("--branch", type=str, default="main", help="Nom de la branche")
    ap.add_argument("--num-jobs", type=int, default=1, help="Nombre de jobs dans le run")
    ap.add_argument("--is-pr", action="store_true", help="Le run provient d'une pull request")
    ap.add_argument("--hist-mean", type=float, default=None, help="Durée moyenne historique (secondes)")
    ap.add_argument("--commit-size", type=int, default=0, help="Nombre de lignes modifiées dans le commit")
    ap.add_argument("--files-changed", type=int, default=0, help="Nombre de fichiers modifiés")
    ap.add_argument("--model-path", type=str, default=str(DEFAULT_MODEL_PATH), help="Chemin du modèle joblib")
    ap.add_argument("--out", type=str, default=None, help="Fichier JSON où exporter le résultat")
    args = ap.parse_args()

    predictor = DurationPredictor(args.model_path)
    job_feat = JobFeatures(
        workflow_path=args.workflow,
        job_type=JobType(args.job_type),
        event=args.event,
        branch=args.branch,
        num_jobs=args.num_jobs,
        is_pr=args.is_pr,
        hist_mean_duration=args.hist_mean,
        commit_size=args.commit_size,
        files_changed=args.files_changed,
    )

    pred = predictor.predict(job_feat)

    output = {
        "status": "success",
        "input_features": {
            "workflow_path": args.workflow,
            "job_type": args.job_type,
            "event": args.event,
            "branch": args.branch,
            "num_jobs": args.num_jobs,
            "is_pr": args.is_pr,
            "hist_mean_duration_s": args.hist_mean,
        },
        "prediction_seconds": {
            "q10_optimistic": pred.q10,
            "q50_median": pred.q50,
            "q90_pessimistic": pred.q90,
        },
        "prediction_human": {
            "q10": format_duration(pred.q10),
            "q50": format_duration(pred.q50),
            "q90": format_duration(pred.q90),
            "summary": f"Entre {format_duration(pred.q10)} et {format_duration(pred.q90)} (médiane : {format_duration(pred.q50)})",
        },
        "interval_width_seconds": round(pred.q90 - pred.q10, 1),
        "confidence_assessment": (
            "Intervalle calibré à ~80% de couverture empirique. "
            "Recommandé pour dimensionnement des runners (M2) et ordonnancement carbone (M6)."
        ),
    }

    formatted_json = json.dumps(output, indent=2, ensure_ascii=False)
    print(formatted_json)

    if args.out:
        Path(args.out).write_text(formatted_json, encoding="utf-8")
        print(f"\n[Info] Prédiction sauvegardée dans {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
