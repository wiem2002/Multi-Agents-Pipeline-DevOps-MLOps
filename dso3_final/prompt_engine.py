#!/usr/bin/env python3
"""DSO 3 — Moteur de Prompt Engineering Avancé (Few-Shot Dynamique + Chain of Thought + Auto-Réparation).

Techniques implémentées :
  1. Few-Shot Dynamique : Sélectionne les 2 exemples d'incidents les plus proches sémantiquement
     au lieu d'exemples statiques.
  2. Chain of Thought (CoT) : Raisonnement pas-à-pas (Symptôme -> Diff -> Élimination -> Conclusion).
  3. Structured JSON Schema & Pydantic Validation : Validation stricte des sorties et auto-réparation.
  4. Prompt Réparation en Bac à Sable : Injecte le feedback de monitor.py en cas d'échec d'un patch ciblé.
  5. Studio d'Ablation : Permet de comparer P0 (Zero-Shot), P1 (Role+Rules), P2 (Few-Shot Dynamique), P3 (CoT).
"""

import json
import re
from typing import List, Dict, Any, Optional, Tuple
from pydantic import BaseModel, Field, ValidationError

import rag_engine
import quota_guard


# ----------------------------------------------------------------------------- Schémas Pydantic Stricts
class Suspect(BaseModel):
    sha: str = Field(..., description="Commit SHA identifié dans les candidats")
    score: float = Field(..., ge=0.0, le=1.0, description="Probabilité causale entre 0 et 1")
    reason: str = Field(..., description="Justification liant le diff à l'alerte")


class DiagnosisResult(BaseModel):
    chain_of_thought: Optional[str] = Field(None, description="Étapes de réflexion pas-à-pas (CoT)")
    reasoning: str = Field(..., description="Synthèse explicative de la cause racine")
    suspects: List[Suspect] = Field(..., min_length=1, description="Liste ordonnée des commits suspects")
    confidence: float = Field(..., ge=0.0, le=1.0, description="Niveau de certitude globale")


class TargetedEdit(BaseModel):
    file: str = Field(..., description="Chemin relatif du fichier")
    old: str = Field(..., description="Texte exact à remplacer (doit être unique)")
    new: str = Field(..., description="Texte de remplacement")


class CorrectionPlan(BaseModel):
    strategy: str = Field(..., pattern="^(revert|targeted)$")
    justification: str
    edits: List[TargetedEdit] = Field(default_factory=list)
    commit_message: str
    risk: str = Field(default="low", pattern="^(low|medium|high)$")


# ----------------------------------------------------------------------------- Prompts de Détection (Agent 1)
SYSTEM_ROLE = """You are a Principal Site Reliability Engineer (SRE) and MLOps expert diagnosing production regressions.
Your objective: identify with mathematical precision which deployed commit caused the reported incident.
You must analyze the symptom, examine each candidate's code diff, leverage similar past incidents and technical knowledge,
and return a strictly formatted JSON response."""

RULES = """Core Analytical Rules:
1. Grounding: You must ONLY select commit SHAs provided in the CANDIDATES list. Never hallucinate a commit.
2. Causal Link: Correlate the specific error message to the lines altered in the candidate diffs.
   - OOM/Memory: configs/train.yaml, batch_size, workers, cache allocations.
   - Latency/p95: loops, quadratic algorithms, expensive preprocess transforms.
   - Data Drift/PSI: feature normalization, clipping bounds, min/max scaling.
   - Missing Import: dependencies added in src/ without being declared in requirements.txt.
   - Flaky Test: non-deterministic random calls, tight timeouts, race conditions.
3. Negative Filtering: Commits touching only README, markdown, comments, CI labels, formatting, or pure renames are NOT the root cause.
4. Past Incidents: Use past incidents as strong contextual guidance for recurring patterns.
5. Format: Always output ONE strictly valid JSON object matching the requested schema. No conversational filler."""

COT_INSTRUCTIONS = """
Required Reasoning Steps (Chain of Thought):
Step 1: Symptom Analysis (Classify the failure category and pinpoint the operational bottleneck).
Step 2: Candidate Diff Inspection (Examine the code changes in candidates that touch that operational path).
Step 3: Causal Elimination (Filter out cosmetic commits, documentation, and safe changes).
Step 4: Final Verdict & Confidence Scoring (Synthesize evidence and assign probabilistic confidence).
"""


