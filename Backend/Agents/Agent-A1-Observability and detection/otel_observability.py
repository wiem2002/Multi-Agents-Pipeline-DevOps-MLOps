#!/usr/bin/env python3
"""DSO 3 — Module A1 : Observabilité OpenTelemetry, Normalisation & Détection d'Anomalies.

Ce module implémente le composant A1 :
  1. Collecte standardisée OpenTelemetry (Traces, Spans, Métriques, Événements)
  2. Normalisation conforme aux Semantic Conventions OTel (OTLP JSON / W3C TraceContext)
  3. Moteur de Règles & Seuils (Mémoire, Latence p95, Dérive statistique PSI, Dépendances, CI)
  4. Détection automatique et classification d'anomalies
  5. Enrichissement contextuel multi-sources (Git VCS + RAG Mémoire + RAG StackExchange)
  6. Intégration fermée avec SQLite (db.py), l'Agent 1 (Diagnostic) et Streamlit.
"""

import json
import os
import time
import random
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

# OpenTelemetry SDK
from opentelemetry import trace, metrics
from opentelemetry.trace import StatusCode, Status
from opentelemetry.sdk.trace import TracerProvider, ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.metrics import MeterProvider

import db

BASE = Path(__file__).resolve().parent

# -----------------------------------------------------------------------------
# 1. Règles & Seuils d'Observabilité (Threshold Engine)
# -----------------------------------------------------------------------------
DEFAULT_THRESHOLDS = {
    "memory_limit_mib": 3.0,          # Seuil d'allocation mémoire maximale
    "psi_drift_limit": 0.20,          # Seuil de dérive statistique (Population Stability Index)
    "latency_factor_limit": 1.50,     # Facteur max d'augmentation de latence p95 vs baseline (+50%)
    "latency_absolute_delta_ms": 0.3, # Décalage absolu minimal pour déclencher l'alerte
    "flaky_failure_threshold": 1,     # Nombre d'échecs intermittents tolérés
}


class InMemoryOtelExporter(SpanExporter):
    """Exportateur OpenTelemetry en mémoire et persistant en base SQLite / JSONL."""
    def __init__(self, storage_list: List[Dict[str, Any]], jsonl_path: Optional[Path] = None):
        self.storage = storage_list
        self.jsonl_path = jsonl_path

    def export(self, spans: List[ReadableSpan]) -> SpanExportResult:
        for span in spans:
            trace_id_hex = f"{span.context.trace_id:032x}"
            span_id_hex = f"{span.context.span_id:016x}"
            parent_id_hex = f"{span.parent.span_id:016x}" if span.parent else None
            
            # Calcul de la durée en millisecondes
            duration_ms = (span.end_time - span.start_time) / 1_000_000.0 if span.end_time and span.start_time else 0.0

            span_record = {
                "trace_id": trace_id_hex,
                "span_id": span_id_hex,
                "parent_span_id": parent_id_hex,
                "name": span.name,
                "service": span.resource.attributes.get("service.name", "mlservice"),
                "duration_ms": round(duration_ms, 3),
                "status": span.status.status_code.name,
                "status_description": span.status.description or "",
                "attributes": dict(span.attributes or {}),
                "events": [{"name": e.name, "timestamp": e.timestamp, "attributes": dict(e.attributes or {})} for e in span.events],
                "timestamp": datetime.fromtimestamp(span.start_time / 1_000_000_000.0, tz=timezone.utc).isoformat() if span.start_time else datetime.now(timezone.utc).isoformat()
            }
            self.storage.append(span_record)
            if len(self.storage) > 300:
                self.storage.pop(0)

            # Persistance optionnelle dans obs/otel_traces.jsonl
            if self.jsonl_path:
                try:
                    self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
                    with open(self.jsonl_path, "a", encoding="utf-8") as f:
                        f.write(json.dumps(span_record) + "\n")
                except Exception:
                    pass

            # Persistance dans SQLite
            try:
                db.record_otel_span(span_record)
            except Exception:
                pass

        return SpanExportResult.SUCCESS

    def shutdown(self):
        pass


