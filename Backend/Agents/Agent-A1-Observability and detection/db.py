#!/usr/bin/env python3
"""DSO 3 — Module Base de Données Unifiée (SQLite + Mémoire Vectorielle + Quota Tracker).

Regroupe et structure l'ensemble des données du système :
  - commits : historique git, diffs, fichiers, auteurs
  - alerts : alertes reçues du système de supervision
  - incidents : post-mortems résolus (vérité terrain pour l'évaluation)
  - kb_errors : base d'erreurs externe (StackExchange)
  - agent2_memory : mémoire des correctifs vérifiés en bac à sable
  - llm_cache : cache strict des requêtes/réponses LLM
  - quota_tracker : compteur d'appels journaliers (garde-fou STRICT max 20)
  - finetune_experiments : registre des expérimentations de fine-tuning LoRA
"""

import json
import os
import sqlite3
import hashlib
from datetime import datetime, date
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "agent1_observability_detection.db"
if not DB_PATH.exists() and (BASE / "observability_detection.db").exists():
    import shutil
    shutil.copy(BASE / "observability_detection.db", DB_PATH)
MAX_DAILY_QUOTA = 20  # Garde-fou strict demandé par l'utilisateur


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def init_db(db_path: Optional[Path] = None) -> None:
    """Initialise le schéma relationnel complet dans SQLite."""
    conn = get_connection(db_path)
    with conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS commits (
            sha TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            author TEXT NOT NULL,
            message TEXT NOT NULL,
            files_changed TEXT NOT NULL,
            diff TEXT,
            repo_source TEXT DEFAULT 'simulation'
        );

        CREATE TABLE IF NOT EXISTS alerts (
            alert_id TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            service TEXT NOT NULL,
            text TEXT NOT NULL,
            severity TEXT DEFAULT 'ERROR',
            status TEXT DEFAULT 'unresolved'
        );

        CREATE TABLE IF NOT EXISTS incidents (
            incident_id INTEGER PRIMARY KEY,
            alert_id TEXT NOT NULL,
            failure_type TEXT NOT NULL,
            culprit_sha TEXT NOT NULL,
            fix_sha TEXT,
            root_cause TEXT NOT NULL,
            ts_culprit TEXT,
            ts_alert TEXT,
            ts_fix TEXT,
            FOREIGN KEY (alert_id) REFERENCES alerts(alert_id),
            FOREIGN KEY (culprit_sha) REFERENCES commits(sha)
        );

        CREATE TABLE IF NOT EXISTS kb_errors (
            id TEXT PRIMARY KEY,
            source TEXT DEFAULT 'stackexchange',
            category TEXT NOT NULL,
            tags TEXT,
            votes INTEGER DEFAULT 0,
            signature TEXT NOT NULL,
            question TEXT NOT NULL,
            details TEXT,
            explanation_and_fix TEXT NOT NULL,
            url TEXT,
            site TEXT
        );

        CREATE TABLE IF NOT EXISTS agent2_memory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_id TEXT NOT NULL,
            alert_text TEXT NOT NULL,
            failure_type TEXT NOT NULL,
            strategy TEXT NOT NULL,
            fix_summary TEXT NOT NULL,
            culprit_sha TEXT,
            culprit_message TEXT,
            diff_applied TEXT,
            verified INTEGER DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS llm_cache (
            cache_key TEXT PRIMARY KEY,
            backend TEXT NOT NULL,
            model TEXT NOT NULL,
            prompt_hash TEXT NOT NULL,
            prompt_text TEXT,
            response_json TEXT NOT NULL,
            tokens_used INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS quota_tracker (
            call_date TEXT PRIMARY KEY,
            calls_count INTEGER DEFAULT 0,
            max_limit INTEGER DEFAULT 20,
            last_call_ts TEXT
        );

        CREATE TABLE IF NOT EXISTS finetune_experiments (
            exp_id TEXT PRIMARY KEY,
            base_model TEXT NOT NULL,
            strategy_target TEXT NOT NULL,
            train_samples INTEGER NOT NULL,
            val_samples INTEGER NOT NULL,
            lora_r INTEGER DEFAULT 16,
            lora_alpha INTEGER DEFAULT 32,
            learning_rate REAL DEFAULT 0.0002,
            epochs INTEGER DEFAULT 3,
            train_loss REAL,
            val_json_valid REAL,
            val_strategy_acc REAL,
            status TEXT DEFAULT 'ready',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS postmortems (
            postmortem_id INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_id TEXT NOT NULL,
            incident_title TEXT NOT NULL,
            severity TEXT DEFAULT 'P1',
            service TEXT NOT NULL,
            culprit_sha TEXT,
            culprit_author TEXT,
            failure_type TEXT NOT NULL,
            mttd_seconds REAL,
            mttr_seconds REAL,
            executive_summary TEXT NOT NULL,
            root_cause TEXT NOT NULL,
            five_whys TEXT NOT NULL,
            action_items TEXT NOT NULL,
            markdown_content TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS immunity_tests (
            test_id INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_id TEXT NOT NULL,
            test_name TEXT NOT NULL,
            failure_type TEXT NOT NULL,
            test_code TEXT NOT NULL,
            verified_fails_before INTEGER DEFAULT 1,
            verified_passes_after INTEGER DEFAULT 1,
            status TEXT DEFAULT 'verified',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS otel_spans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trace_id TEXT NOT NULL,
            span_id TEXT NOT NULL,
            parent_span_id TEXT,
            name TEXT NOT NULL,
            service TEXT NOT NULL,
            duration_ms REAL,
            status TEXT NOT NULL,
            status_description TEXT,
            attributes TEXT,
            events TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS otel_anomalies (
            anomaly_id TEXT PRIMARY KEY,
            trace_id TEXT NOT NULL,
            span_id TEXT NOT NULL,
            rule TEXT NOT NULL,
            failure_type TEXT NOT NULL,
            severity TEXT DEFAULT 'ERROR',
            service TEXT NOT NULL,
            message TEXT NOT NULL,
            observed_value TEXT,
            threshold_value TEXT,
            unit TEXT,
            context_json TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS otel_early_warnings (
            warning_id TEXT PRIMARY KEY,
            trend_category TEXT NOT NULL,
            risk_level TEXT DEFAULT 'MEDIUM',
            service TEXT NOT NULL,
            leading_indicator TEXT NOT NULL,
            observed_metric REAL,
            threshold_limit REAL,
            trend_slope REAL,
            recommended_action TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_commits_ts ON commits(ts);
        CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts(ts);
        CREATE INDEX IF NOT EXISTS idx_kb_category ON kb_errors(category);
        CREATE INDEX IF NOT EXISTS idx_kb_signature ON kb_errors(signature);
        CREATE INDEX IF NOT EXISTS idx_mem_type ON agent2_memory(failure_type);
        CREATE INDEX IF NOT EXISTS idx_pm_alert ON postmortems(alert_id);
        CREATE INDEX IF NOT EXISTS idx_test_alert ON immunity_tests(alert_id);
        CREATE INDEX IF NOT EXISTS idx_otel_trace ON otel_spans(trace_id);
        CREATE INDEX IF NOT EXISTS idx_otel_anom_trace ON otel_anomalies(trace_id);
        """)
    conn.close()


# ----------------------------------------------------------------------------- Quota Tracker (Strict < 20)
def check_quota(max_limit: int = MAX_DAILY_QUOTA) -> Dict[str, Any]:
    """Vérifie l'utilisation du quota journalier avec SQLite."""
    today = date.today().isoformat()
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT calls_count, max_limit, last_call_ts FROM quota_tracker WHERE call_date = ?", (today,))
        row = cur.fetchone()
        if not row:
            with conn:
                cur.execute("INSERT INTO quota_tracker (call_date, calls_count, max_limit, last_call_ts) VALUES (?, 0, ?, ?)",
                            (today, max_limit, datetime.now().isoformat()))
            calls = 0
            limit = max_limit
            last = None
        else:
            calls = row["calls_count"]
            limit = row["max_limit"]
            last = row["last_call_ts"]
        
        remaining = max(0, limit - calls)
        can_call = remaining > 0
        return {
            "date": today,
            "calls_count": calls,
            "max_limit": limit,
            "remaining": remaining,
            "can_call": can_call,
            "last_call_ts": last
        }
    finally:
        conn.close()


def increment_quota(max_limit: int = MAX_DAILY_QUOTA) -> bool:
    """Incrémente le compteur d'appels LLM journalier. Retourne False si le quota est dépassé."""
    today = date.today().isoformat()
    conn = get_connection()
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("SELECT calls_count, max_limit FROM quota_tracker WHERE call_date = ?", (today,))
            row = cur.fetchone()
            if not row:
                cur.execute("INSERT INTO quota_tracker (call_date, calls_count, max_limit, last_call_ts) VALUES (?, 1, ?, ?)",
                            (today, max_limit, datetime.now().isoformat()))
                return True
            if row["calls_count"] >= row["max_limit"]:
                return False
            cur.execute("UPDATE quota_tracker SET calls_count = calls_count + 1, last_call_ts = ? WHERE call_date = ?",
                        (datetime.now().isoformat(), today))
            return True
    finally:
        conn.close()


def reset_daily_quota(for_date: Optional[str] = None) -> None:
    """Réinitialise le compteur d'appels (par exemple pour tests ou nouveau jour)."""
    target = for_date or date.today().isoformat()
    conn = get_connection()
    try:
        with conn:
            conn.execute("UPDATE quota_tracker SET calls_count = 0 WHERE call_date = ?", (target,))
    finally:
        conn.close()


# ----------------------------------------------------------------------------- Ingestion & Synchronisation
def sync_from_jsonl(workdir: Optional[Path] = None, kb_path: Optional[Path] = None) -> Dict[str, int]:
    """Importe et synchronise les données des fichiers existants (events, incidents, kb, memory, cache) vers SQLite."""
    init_db()
    wd = workdir or BASE / "ws50"
    obs = wd / "obs"
    kb_file = kb_path or BASE / "kb_errors.jsonl"
    counts = dict(commits=0, alerts=0, incidents=0, kb_errors=0, agent2_memory=0, llm_cache=0)
    conn = get_connection()

    try:
        # 1. Events (commits + alerts)
        events_file = obs / "events.jsonl"
        if events_file.exists():
            repo_file = obs / "repo_path.txt"
            repo = Path(repo_file.read_text().strip()) if repo_file.exists() else wd / "mlservice"
            
            with open(events_file, "r", encoding="utf-8") as f:
                lines = [json.loads(line) for line in f if line.strip()]
            
            with conn:
                for ev in lines:
                    if ev["kind"] == "deployment":
                        sha = ev["commit"]
                        # Vérifier si déjà présent
                        cur = conn.cursor()
                        cur.execute("SELECT sha FROM commits WHERE sha = ?", (sha,))
                        if not cur.fetchone():
                            cur.execute("""
                                INSERT OR REPLACE INTO commits (sha, ts, author, message, files_changed, diff, repo_source)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                            """, (
                                sha,
                                ev.get("ts", ""),
                                ev.get("author", "dev"),
                                ev.get("payload", ""),
                                json.dumps(ev.get("files", [])),
                                ev.get("diff", ""),
                                str(repo.name)
                            ))
                            counts["commits"] += 1
                    elif ev["kind"] == "alert":
                        cur = conn.cursor()
                        cur.execute("SELECT alert_id FROM alerts WHERE alert_id = ?", (ev["alert_id"],))
                        if not cur.fetchone():
                            cur.execute("""
                                INSERT OR REPLACE INTO alerts (alert_id, ts, service, text, severity, status)
                                VALUES (?, ?, ?, ?, ?, ?)
                            """, (
                                ev["alert_id"],
                                ev.get("ts", ""),
                                ev.get("service", "api"),
                                ev.get("payload", ""),
                                "ERROR",
                                "unresolved"
                            ))
                            counts["alerts"] += 1

        # 2. Incidents (post-mortems)
        incidents_file = obs / "incidents.json"
        if incidents_file.exists():
            with open(incidents_file, "r", encoding="utf-8") as f:
                incs = json.load(f)
            with conn:
                for inc in incs:
                    cur = conn.cursor()
                    cur.execute("SELECT incident_id FROM incidents WHERE incident_id = ?", (inc["incident"],))
                    if not cur.fetchone():
                        cur.execute("""
                            INSERT OR REPLACE INTO incidents 
                            (incident_id, alert_id, failure_type, culprit_sha, fix_sha, root_cause, ts_culprit, ts_alert, ts_fix)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            inc["incident"],
                            inc["alert_id"],
                            inc.get("type", "unknown"),
                            inc["culprit_sha"],
                            inc.get("fix_sha"),
                            inc.get("root_cause", ""),
                            inc.get("ts_culprit"),
                            inc.get("ts_alert"),
                            inc.get("ts_fix")
                        ))
                        counts["incidents"] += 1

        # 3. KB Errors (StackExchange)
        if kb_file.exists():
            with conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) as cnt FROM kb_errors")
                existing = cur.fetchone()["cnt"]
                if existing < 100:  # Seulement si vide ou incomplet
                    with open(kb_file, "r", encoding="utf-8") as f:
                        for line in f:
                            if not line.strip():
                                continue
                            try:
                                item = json.loads(line)
                                cur.execute("""
                                    INSERT OR IGNORE INTO kb_errors 
                                    (id, source, category, tags, votes, signature, question, details, explanation_and_fix, url, site)
                                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    item.get("id"),
                                    item.get("source", "stackexchange"),
                                    item.get("category", "autre"),
                                    json.dumps(item.get("tags", [])),
                                    item.get("votes", 0),
                                    item.get("signature", item.get("question", "")),
                                    item.get("question", ""),
                                    item.get("details", ""),
                                    item.get("explanation_and_fix", ""),
                                    item.get("url", ""),
                                    item.get("site", "datascience.stackexchange.com")
                                ))
                                counts["kb_errors"] += 1
                            except Exception:
                                continue

        # 4. Agent 2 Memory (learned fixes)
        mem_file = obs / "agent2_memory.jsonl"
        if mem_file.exists():
            with conn:
                with open(mem_file, "r", encoding="utf-8") as f:
                    for line in f:
                        if not line.strip():
                            continue
                        try:
                            m = json.loads(line)
                            cur = conn.cursor()
                            cur.execute("SELECT id FROM agent2_memory WHERE alert_id = ? AND culprit_sha = ?",
                                        (m.get("alert_id"), m.get("culprit_sha", "")))
                            if not cur.fetchone():
                                cur.execute("""
                                    INSERT INTO agent2_memory 
                                    (alert_id, alert_text, failure_type, strategy, fix_summary, culprit_sha, culprit_message, diff_applied, verified, created_at)
                                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """, (
                                    m.get("alert_id", ""),
                                    m.get("alert_text", ""),
                                    m.get("failure_type", "unknown"),
                                    m.get("strategy", "revert"),
                                    m.get("fix_summary", ""),
                                    m.get("culprit_sha", ""),
                                    m.get("culprit_message", ""),
                                    m.get("diff", ""),
                                    1 if m.get("verified", True) else 0,
                                    datetime.now().isoformat()
                                ))
                                counts["agent2_memory"] += 1
                        except Exception:
                            continue

        # 5. LLM Cache
        for cache_candidate in [obs / "llm_cache_gemini.jsonl", obs / "llm_cache_claude.jsonl"]:
            if cache_candidate.exists():
                backend_name = "gemini" if "gemini" in cache_candidate.name else "claude"
                with conn:
                    with open(cache_candidate, "r", encoding="utf-8") as f:
                        for line in f:
                            if not line.strip():
                                continue
                            try:
                                c = json.loads(line)
                                k = c.get("k", "")
                                v = c.get("v", "")
                                cur = conn.cursor()
                                cur.execute("SELECT cache_key FROM llm_cache WHERE cache_key = ?", (k,))
                                if not cur.fetchone():
                                    cur.execute("""
                                        INSERT INTO llm_cache (cache_key, backend, model, prompt_hash, prompt_text, response_json, created_at)
                                        VALUES (?, ?, ?, ?, ?, ?, ?)
                                    """, (k, backend_name, "cached", k, "", v, datetime.now().isoformat()))
                                    counts["llm_cache"] += 1
                            except Exception:
                                continue

    finally:
        conn.close()

    return counts


# ----------------------------------------------------------------------------- Requêtes utiles pour l'UI et les agents
def get_stats() -> Dict[str, Any]:
    """Retourne les statistiques globales de la base de données."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        stats = {}
        for table in ["commits", "alerts", "incidents", "kb_errors", "agent2_memory", "postmortems", "immunity_tests", "otel_spans", "otel_anomalies", "otel_early_warnings", "llm_cache", "finetune_experiments"]:
            try:
                cur.execute(f"SELECT COUNT(*) as c FROM {table}")
                stats[table] = cur.fetchone()["c"]
            except Exception:
                stats[table] = 0
        quota = check_quota()
        stats["quota"] = quota
        stats["db_size_kb"] = round(DB_PATH.stat().st_size / 1024, 1) if DB_PATH.exists() else 0
        return stats
    finally:
        conn.close()


def query_table(table_name: str, limit: int = 50, offset: int = 0, search: Optional[str] = None) -> List[Dict[str, Any]]:
    """Récupère des enregistrements paginés d'une table avec recherche optionnelle."""
    allowed = [
        "commits", "alerts", "incidents", "kb_errors", "agent2_memory",
        "postmortems", "immunity_tests", "otel_spans", "otel_anomalies",
        "otel_early_warnings", "llm_cache", "quota_tracker", "finetune_experiments"
    ]
    if table_name not in allowed:
        raise ValueError(f"Table non autorisée : {table_name}")
    conn = get_connection()
    try:
        cur = conn.cursor()
        if search:
            s = f"%{search}%"
            if table_name == "kb_errors":
                cur.execute("SELECT * FROM kb_errors WHERE question LIKE ? OR explanation_and_fix LIKE ? OR category LIKE ? LIMIT ? OFFSET ?",
                            (s, s, s, limit, offset))
            elif table_name == "alerts":
                cur.execute("SELECT * FROM alerts WHERE text LIKE ? OR service LIKE ? OR alert_id LIKE ? LIMIT ? OFFSET ?",
                            (s, s, s, limit, offset))
            elif table_name == "commits":
                cur.execute("SELECT * FROM commits WHERE message LIKE ? OR sha LIKE ? OR author LIKE ? LIMIT ? OFFSET ?",
                            (s, s, s, limit, offset))
            elif table_name == "agent2_memory":
                cur.execute("SELECT * FROM agent2_memory WHERE alert_text LIKE ? OR fix_summary LIKE ? OR failure_type LIKE ? LIMIT ? OFFSET ?",
                            (s, s, s, limit, offset))
            elif table_name == "postmortems":
                cur.execute("SELECT * FROM postmortems WHERE alert_id LIKE ? OR incident_title LIKE ? OR root_cause LIKE ? LIMIT ? OFFSET ?",
                            (s, s, s, limit, offset))
            elif table_name == "immunity_tests":
                cur.execute("SELECT * FROM immunity_tests WHERE alert_id LIKE ? OR test_name LIKE ? OR test_code LIKE ? LIMIT ? OFFSET ?",
                            (s, s, s, limit, offset))
            elif table_name == "otel_spans":
                cur.execute("SELECT * FROM otel_spans WHERE trace_id LIKE ? OR name LIKE ? OR service LIKE ? LIMIT ? OFFSET ?",
                            (s, s, s, limit, offset))
            elif table_name == "otel_anomalies":
                cur.execute("SELECT * FROM otel_anomalies WHERE anomaly_id LIKE ? OR rule LIKE ? OR message LIKE ? OR service LIKE ? LIMIT ? OFFSET ?",
                            (s, s, s, s, limit, offset))
            elif table_name == "otel_early_warnings":
                cur.execute("SELECT * FROM otel_early_warnings WHERE warning_id LIKE ? OR leading_indicator LIKE ? OR service LIKE ? LIMIT ? OFFSET ?",
                            (s, s, s, limit, offset))
            else:
                cur.execute(f"SELECT * FROM {table_name} LIMIT ? OFFSET ?", (limit, offset))
        else:
            cur.execute(f"SELECT * FROM {table_name} LIMIT ? OFFSET ?", (limit, offset))
        return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def save_postmortem(alert_id: str, incident_title: str, severity: str, service: str,
                    culprit_sha: str, culprit_author: str, failure_type: str,
                    mttd_seconds: float, mttr_seconds: float, executive_summary: str,
                    root_cause: str, five_whys: str, action_items: str, markdown_content: str) -> int:
    """Enregistre un rapport Post-Mortem SRE dans la base de données."""
    conn = get_connection()
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO postmortems 
                (alert_id, incident_title, severity, service, culprit_sha, culprit_author, failure_type,
                 mttd_seconds, mttr_seconds, executive_summary, root_cause, five_whys, action_items, markdown_content, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                alert_id, incident_title, severity, service, culprit_sha, culprit_author, failure_type,
                mttd_seconds, mttr_seconds, executive_summary, root_cause, five_whys, action_items, markdown_content,
                datetime.now().isoformat()
            ))
            return cur.lastrowid
    finally:
        conn.close()


def get_postmortems(limit: int = 20) -> List[Dict[str, Any]]:
    """Récupère les derniers Post-Mortems générés."""
    return query_table("postmortems", limit=limit, offset=0)


def save_immunity_test(alert_id: str, test_name: str, failure_type: str, test_code: str,
                       verified_fails_before: bool = True, verified_passes_after: bool = True,
                       status: str = "verified") -> int:
    """Enregistre un test de non-régression (synthèse d'immunité) dans la base."""
    conn = get_connection()
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO immunity_tests
                (alert_id, test_name, failure_type, test_code, verified_fails_before, verified_passes_after, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                alert_id, test_name, failure_type, test_code,
                1 if verified_fails_before else 0, 1 if verified_passes_after else 0,
                status, datetime.now().isoformat()
            ))
            return cur.lastrowid
    finally:
        conn.close()


def get_immunity_tests(limit: int = 20) -> List[Dict[str, Any]]:
    """Récupère les derniers tests d'immunité enregistrés."""
    return query_table("immunity_tests", limit=limit, offset=0)


def save_agent2_learning(alert_id: str, alert_text: str, failure_type: str, strategy: str,
                         fix_summary: str, culprit_sha: str = "", culprit_message: str = "",
                         diff_applied: str = "", verified: bool = True) -> int:
    """Enregistre un correctif vérifié dans la mémoire SQLite de l'Agent 2."""
    conn = get_connection()
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO agent2_memory 
                (alert_id, alert_text, failure_type, strategy, fix_summary, culprit_sha, culprit_message, diff_applied, verified, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                alert_id, alert_text, failure_type, strategy, fix_summary,
                culprit_sha, culprit_message, diff_applied, 1 if verified else 0,
                datetime.now().isoformat()
            ))
            return cur.lastrowid
    finally:
        conn.close()


def get_cached_llm(cache_key: str) -> Optional[str]:
    """Récupère une réponse LLM du cache SQLite."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT response_json FROM llm_cache WHERE cache_key = ?", (cache_key,))
        row = cur.fetchone()
        return row["response_json"] if row else None
    finally:
        conn.close()


def save_cached_llm(cache_key: str, backend: str, model: str, prompt_text: str, response_json: str, tokens: int = 0) -> None:
    """Sauvegarde une réponse LLM dans le cache SQLite."""
    conn = get_connection()
    try:
        with conn:
            conn.execute("""
                INSERT OR REPLACE INTO llm_cache (cache_key, backend, model, prompt_hash, prompt_text, response_json, tokens_used, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (cache_key, backend, model, cache_key, prompt_text[:1000], response_json, tokens, datetime.now().isoformat()))
    finally:
        conn.close()


def record_otel_span(span_record: Dict[str, Any]) -> Optional[int]:
    """Enregistre un span OpenTelemetry dans SQLite."""
    conn = get_connection()
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO otel_spans 
                (trace_id, span_id, parent_span_id, name, service, duration_ms, status, status_description, attributes, events, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                span_record.get("trace_id"),
                span_record.get("span_id"),
                span_record.get("parent_span_id"),
                span_record.get("name"),
                span_record.get("service"),
                span_record.get("duration_ms", 0.0),
                span_record.get("status", "UNSET"),
                span_record.get("status_description", ""),
                json.dumps(span_record.get("attributes", {})),
                json.dumps(span_record.get("events", [])),
                span_record.get("timestamp", datetime.now().isoformat())
            ))
            return cur.lastrowid
    finally:
        conn.close()


def record_otel_anomaly(anom_record: Dict[str, Any]) -> None:
    """Enregistre une anomalie détectée par les règles/seuils OpenTelemetry."""
    conn = get_connection()
    try:
        with conn:
            conn.execute("""
                INSERT OR REPLACE INTO otel_anomalies
                (anomaly_id, trace_id, span_id, rule, failure_type, severity, service, message, observed_value, threshold_value, unit, context_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                anom_record.get("anomaly_id"),
                anom_record.get("trace_id"),
                anom_record.get("span_id"),
                anom_record.get("rule"),
                anom_record.get("failure_type"),
                anom_record.get("severity", "ERROR"),
                anom_record.get("service"),
                anom_record.get("message"),
                str(anom_record.get("observed_value")),
                str(anom_record.get("threshold_value")),
                anom_record.get("unit", ""),
                json.dumps(anom_record.get("context", {})),
                anom_record.get("timestamp", datetime.now().isoformat())
            ))
    finally:
        conn.close()


def get_recent_otel_spans(limit: int = 50) -> List[Dict[str, Any]]:
    """Récupère les spans OpenTelemetry récents depuis SQLite."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT trace_id, span_id, parent_span_id, name, service, duration_ms, status, status_description, attributes, events, created_at
            FROM otel_spans
            ORDER BY id DESC LIMIT ?
        """, (limit,))
        rows = [dict(r) for r in cur.fetchall()]
        for r in rows:
            try:
                r["attributes"] = json.loads(r["attributes"]) if r.get("attributes") else {}
            except Exception:
                pass
            try:
                r["events"] = json.loads(r["events"]) if r.get("events") else []
            except Exception:
                pass
        return rows
    finally:
        conn.close()


def get_recent_otel_anomalies(limit: int = 50) -> List[Dict[str, Any]]:
    """Récupère les anomalies OpenTelemetry récentes depuis SQLite."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT anomaly_id, trace_id, span_id, rule, failure_type, severity, service, message, observed_value, threshold_value, unit, context_json, created_at
            FROM otel_anomalies
            ORDER BY created_at DESC LIMIT ?
        """, (limit,))
        rows = [dict(r) for r in cur.fetchall()]
        for r in rows:
            try:
                r["context"] = json.loads(r["context_json"]) if r.get("context_json") else {}
            except Exception:
                r["context"] = {}
        return rows
    finally:
        conn.close()


def record_otel_early_warning(warn_record: Dict[str, Any]) -> None:
    """Enregistre une alerte précoce (EarlyWarning) pour tendances et dérives."""
    conn = get_connection()
    try:
        with conn:
            conn.execute("""
                INSERT OR REPLACE INTO otel_early_warnings
                (warning_id, trend_category, risk_level, service, leading_indicator, observed_metric, threshold_limit, trend_slope, recommended_action, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                warn_record.get("warning_id"),
                warn_record.get("trend_category"),
                warn_record.get("risk_level", "MEDIUM"),
                warn_record.get("service"),
                warn_record.get("leading_indicator"),
                float(warn_record.get("observed_metric", 0.0)),
                float(warn_record.get("threshold_limit", 0.0)),
                float(warn_record.get("trend_slope", 0.0)),
                warn_record.get("recommended_action"),
                warn_record.get("timestamp", datetime.now().isoformat())
            ))
    finally:
        conn.close()


def get_recent_early_warnings(limit: int = 50) -> List[Dict[str, Any]]:
    """Récupère les alertes précoces (EarlyWarnings) récentes."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT warning_id, trend_category, risk_level, service, leading_indicator, observed_metric, threshold_limit, trend_slope, recommended_action, created_at
            FROM otel_early_warnings
            ORDER BY created_at DESC LIMIT ?
        """, (limit,))
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


if __name__ == "__main__":
    print("Initialisation de la base SQLite...")
    init_db()
    c = sync_from_jsonl()
    print("Synchronisation terminée :", c)
    st = get_stats()
    print("Statistiques :", st)