def build_dynamic_fewshot_examples(alert_text: str) -> str:
    """Construit dynamiquement des exemples Few-Shot pertinents à partir de la mémoire RAG."""
    rag_res = rag_engine.RAG.query(alert_text, top_past=2, top_kb=0, top_learned=0)
    examples = []
    
    for i, hit in enumerate(rag_res.get("past_incidents", []), start=1):
        item = hit["item"]
        ex = f"""Example {i} (Historical Case)
ALERT: {item['alert_text']}
CANDIDATE: {item['culprit_sha']} "{item['culprit_message']}"
REASONING: The alert matches the regression pattern caused by {item['culprit_sha']}. The diff introduced changes that directly triggered {item['failure_type']}.
ANSWER: {{"reasoning": "Commit {item['culprit_sha']} introduced {item['root_cause']}, directly causing {item['failure_type']}.", "suspects": [{{"sha": "{item['culprit_sha']}", "score": 0.95, "reason": "{item['root_cause']}"}}], "confidence": 0.95}}"""
        examples.append(ex)

    if not examples:
        # Exemples de repli robustes
        return """Example 1
ALERT: OOMKilled: container 'trainer' exceeded memory limit
CANDIDATE: 94a362a "perf: increase batch_size to 128"
ANSWER: {"reasoning": "Quadrupling batch_size increases memory allocation during training beyond container limits.", "suspects": [{"sha": "94a362a", "score": 0.96, "reason": "increased batch_size causes OOM"}], "confidence": 0.95}"""
    
    return "\n\n".join(examples)


def get_system_prompt(variant: str = "P3_chain_of_thought", alert_text: str = "") -> str:
    """Génère le System Prompt selon la stratégie d'ingénierie sélectionnée."""
    schema_desc = """Output Schema:
{
  "chain_of_thought": "Step 1: ... Step 2: ... Step 3: ... Step 4: ...",
  "reasoning": "Clear 2-sentence summary of root cause",
  "suspects": [
    {"sha": "commit_sha", "score": 0.95, "reason": "why this commit caused it"}
  ],
  "confidence": 0.95
}"""

    if variant == "P0_zero_shot":
        return f"Rank the candidate commits by likelihood of having caused the alert. Output JSON only.\n{schema_desc}"
    elif variant == "P1_role_rules":
        return f"{SYSTEM_ROLE}\n\n{RULES}\n\n{schema_desc}"
    elif variant == "P2_fewshot":
        examples = build_dynamic_fewshot_examples(alert_text)
        return f"{SYSTEM_ROLE}\n\n{RULES}\n\n{schema_desc}\n\nRELEVANT EXAMPLES:\n{examples}"
    elif variant == "P3_chain_of_thought":
        examples = build_dynamic_fewshot_examples(alert_text)
        return f"{SYSTEM_ROLE}\n\n{RULES}\n\n{COT_INSTRUCTIONS}\n\n{schema_desc}\n\nRELEVANT EXAMPLES:\n{examples}"
    elif variant == "P4_opentelemetry_observability":
        otel_role = """You are a Principal SRE and OpenTelemetry Observability Specialist diagnosing distributed systems regressions.
Your objective: analyze OpenTelemetry Traces, Spans, and Threshold Breaches (Memory, Latency, Data Drift, CI) to mathematically isolate the root cause commit."""
        otel_rules = """OpenTelemetry Analytical Rules:
1. Grounding: You must ONLY select commit SHAs provided in the CANDIDATES list. Never hallucinate a commit.
2. Trace-to-Code Mapping: Correlate span names (e.g. mlservice.inference, mlservice.trainer) and metrics with candidate Git diffs.
3. Rule Violation Attribution: Identify the exact commit responsible for triggering the rule (Memory > 3.0MiB, PSI Drift > 0.2, Latency p95, CI failures).
4. Return ONE strictly valid JSON object conforming to the schema."""
        examples = build_dynamic_fewshot_examples(alert_text)
        return f"{otel_role}\n\n{otel_rules}\n\n{COT_INSTRUCTIONS}\n\n{schema_desc}\n\nRELEVANT EXAMPLES:\n{examples}"
    else:
        return f"{SYSTEM_ROLE}\n\n{RULES}\n\n{schema_desc}"


def build_user_prompt(
    alert: Dict[str, Any],
    candidates: List[Dict[str, Any]],
    rag_context: Dict[str, Any],
    max_diff_len: int = 500
) -> str:
    """Assemble le prompt utilisateur enrichi du contexte RAG hybride multi-sources."""
    p = [
        f"ALERT ID: {alert.get('alert_id', 'CUSTOM')}",
        f"ALERT TIME: {alert.get('ts')}",
        f"SERVICE: {alert.get('service', 'api')}",
        f"INCIDENT SYMPTOM: {alert.get('text')}",
        ""
    ]

    # Contexte 1 : Base technique externe
    kb_hits = rag_context.get("external_kb", [])
    if kb_hits:
        p.append("=== EXTERNAL TECHNICAL KNOWLEDGE (StackExchange) ===")
        for h in kb_hits:
            it = h["item"]
            p.append(f"- [Similarity {h['hybrid_score']:.2f}] Q: {it['question']}")
            p.append(f"  Fix Insight: {it['explanation_and_fix'][:350]}")
        p.append("")

    # Contexte 2 : Incidents passés résolus
    past_hits = rag_context.get("past_incidents", [])
    if past_hits:
        p.append("=== SIMILAR PAST RESOLVED INCIDENTS ===")
        for h in past_hits:
            it = h["item"]
            p.append(f"- Incident #{it.get('incident_id', '?')}: {it['alert_text']}")
            p.append(f"  Culprit Commit: {it['culprit_sha']} — {it['culprit_message']}")
            p.append(f"  Root Cause / Fix: {it.get('root_cause', '')}")
        p.append("")

    # Contexte 3 : Correctifs appris par l'Agent 2
    learned_hits = rag_context.get("agent2_learned", [])
    if learned_hits:
        p.append("=== VERIFIED FIXES IN AGENT MEMORY ===")
        for h in learned_hits:
            it = h["item"]
            p.append(f"- Alert: {it['alert_text'][:80]} | Strategy: {it['strategy']} | Fix: {it['fix_summary']}")
        p.append("")

    # Candidats
    p.append(f"=== CANDIDATE COMMITS DEPLOYED IN TIME WINDOW ({len(candidates)} candidates) ===")
    for c in candidates:
        diff_snippet = c.get("diff", "")[:max_diff_len]
        files_str = ", ".join(c.get("files", []))
        p.append(f"### COMMIT {c['sha']}")
        p.append(f"Author: {c.get('author', 'dev')}")
        p.append(f"Deployed: {c.get('minutes_before', '?')} minutes before alert")
        p.append(f"Message: {c.get('message', '')}")
        p.append(f"Files Modified: {files_str}")
        p.append(f"Diff Summary:\n{diff_snippet}")
        p.append("")

    p.append("Analyze all candidates systematically. Return the single JSON object now.")
    return "\n".join(p)