class OtelObservabilityEngine:
    """Moteur central A1 : OpenTelemetry, Détection et Enrichissement."""
    _instance = None

    def __init__(self, workdir: Optional[Path] = None):
        self.workdir = Path(workdir) if workdir else BASE / "ws50"
        self.obs_dir = self.workdir / "obs"
        self.traces_jsonl = self.obs_dir / "otel_traces.jsonl"
        self.recent_spans: List[Dict[str, Any]] = []
        self.thresholds = dict(DEFAULT_THRESHOLDS)

        # Initialisation du Resource OTel
        self.resource = Resource.create({
            "service.name": "mlservice",
            "service.version": "1.0.0",
            "deployment.environment": "production",
            "telemetry.sdk.name": "opentelemetry",
            "telemetry.sdk.language": "python",
            "host.architecture": "x86_64"
        })

        # TracerProvider OpenTelemetry
        self.provider = TracerProvider(resource=self.resource)
        self.exporter = InMemoryOtelExporter(self.recent_spans, self.traces_jsonl)
        self.processor = SimpleSpanProcessor(self.exporter)
        self.provider.add_span_processor(self.processor)
        self.tracer = self.provider.get_tracer("mlservice.observability", "1.0.0")

        # Meter OpenTelemetry
        self.meter_provider = MeterProvider(resource=self.resource)
        self.meter = self.meter_provider.get_meter("mlservice.metrics", "1.0.0")
        
        # Compteurs et jauges
        self.counter_anomalies = self.meter.create_counter(
            "mlservice.anomalies.total",
            description="Nombre total d'anomalies détectées par le moteur de seuils",
            unit="1"
        )

    # -------------------------------------------------------------------------
    # 2. Collecte & Génération de Traces OpenTelemetry
    # -------------------------------------------------------------------------
    def start_trace(self, operation_name: str, attributes: Optional[Dict[str, Any]] = None):
        """Démarre une nouvelle trace / span OpenTelemetry racine."""
        attrs = attributes or {}
        return self.tracer.start_as_current_span(operation_name, attributes=attrs)

    def generate_w3c_traceparent(self, trace_id: str, span_id: str) -> str:
        """Génère l'en-tête W3C standard traceparent pour propagation de contexte."""
        return f"00-{trace_id}-{span_id}-01"

    # -------------------------------------------------------------------------
    # 3. Évaluation des Règles & Seuils (Threshold Engine)
    # -------------------------------------------------------------------------
    def evaluate_rules(self, metrics: Dict[str, Any], checks_info: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Évalue les métriques et contrôles contre les règles & seuils configurés.
        Retourne la liste des anomalies détectées.
        """
        anomalies = []
        checks = checks_info or {}

        # Règle 1 : Seuil pic mémoire (OOM)
        peak_mib = metrics.get("peak_mib")
        if peak_mib is not None:
            limit = self.thresholds["memory_limit_mib"]
            if peak_mib > limit:
                anomalies.append({
                    "rule": "RULE_MEMORY_LIMIT",
                    "failure_type": "memory",
                    "severity": "ERROR",
                    "service": "trainer",
                    "observed_value": peak_mib,
                    "threshold_value": limit,
                    "unit": "MiB",
                    "message": f"OOMKilled: container 'trainer' exceeded {limit:g}MiB memory limit (peak {peak_mib:.1f}MiB)"
                })

        # Règle 2 : Seuil Dérive Statistique (PSI)
        psi = metrics.get("psi")
        if psi is not None:
            limit = self.thresholds["psi_drift_limit"]
            if psi > limit:
                anomalies.append({
                    "rule": "RULE_DATA_DRIFT",
                    "failure_type": "drift",
                    "severity": "ERROR",
                    "service": "feature-store",
                    "observed_value": psi,
                    "threshold_value": limit,
                    "unit": "PSI",
                    "message": f"Data drift detected: PSI={psi:.2f} on model input features (threshold {limit})"
                })

        # Règle 3 : Seuil Régression de Latence p95
        cur_p95 = metrics.get("p95_ms")
        base_p95 = metrics.get("base_p95_ms", 0.16)
        if cur_p95 is not None and base_p95:
            factor = self.thresholds["latency_factor_limit"]
            delta = self.thresholds["latency_absolute_delta_ms"]
            max_allowed = max(factor * base_p95, base_p95 + delta)
            if cur_p95 > max_allowed:
                pct = round((cur_p95 / base_p95 - 1) * 100)
                anomalies.append({
                    "rule": "RULE_LATENCY_P95",
                    "failure_type": "latency",
                    "severity": "ERROR",
                    "service": "api-prod",
                    "observed_value": cur_p95,
                    "threshold_value": max_allowed,
                    "unit": "ms",
                    "message": f"p95 latency up {pct}% ({base_p95:.2f}ms -> {cur_p95:.2f}ms) on api-prod"
                })

        # Règle 4 : Dépendances manquantes (Import Check)
        import_err = checks.get("import_error")
        if import_err:
            anomalies.append({
                "rule": "RULE_IMPORT_INTEGRITY",
                "failure_type": "import",
                "severity": "ERROR",
                "service": "ci",
                "observed_value": import_err,
                "threshold_value": "No missing module",
                "unit": "import",
                "message": f"ImportError: {import_err} at step import-check"
            })

        # Règle 5 : Tests CI Flaky
        flaky_fails = checks.get("flaky_fails", 0)
        test_name = checks.get("flaky_test_name", "test_api")
        if flaky_fails >= self.thresholds["flaky_failure_threshold"]:
            kind = "intermittently" if flaky_fails < 10 else "consistently"
            anomalies.append({
                "rule": "RULE_CI_FLAKY",
                "failure_type": "flaky",
                "severity": "ERROR",
                "service": "ci",
                "observed_value": flaky_fails,
                "threshold_value": 0,
                "unit": "fails/10",
                "message": f"pytest: tests/test_api.py::{test_name} FAILED {kind} ({flaky_fails} of 10 runs)"
            })

        return anomalies

    # -------------------------------------------------------------------------
    # 3.bis Détection Prédictive : EarlyWarning (Tendances & Dérives)
    # -------------------------------------------------------------------------
    def evaluate_early_warnings(self, metrics: Dict[str, Any], checks_info: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Détecte les signaux faibles et tendances avant rupture de seuil SLA.
        Génère les sorties de type EarlyWarning (tendances, dérive).
        """
        warnings = []
        checks = checks_info or {}

        # 1. Tendance de Dérive des données (PSI) en zone d'alerte précoce [0.08, 0.20]
        psi = metrics.get("psi")
        if psi is not None and 0.08 <= psi <= self.thresholds["psi_drift_limit"]:
            risk = "HIGH" if psi >= 0.15 else "MEDIUM"
            warnings.append({
                "warning_id": f"WARN-DRIFT-{uuid.uuid4().hex[:4].upper()}",
                "trend_category": "drift_trend",
                "risk_level": risk,
                "service": "feature-store",
                "leading_indicator": f"Tendance de dérive progressive : PSI={psi:.2f} (approche du seuil critique {self.thresholds['psi_drift_limit']})",
                "observed_metric": psi,
                "threshold_limit": self.thresholds["psi_drift_limit"],
                "trend_slope": round(psi / self.thresholds["psi_drift_limit"], 2),
                "recommended_action": "Réaligner les statistiques de preprocessing et vérifier les bornes de troncature.",
                "timestamp": datetime.now(timezone.utc).isoformat()
            })

        # 2. Tendance de Latence Croissante (Latence p95 en hausse modérée +15% à +45%)
        cur_p95 = metrics.get("p95_ms")
        base_p95 = metrics.get("base_p95_ms", 0.16)
        if cur_p95 is not None and base_p95:
            delta_ratio = cur_p95 / base_p95
            if 1.15 <= delta_ratio <= self.thresholds["latency_factor_limit"]:
                warnings.append({
                    "warning_id": f"WARN-LAT-{uuid.uuid4().hex[:4].upper()}",
                    "trend_category": "latency_creep",
                    "risk_level": "MEDIUM",
                    "service": "api-prod",
                    "leading_indicator": f"Dérive de latence p95 (+{round((delta_ratio - 1) * 100)}%) : {cur_p95:.2f}ms vs baseline {base_p95:.2f}ms",
                    "observed_metric": cur_p95,
                    "threshold_limit": round(self.thresholds["latency_factor_limit"] * base_p95, 2),
                    "trend_slope": round(delta_ratio, 2),
                    "recommended_action": "Optimiser le pipeline de vectorisation ou vérifier la charge réseau.",
                    "timestamp": datetime.now(timezone.utc).isoformat()
                })

        # 3. Saturation Mémoire Progressive [2.2 MiB à 3.0 MiB]
        peak_mib = metrics.get("peak_mib")
        if peak_mib is not None and 2.2 <= peak_mib <= self.thresholds["memory_limit_mib"]:
            warnings.append({
                "warning_id": f"WARN-MEM-{uuid.uuid4().hex[:4].upper()}",
                "trend_category": "memory_saturation_trend",
                "risk_level": "HIGH",
                "service": "trainer",
                "leading_indicator": f"Saturation mémoire imminente : pic à {peak_mib:.1f}MiB ({round(peak_mib / self.thresholds['memory_limit_mib'] * 100)}% du quota)",
                "observed_metric": peak_mib,
                "threshold_limit": self.thresholds["memory_limit_mib"],
                "trend_slope": round(peak_mib / self.thresholds["memory_limit_mib"], 2),
                "recommended_action": "Réduire le batch_size ou activer le checkpointing mémoire.",
                "timestamp": datetime.now(timezone.utc).isoformat()
            })

        # 4. Signaux faibles CI (Flaky intermittent 1 à 2 échecs)
        flaky_fails = checks.get("flaky_fails", 0)
        if 1 <= flaky_fails < 3:
            warnings.append({
                "warning_id": f"WARN-CI-{uuid.uuid4().hex[:4].upper()}",
                "trend_category": "test_intermittency",
                "risk_level": "MEDIUM",
                "service": "ci",
                "leading_indicator": f"Instabilité CI détectée : {flaky_fails} échec(s) sporadique(s) sur 10 exécutions",
                "observed_metric": flaky_fails,
                "threshold_limit": 3.0,
                "trend_slope": round(flaky_fails / 3.0, 2),
                "recommended_action": "Isoler le test ou injecter un seed déterministe pour stabiliser la suite de tests.",
                "timestamp": datetime.now(timezone.utc).isoformat()
            })

        return warnings

    # -------------------------------------------------------------------------
    # 3.ter Ingestion Multi-Sources (8 sources brutes)
    # -------------------------------------------------------------------------
    def load_multi_source_raw_data(self) -> Dict[str, Any]:
        """Collecte et agrège les 8 flux de données brutes selon la spécification A1."""
        raw_bundle = {
            "logs": [],
            "metrics": {},
            "traces": self.recent_spans[-10:],
            "events": [],
            "artifacts": {},
            "code": {},
            "pipelines": {},
            "business_context": {
                "service": "mlservice",
                "tier": "Tier-1 (Mission Critical)",
                "sla_p95_target_ms": 0.50,
                "sla_availability_slo": "99.95%",
                "business_domain": "Scoring Prédictif en Ligne (MLOps Production)"
            }
        }

        # 1. Logs & Événements (events.jsonl)
        events_file = self.obs_dir / "events.jsonl"
        if events_file.exists():
            try:
                lines = [json.loads(l) for l in events_file.read_text(encoding="utf-8").splitlines() if l.strip()]
                raw_bundle["events"] = [e for e in lines if e.get("kind") in ("deployment", "commit")][-10:]
                raw_bundle["logs"] = [e for e in lines if e.get("kind") == "alert"][-10:]
            except Exception:
                pass

        # 2. Métriques actuelles (monitor_state.json)
        state_file = self.obs_dir / "monitor_state.json"
        if state_file.exists():
            try:
                raw_bundle["metrics"] = json.loads(state_file.read_text(encoding="utf-8"))
            except Exception:
                pass

        # 3. Artefacts (configs, model, requirements)
        repo_dir = self.workdir / "mlservice"
        if repo_dir.exists():
            try:
                req_file = repo_dir / "requirements.txt"
                train_cfg = repo_dir / "configs" / "train.yaml"
                raw_bundle["artifacts"] = {
                    "requirements_txt": req_file.read_text(encoding="utf-8") if req_file.exists() else "",
                    "train_yaml": train_cfg.read_text(encoding="utf-8") if train_cfg.exists() else "",
                    "has_reference_features": (self.obs_dir / "reference_features.npy").exists()
                }
            except Exception:
                pass

        # 4. Code & Dépôt Git
        try:
            conn = db.get_connection()
            cur = conn.cursor()
            cur.execute("SELECT sha, author, message, files_changed FROM commits ORDER BY ts DESC LIMIT 5")
            raw_bundle["code"]["recent_commits"] = [dict(r) for r in cur.fetchall()]
            conn.close()
        except Exception:
            pass

        # 5. Pipelines (CI/CD)
        raw_bundle["pipelines"] = {
            "workflow": "ci.yml (actions/checkout@v4, pytest)",
            "runner": "ubuntu-latest",
            "last_ci_run_status": "MONITORED"
        }

        return raw_bundle

    # -------------------------------------------------------------------------
    # 4. Collecte, Normalisation & Détection d'Anomalies avec OpenTelemetry
    # -------------------------------------------------------------------------
    def run_observability_cycle(
        self,
        metrics: Dict[str, Any],
        checks_info: Optional[Dict[str, Any]] = None,
        deployed_commit: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Exécute un cycle complet A1 :
          - OTel Trace & Spans
          - Normalisation OTLP
          - Détection par Règles/Seuils
          - Enrichissement Contextuel Multi-Sources.
        """
        start_ts = time.time()
        trace_id_hex = uuid.uuid4().hex
        span_id_hex = uuid.uuid4().hex[:16]

        with self.tracer.start_as_current_span("mlservice.observability_cycle") as root_span:
            root_span.set_attribute("telemetry.system", "opentelemetry")
            root_span.set_attribute("cycle.triggered_by", "scheduler_or_deploy")
            if deployed_commit:
                root_span.set_attribute("vcs.commit.id", deployed_commit.get("sha", "unknown"))
                root_span.set_attribute("vcs.commit.author", deployed_commit.get("author", "unknown"))
                root_span.set_attribute("vcs.commit.message", deployed_commit.get("message", "unknown"))

            # 1. Évaluation des règles
            anomalies = self.evaluate_rules(metrics, checks_info)

            # 2. Enregistrement des spans enfants par sous-système
            with self.tracer.start_as_current_span("mlservice.checks.inference") as s_inf:
                s_inf.set_attribute("metric.p95_ms", metrics.get("p95_ms", 0.0))
                s_inf.set_attribute("threshold.factor", self.thresholds["latency_factor_limit"])

            with self.tracer.start_as_current_span("mlservice.checks.feature_store") as s_fs:
                s_fs.set_attribute("metric.psi", metrics.get("psi", 0.0))
                s_fs.set_attribute("threshold.psi", self.thresholds["psi_drift_limit"])

            with self.tracer.start_as_current_span("mlservice.checks.trainer") as s_tr:
                s_tr.set_attribute("metric.peak_mib", metrics.get("peak_mib", 0.0))
                s_tr.set_attribute("threshold.peak_mib", self.thresholds["memory_limit_mib"])

            # 3. Traitement des anomalies détectées
            normalized_anomalies = []
            for anom in anomalies:
                self.counter_anomalies.add(1, {"rule": anom["rule"], "service": anom["service"]})
                
                # Marquer le span en ERROR
                root_span.set_status(Status(StatusCode.ERROR, anom["message"]))
                root_span.add_event("anomaly_detected", {
                    "rule.name": anom["rule"],
                    "rule.observed": str(anom["observed_value"]),
                    "rule.threshold": str(anom["threshold_value"]),
                    "service": anom["service"]
                })

                anom_record = {
                    "anomaly_id": f"ANO-{uuid.uuid4().hex[:6].upper()}",
                    "trace_id": trace_id_hex,
                    "span_id": span_id_hex,
                    "w3c_traceparent": self.generate_w3c_traceparent(trace_id_hex, span_id_hex),
                    "rule": anom["rule"],
                    "failure_type": anom["failure_type"],
                    "severity": anom["severity"],
                    "service": anom["service"],
                    "message": anom["message"],
                    "observed_value": anom["observed_value"],
                    "threshold_value": anom["threshold_value"],
                    "unit": anom["unit"],
                    "timestamp": datetime.now(timezone.utc).isoformat()
                }

                # 4. Enrichissement de Contexte Multi-Sources
                enriched = self.enrich_context(anom_record, deployed_commit)
                anom_record["context"] = enriched
                anom_record["event_type"] = "AnomalyEvent"
                normalized_anomalies.append(anom_record)

                # Persistance en base SQLite
                try:
                    db.record_otel_anomaly(anom_record)
                except Exception:
                    pass

            # 4.bis Détection prédictive : EarlyWarnings (Tendances, Dérive)
            early_warnings = self.evaluate_early_warnings(metrics, checks_info)
            for warn in early_warnings:
                try:
                    db.record_otel_early_warning(warn)
                except Exception:
                    pass

        return {
            "cycle_duration_ms": round((time.time() - start_ts) * 1000, 2),
            "trace_id": trace_id_hex,
            "span_id": span_id_hex,
            "w3c_traceparent": self.generate_w3c_traceparent(trace_id_hex, span_id_hex),
            "telemetry_format": "OpenTelemetry OTLP / W3C",
            "thresholds_evaluated": self.thresholds,
            "metrics_observed": metrics,
            "anomalies_count": len(normalized_anomalies),
            "anomalies": normalized_anomalies,      # Sortie 1 : AnomalyEvent (contexte enrichi)
            "early_warnings_count": len(early_warnings),
            "early_warnings": early_warnings        # Sortie 2 : EarlyWarning (tendances, dérive)
        }

    # -------------------------------------------------------------------------
    # 5. Enrichissement de Contexte (Multi-Sources : Git + RAG Mémoire + RAG KB)
    # -------------------------------------------------------------------------
    def enrich_context(self, anomaly: Dict[str, Any], deployed_commit: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Enrichit l'anomalie OpenTelemetry avec :
           - Métadonnées VCS / Git
           - Contexte RAG Mémoire (incidents résolus similaires)
           - Contexte RAG Base Technique (StackExchange)
        """
        context = {
            "telemetry_source": "OpenTelemetry SDK (Python 1.45.1)",
            "service": anomaly["service"],
            "severity": anomaly["severity"],
            "rule_violated": anomaly["rule"],
            "git_context": None,
            "rag_memory_past_incidents": [],
            "rag_kb_technical_solutions": []
        }

        # 1. Contexte Git
        if deployed_commit:
            context["git_context"] = {
                "sha": deployed_commit.get("sha"),
                "author": deployed_commit.get("author"),
                "message": deployed_commit.get("message"),
                "files_changed": deployed_commit.get("files", []),
                "diff_summary": (deployed_commit.get("diff", "")[:400] + "...") if deployed_commit.get("diff") else None
            }

        # 2. Contexte RAG Mémoire (incidents passés résolus similaires)
        try:
            conn = db.get_connection()
            cur = conn.cursor()
            cur.execute("""
                SELECT i.incident_id, i.failure_type, i.root_cause, i.culprit_sha, a.text as alert_text
                FROM incidents i
                JOIN alerts a ON i.alert_id = a.alert_id
                WHERE i.failure_type = ?
                ORDER BY i.incident_id DESC LIMIT 2
            """, (anomaly["failure_type"],))
            past = [dict(r) for r in cur.fetchall()]
            context["rag_memory_past_incidents"] = past
        except Exception:
            pass

        # 3. Contexte RAG StackExchange
        try:
            conn = db.get_connection()
            cur = conn.cursor()
            cur.execute("""
                SELECT id, category, question, explanation_and_fix, url
                FROM kb_errors
                WHERE category = ? OR question LIKE ?
                ORDER BY votes DESC LIMIT 2
            """, (anomaly["failure_type"], f"%{anomaly['failure_type']}%"))
            kb = [dict(r) for r in cur.fetchall()]
            context["rag_kb_technical_solutions"] = kb
        except Exception:
            pass

        return context


# Instance singleton globale
OTEL_ENGINE = OtelObservabilityEngine()


def get_engine() -> OtelObservabilityEngine:
    return OTEL_ENGINE
