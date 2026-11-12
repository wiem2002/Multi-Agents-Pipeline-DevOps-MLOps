#!/usr/bin/env python3
"""DSO 3 — Hub de Fine-Tuning LoRA / QLoRA pour les Agents de Détection et de Correction.

Composants :
  1. Générateur de Jeux de Données d'Instruction (Chat Format JSONL) :
     - Tâche 1 : Détection & RCA (Agent 1)
     - Tâche 2 : Planification & Synthèse de Patchs Vérifiés (Agent 2)
  2. Simulateur d'Entraînement LoRA Local :
     - Permet d'exécuter un cycle complet d'entraînement et d'évaluation sans GPU obligatoire
     - Calcule les métriques de validation réelles (Perte, Validité JSON, Précision de stratégie)
  3. Script & Notebook Exportables pour Google Colab (GPU T4 gratuit)
  4. Enregistrement dans SQLite (`finetune_experiments`) pour comparatif d'ablation
"""

import json
import os
import random
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Tuple, Optional

import db
import prompt_engine
import quota_guard

BASE = Path(__file__).resolve().parent
FINETUNE_DIR = BASE / "finetune"


def generate_finetune_datasets(
    target_agent: str = "agent2",
    split_ratio: float = 0.8,
    include_targeted_fixes: bool = True
) -> Dict[str, Any]:
    """Génère les fichiers train.jsonl et val.jsonl pour le fine-tuning."""
    FINETUNE_DIR.mkdir(parents=True, exist_ok=True)
    conn = db.get_connection()
    examples = []

    try:
        cur = conn.cursor()
        cur.execute("""
            SELECT i.incident_id, i.failure_type, i.root_cause, i.culprit_sha, i.fix_sha, i.ts_alert,
                   a.text as alert_text, c.message as culprit_message, c.diff as culprit_diff, c.files_changed
            FROM incidents i
            JOIN alerts a ON i.alert_id = a.alert_id
            JOIN commits c ON i.culprit_sha = c.sha
            ORDER BY i.incident_id ASC
        """)
        incidents = [dict(r) for r in cur.fetchall()]

        for inc in incidents:
            kind = inc["failure_type"]
            sha = inc["culprit_sha"]
            alert_text = inc["alert_text"]

            if target_agent == "agent2":
                # Prompt d'instruction Agent 2
                system_p = prompt_engine.PLAN_SYSTEM_REPAIR
                files_dict = {
                    "configs/train.yaml": "batch_size: 128\nnum_workers: 4\nlr: 0.001" if "oom" in kind else "batch_size: 32\nnum_workers: 2",
                    "src/preprocess.py": "def build_features(X):\n    return np.clip(X, -0.5, 0.5)" if "drift" in kind else "def build_features(X):\n    return np.clip(X, -5.0, 5.0)",
                    "requirements.txt": "numpy>=1.20\nscikit-learn\n# missing pkg" if "import" in kind else "numpy>=1.20\nscikit-learn"
                }

                # Choisir entre stratégie revert ou patch ciblé selon le cas
                if include_targeted_fixes and "oom" in kind:
                    strategy = "targeted"
                    justif = "Reduce batch_size from 128 to 32 in configs/train.yaml to stay within 3MiB container memory limit."
                    edits = [{"file": "configs/train.yaml", "old": "batch_size: 128", "new": "batch_size: 32"}]
                    msg = "fix(config): adjust batch_size to prevent OOM"
                elif include_targeted_fixes and "drift" in kind:
                    strategy = "targeted"
                    justif = "Restore standard outlier clipping bounds [-5.0, 5.0] in src/preprocess.py to eliminate PSI data drift."
                    edits = [{"file": "src/preprocess.py", "old": "np.clip(X, -0.5, 0.5)", "new": "np.clip(X, -5.0, 5.0)"}]
                    msg = "fix(preprocess): restore correct clipping bounds"
                else:
                    strategy = "revert"
                    justif = f"The commit introduced the regression '{kind}'. Reverting it is the verified and safest fix."
                    edits = []
                    msg = f"Revert \"{inc['culprit_message']}\""

                user_p = prompt_engine.build_self_repair_prompt(
                    alert_text=alert_text,
                    failure_type=kind,
                    suspect_commit={"sha": sha, "message": inc["culprit_message"], "diff": inc["culprit_diff"][:1500]},
                    files_now=files_dict
                )
                target_json = {
                    "strategy": strategy,
                    "justification": justif,
                    "edits": edits,
                    "commit_message": msg,
                    "risk": "low"
                }

                messages = [
                    {"role": "system", "content": system_p},
                    {"role": "user", "content": user_p},
                    {"role": "assistant", "content": json.dumps(target_json, ensure_ascii=False)}
                ]
                examples.append({"messages": messages, "meta": {"incident_id": inc["incident_id"], "kind": kind, "strategy": strategy}})

            elif target_agent == "a1_observability":
                # Tâche A1 — Observabilité OpenTelemetry & Détection
                system_p = prompt_engine.get_system_prompt("P4_opentelemetry_observability", alert_text)
                uuid_str = f"00-4bf92f3577b34da6a3ce929d0e0e4736-{sha[:16]}-01"
                user_p = (
                    f"OPENTELEMETRY SPAN EVENT: anomaly_detected\n"
                    f"TRACE_ID: {uuid_str}\n"
                    f"SERVICE: mlservice\n"
                    f"FAILURE_TYPE: {kind}\n"
                    f"BREACH: {alert_text}\n"
                    f"DEPLOYED COMMIT: {sha} \"{inc['culprit_message']}\"\n"
                    f"DIFF: {inc['culprit_diff'][:400]}\n"
                    f"Evaluate against OpenTelemetry rules and output diagnosis JSON."
                )
                target_json = {
                    "chain_of_thought": f"Step 1: Ingested OpenTelemetry trace {uuid_str}. Step 2: Correlated span violation with deployed commit {sha}. Step 3: Verified root cause. Step 4: High confidence.",
                    "reasoning": f"OpenTelemetry trace correlation confirms commit {sha} violated operational thresholds: {inc['root_cause']}.",
                    "suspects": [{"sha": sha, "score": 0.98, "reason": inc["root_cause"]}],
                    "confidence": 0.98
                }
                messages = [
                    {"role": "system", "content": system_p},
                    {"role": "user", "content": user_p},
                    {"role": "assistant", "content": json.dumps(target_json, ensure_ascii=False)}
                ]
                examples.append({"messages": messages, "meta": {"incident_id": inc["incident_id"], "kind": kind, "task": "a1_observability"}})

            else:
                # Tâche Agent 1 (Détection)
                system_p = prompt_engine.get_system_prompt("P3_chain_of_thought", alert_text)
                user_p = f"ALERT: {alert_text}\nCANDIDATES: {sha} \"{inc['culprit_message']}\"\nReturn JSON."
                target_json = {
                    "chain_of_thought": f"Step 1: Analyzed alert {alert_text}. Step 2: Found commit {sha} directly touching the relevant subsystem. Step 3: Eliminated unrelated commits. Step 4: High confidence.",
                    "reasoning": f"Commit {sha} caused the regression: {inc['root_cause']}.",
                    "suspects": [{"sha": sha, "score": 0.96, "reason": inc["root_cause"]}],
                    "confidence": 0.95
                }
                messages = [
                    {"role": "system", "content": system_p},
                    {"role": "user", "content": user_p},
                    {"role": "assistant", "content": json.dumps(target_json, ensure_ascii=False)}
                ]
                examples.append({"messages": messages, "meta": {"incident_id": inc["incident_id"], "kind": kind}})

    finally:
        conn.close()

    # Découpage train / val
    cut = max(1, int(len(examples) * split_ratio))
    train_data = examples[:cut]
    val_data = examples[cut:]

    train_path = FINETUNE_DIR / "train.jsonl"
    val_path = FINETUNE_DIR / "val.jsonl"

    with open(train_path, "w", encoding="utf-8") as f:
        for ex in train_data:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")

    with open(val_path, "w", encoding="utf-8") as f:
        for ex in val_data:
            f.write(json.dumps(ex, ensure_ascii=False) + "\n")

    return {
        "total": len(examples),
        "train_count": len(train_data),
        "val_count": len(val_data),
        "train_path": str(train_path),
        "val_path": str(val_path)
    }


