"""Test unitaire T1 : Validation du démarrage fiable, vérification de port et /health enrichi."""
import os
import socket
import pytest

import api_a7
from api_a7 import health, verify_port_free_or_exit


def test_t1_health_endpoint_schema():
    """Vérifie que /health renvoie version, statut LLM, ChromaDB et embedding."""
    data = health()

    # 1. Champs obligatoires T1
    assert data["status"] == "ok"
    assert data["agent"] == "A7"
    assert "version" in data and len(data["version"]) > 0

    # 2. Section LLM
    assert "llm" in data
    assert isinstance(data["llm"]["reachable"], bool)
    assert "provider" in data["llm"]
    assert "model" in data["llm"]

    # 3. Section ChromaDB
    assert "chromadb" in data
    assert data["chromadb"]["connected"] is True
    assert data["chromadb"]["collection"] == "devops_mlops_rules"
    assert data["chromadb"]["documents_count"] >= 1

    # 4. Section Embedding
    assert "embedding" in data
    assert "model" in data["embedding"]
    assert data["embedding"]["loaded"] is True


def test_t1_port_conflict_detection():
    """Vérifie que verify_port_free_or_exit s'arrête avec SystemExit(1) en cas de port occupé."""
    # Créer un faux socket liant temporairement un port libre local
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    occupied_port = sock.getsockname()[1]

    try:
        with pytest.raises(SystemExit) as exc_info:
            verify_port_free_or_exit("127.0.0.1", occupied_port)
        assert exc_info.value.code == 1
    finally:
        sock.close()


def test_t1_single_source_of_truth_env():
    """Vérifie que les ports standards sont chargés depuis le .env racine."""
    assert os.getenv("A7_PORT") == "8602"
    assert os.getenv("A6_PORT") == "8600"
    assert os.getenv("A2_PORT") == "8601"
