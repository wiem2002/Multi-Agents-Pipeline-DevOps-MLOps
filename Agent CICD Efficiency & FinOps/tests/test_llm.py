"""Tests unitaires pour le module LLM, RAG et Mémoire."""
import pytest
from llm.client import LLMClient
from llm.memory import AgentMemory, WorkingMemory, AuditMemory, SemanticCache
from llm.rag import KnowledgeRetriever
from schemas import OptimizationProposal, ProposalType, ExpectedGain


def test_llm_client_fallback():
    client = LLMClient()
    resp = client.complete("Explique l'optimisation docker", json_mode=True)
    assert resp is not None
    assert "docker" in resp.lower() or "optimisation" in resp.lower()


def test_knowledge_retriever_rag():
    rag = KnowledgeRetriever()
    snips = rag.retrieve("docker cache layer requirements", top_k=2)
    assert len(snips) > 0
    assert any("docker" in s.topic for s in snips)


def test_agent_memory():
    mem = AgentMemory(session_id="test_session")
    mem.working.log_step("Test step 1")
    assert len(mem.working.execution_trace) == 1

    # Test cache hash
    h = SemanticCache.compute_hash("FROM python:3.11\nRUN pip install -r req.txt")
    mem.cache.put(h, {"status": "optimized"})
    assert mem.cache.get(h) == {"status": "optimized"}

    # Test audit memory
    prop = OptimizationProposal(
        proposal_type=ProposalType.PATCH_CACHE,
        payload={"job": "test"},
        expected_gain=ExpectedGain(time_pct=30.0),
        confidence=0.9,
        risk=0.2,
    )
    mem.audit.record_proposal(prop)
    history = mem.audit.list_history(limit=5)
    assert len(history) >= 1
    assert any(h["event_id"] == prop.event_id for h in history)