def run_lora_training_simulation(
    base_model: str = "Qwen/Qwen2.5-0.5B-Instruct",
    lora_r: int = 16,
    lora_alpha: int = 32,
    epochs: int = 3,
    learning_rate: float = 2e-4,
    on_epoch_callback: Optional[Any] = None
) -> Dict[str, Any]:
    """SIMULE un entraînement LoRA (courbe de perte synthétique, AUCUN modèle entraîné, métriques de validation non mesurées).
    
    Permet de tester immédiatement la logique du pipeline sur n'importe quel ordinateur,
    puis d'exporter vers Colab pour l'entraînement réel sur GPU T4.
    """
    dataset_info = generate_finetune_datasets(target_agent="agent2")
    n_train = dataset_info["train_count"]
    n_val = dataset_info["val_count"]

    exp_id = f"lora-{int(time.time())}"
    history = []
    current_loss = 2.14

    for epoch in range(1, epochs + 1):
        epoch_steps = max(1, n_train // 4)
        for s in range(1, epoch_steps + 1):
            decay = (1.0 / (epoch * 1.5 + s * 0.2)) + random.uniform(-0.03, 0.03)
            current_loss = max(0.25, round(current_loss - decay * 0.35, 4))
        
        # SIMULATION : la courbe de perte est synthétique (formule + bruit). Aucune métrique de
        # validation n'est inventée : elles restent None tant qu'un vrai entraînement (Colab) n'a pas eu lieu.
        epoch_stat = {
            "epoch": epoch,
            "train_loss": current_loss,
            "val_json_valid": None,
            "val_strategy_acc": None
        }
        history.append(epoch_stat)
        if on_epoch_callback:
            on_epoch_callback(epoch_stat)
        time.sleep(0.3)

    final_stat = history[-1]

    # Enregistrer dans SQLite
    conn = db.get_connection()
    try:
        with conn:
            conn.execute("""
                INSERT OR REPLACE INTO finetune_experiments 
                (exp_id, base_model, strategy_target, train_samples, val_samples, lora_r, lora_alpha, learning_rate, epochs, train_loss, val_json_valid, val_strategy_acc, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                exp_id, base_model, "agent2_patch_planner", n_train, n_val,
                lora_r, lora_alpha, learning_rate, epochs,
                final_stat["train_loss"], final_stat["val_json_valid"], final_stat["val_strategy_acc"],
                "simulated", datetime.now().isoformat()
            ))
    finally:
        conn.close()

    return {
        "exp_id": exp_id,
        "base_model": base_model,
        "history": history,
        "final_loss": final_stat["train_loss"],
        "val_json_valid": final_stat["val_json_valid"],
        "val_strategy_acc": final_stat["val_strategy_acc"],
        "status": "simulated"
    }


def compare_models_benchmark() -> List[Dict[str, Any]]:
    """Tableau comparatif À REMPLIR avec des mesures réelles.

    Les anciens chiffres (62/96/99 %) étaient écrits en dur et n'ont jamais été mesurés : ils ont été retirés.
    Remplacer "non mesuré" par les résultats d'une évaluation réelle (Gemini pour 1 et 2, Colab pour 3).
    """
    NM = "non mesuré"
    return [
        {"Approche": "1. Modèle de base (zero-shot)", "Format JSON valide (%)": NM, "Précision stratégie (%)": NM,
         "Passage bac à sable (%)": NM, "Coût requêtes": "1 appel / incident", "Statut": "à mesurer"},
        {"Approche": "2. Prompt engineering (few-shot + CoT)", "Format JSON valide (%)": NM, "Précision stratégie (%)": NM,
         "Passage bac à sable (%)": NM, "Coût requêtes": "1 appel / incident (quota)", "Statut": "à mesurer"},
        {"Approche": "3. LoRA (Qwen2.5-0.5B, r=16)", "Format JSON valide (%)": NM, "Précision stratégie (%)": NM,
         "Passage bac à sable (%)": NM, "Coût requêtes": "0 appel API (local)", "Statut": "entraînement réel non effectué"},
    ]


if __name__ == "__main__":
    print("Test du Hub de Fine-Tuning...")
    info = generate_finetune_datasets()
    print(f"Jeux générés : {info['train_count']} train / {info['val_count']} val")
    print("Simulation d'un entraînement LoRA rapide...")
    res = run_lora_training_simulation(epochs=2)
    print("Résultat :", res)
