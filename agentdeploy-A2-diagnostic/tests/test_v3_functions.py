"""Tests v3 (fonctions d'origine) : cas normal / positif / cas limite. python -m pytest -q"""
import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from a2 import s01_root_cause_analysis as a2s01  # noqa: E402
from a2 import s02_incident_memory_rag as a2s02  # noqa: E402
from a2 import s03_incident_report as a2s03  # noqa: E402
from a2 import s04_failure_classification as a2s04  # noqa: E402
from a2 import s05_log_prediagnosis as a2s05  # noqa: E402
from a2 import s05b_deeplog_lstm as a2s05b  # noqa: E402

CASES = a2s01.load_cases()

def test_a2s05_rare_lines_and_healthy():
    logs, base = a2s05.load("INC-042")
    m = a2s05.prediagnose(logs, base)
    ids = [s["evidence_id"] for s in m.payload["suspect_lines"]]
    assert m.status == "SUSPICIOUS_LINES_FOUND" and "LOG-122" in ids
    logs, base = a2s05.load("HEALTHY")
    assert a2s05.prediagnose(logs, base).status == "NO_UNUSUAL_PATTERN"
    assert a2s05.prediagnose([], []).status == "INSUFFICIENT_DATA"


def test_a2s04_classifier_and_abstention():
    m = a2s04.get_model()
    assert m.classify("ERROR: ResolutionImpossible: cannot install pandas==2.2").payload["label"] == "DEPENDENCY"
    assert m.classify("torch.cuda.OutOfMemoryError: CUDA out of memory").payload["label"] == "INFRA"
    assert m.classify("Segmentation fault in libfoo.so linking rust crate").status == "UNKNOWN"


def test_a2s02_rag_filters_unvalidated_and_irrelevant():
    mem = a2s02.load_memory()
    r = mem.search("INC-042", a2s02.QUERIES[0][1])
    assert r.status == "CONTEXT_FOUND" and "INC-051" not in r.payload["source_ids"]   # non validé exclu
    assert mem.search("X", "dashboard colours on tablet").status == "NO_RELEVANT_MEMORY"


def test_a2s01_rca_statuses():
    assert a2s01.diagnose(CASES["INC-042"]).payload["hypotheses"][0]["type"] == "DEPENDENCY_CONFLICT"
    assert a2s01.diagnose(CASES["INC-087"]).status == "HUMAN_REVIEW"
    assert a2s01.diagnose(CASES["INC-085"]).status == "INSUFFICIENT_EVIDENCE"


def test_a2s01_rejects_hallucinated_evidence():
    fake = [{"type": "NETWORK", "statement": "x", "evidence_ids": ["LOG-999"]}]
    m = a2s01.diagnose(CASES["INC-042"], injected_hypotheses=fake)
    assert m.status == "HUMAN_REVIEW" and m.payload["rejected"][0]["unknown_ids"] == ["LOG-999"]


def test_a2s03_report_guards():
    d = a2s01.diagnose(CASES["INC-042"])
    r = a2s03.build_report(CASES["INC-042"], d)
    assert r.status == "UNCONFIRMED"
    assert [e.ts for e in r.timeline] == sorted(e.ts for e in r.timeline)
    bad = r.model_dump() | {"summary": "Cause racine confirmée : conflit sklearn certain."}
    try:
        a2s03.RCAReport.model_validate(bad)
        raise AssertionError("aurait dû être refusé")
    except Exception as e:  # noqa: BLE001
        assert "formulation interdite" in str(e)


def test_a2s05_deeplog_finds_order_anomaly_missed_by_rarity():
    dl = a2s05b.get_deeplog()
    assert dl.report["val_false_positive_rate"] <= a2s05b.MAX_FP
    logs, base = a2s05.load("INC-042")
    flagged = {a["evidence_id"] for a in dl.detect(logs, "INC-042").payload["anomalies"]}
    rare = {s["evidence_id"] for s in a2s05.prediagnose(logs, base).payload["suspect_lines"]}
    assert {"LOG-151", "LOG-152"} <= flagged and not ({"LOG-151", "LOG-152"} & rare)
    logs, _ = a2s05.load("HEALTHY")
    assert dl.detect(logs, "HEALTHY").status == "NO_UNUSUAL_PATTERN"


def test_a2s04_model_selection_leaderboard():
    met = a2s04.get_model().metrics
    assert len(met["leaderboard_macro_f1"]) == 4
    assert met["selected_model"] == max(met["leaderboard_macro_f1"], key=met["leaderboard_macro_f1"].get)


def test_grounding_guard_rejects_invented_facts():
    d = a2s01.diagnose(CASES["INC-042"])
    r = a2s03.build_report(CASES["INC-042"], d)
    _, info = a2s03.apply_summary(r, "Conflit suspecté (LOG-999), 47 % perdus, à confirmer.", "test")
    assert info["summary_source"] == "template" and len(info["reasons"]) == 2
    _, ok = a2s03.apply_summary(r, "Conflit de version suspecté (DEP-311, LOG-122), à confirmer.", "test")
    assert ok["accepted"]


def test_every_output_has_contract_fields():
    for f in (ROOT / "outputs").glob("*.json"):   # sorties des démos v3 (python run_all.py)
        d = json.loads(f.read_text(encoding="utf-8"))
        for k in ("schema_version", "source_agent", "idea_id", "status", "model", "computed_at", "input_id"):
            assert k in d, f"{f.name} sans {k}"

def test_llm_paths_with_mock_server(monkeypatch):
    """Vérifie le câblage LLM v3 (client OpenAI-compatible + parsing + validateurs) avec une DOUBLURE."""
    from tests.mock_llm_server import start
    import llm as llm_mod
    srv = start(8799)
    try:
        monkeypatch.setenv("LLM_PROVIDER", "ollama")
        monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:8799/v1")
        monkeypatch.setenv("LLM_MODEL", "mock")
        client = llm_mod.get_llm()
        mem = a2s02.load_memory().search("INC-042", a2s02.QUERIES[0][1])
        m = a2s01.diagnose(CASES["INC-042"], mem, llm=client)
        assert m.payload["generation"]["rag_context_ids"] == ["CI-087"]           # RAG injecté
        assert m.payload["rejected"][0]["unknown_ids"] == ["LOG-777"]             # hallucination rejetée
        assert m.payload["hypotheses"][0]["type"] == "DEPENDENCY_CONFLICT"
    finally:
        srv.shutdown()