# ----------------------------------------------------------------------------- Prompts de Correction (Agent 2)
PLAN_SYSTEM_REPAIR = """You are a senior MLOps software engineer creating an executable code patch to fix a production failure.
You receive:
  1. The incident symptom
  2. The failure category (memory, latency, drift, import, flaky)
  3. The suspect commit diff
  4. The current file contents
  5. The previous failed fix attempt and sandbox verification feedback (if any)

Choose ONE strategy:
  - "targeted": A minimal surgical fix that repairs the parameter or bug while preserving the commit's intent.
                (e.g., reduce batch_size from 128 to 32, add missing package to requirements.txt, adjust clip bounds).
  - "revert": Roll back the entire commit if it is fundamentally unsafe or cannot be surgically repaired.

Rules:
- Edits are search-and-replace blocks: {"file": "relative/path", "old": "exact unique string", "new": "replacement"}.
- "old" must appear EXACTLY ONCE in the target file.
- Never touch secrets (.env, id_rsa) or CI configurations.
- Return ONLY JSON:
{"strategy": "revert"|"targeted", "justification": str, "edits": [{"file": str, "old": str, "new": str}], "commit_message": str, "risk": "low"|"medium"|"high"}"""


def build_self_repair_prompt(
    alert_text: str,
    failure_type: str,
    suspect_commit: Dict[str, Any],
    files_now: Dict[str, str],
    sandbox_feedback: Optional[str] = None
) -> str:
    """Prompt avec auto-réparation pour l'Agent 2."""
    p = [
        f"INCIDENT SYMPTOM: {alert_text}",
        f"FAILURE TYPE: {failure_type}",
        f"SUSPECT COMMIT: {suspect_commit['sha']} — {suspect_commit.get('message', '')}",
        f"COMMIT DIFF:\n{suspect_commit.get('diff', '')[:3000]}",
        "",
        "CURRENT CODE IN WORKSPACE:"
    ]
    for fn, content in files_now.items():
        p.append(f"--- File: {fn} ---\n{content[:2500]}")
    
    if sandbox_feedback:
        p.append("")
        p.append("=== FEEDBACK FROM SANDBOX EXECUTION ===")
        p.append(f"Your previous fix failed verification: {sandbox_feedback}")
        p.append("Analyze the sandbox failure and produce a corrected patch that resolves the issue completely.")
    
    p.append("\nReturn your JSON plan now.")
    return "\n".join(p)


def parse_and_validate_json(raw_text: str, expected_type: str = "diagnosis") -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Extrait, nettoie et valide le JSON avec Pydantic."""
    if not raw_text:
        return None, "Réponse vide"
    
    # Extraction regex du premier objet JSON
    match = re.search(r"\{.*\}", raw_text, re.DOTALL)
    if not match:
        return None, "Aucun objet JSON trouvé dans la réponse"
    
    json_str = match.group(0)
    try:
        data = json.loads(json_str)
    except json.JSONDecodeError as e:
        return None, f"Erreur de syntaxe JSON : {e}"

    try:
        if expected_type == "diagnosis":
            validated = DiagnosisResult(**data)
            return validated.model_dump(), None
        elif expected_type == "correction":
            validated = CorrectionPlan(**data)
            return validated.model_dump(), None
        else:
            return data, None
    except ValidationError as e:
        return data, f"Avertissement de schéma : {e.errors()[0]['msg']}"


if __name__ == "__main__":
    print("Test du moteur de prompt engineering...")
    p = get_system_prompt("P3_chain_of_thought", "OOMKilled: container 'trainer' exceeded memory limit")
    tokens = quota_guard.GUARD.estimate_tokens(p)
    print(f"System prompt P3 généré (~{tokens} tokens)")
    print(p[:300] + "...")
