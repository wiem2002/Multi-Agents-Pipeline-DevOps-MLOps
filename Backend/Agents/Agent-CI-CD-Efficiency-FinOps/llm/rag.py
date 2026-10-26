"""Module RAG (Retrieval-Augmented Generation) pour l'agent BO07 Optimizer.

Permet d'injecter dynamiquement dans le contexte du LLM les règles d'ingénierie DevOps,
les bonnes pratiques Dockerfiles, les patterns GitHub Actions, la tarification Cloud FinOps
et les contraintes d'intensité carbone de la grille électrique.
"""
from __future__ import annotations
import math
from dataclasses import dataclass
from typing import List, Tuple


@dataclass
class KnowledgeSnippet:
    id: str
    topic: str
    content: str
    keywords: List[str]


KNOWLEDGE_BASE: List[KnowledgeSnippet] = [
    KnowledgeSnippet(
        id="docker_order",
        topic="docker",
        content=(
            "Optimisation du cache Docker : Toujours placer les instructions COPY des fichiers de dépendances "
            "(requirements.txt, package.json, go.mod, pom.xml) et les commandes d'installation associées "
            "AVANT l'instruction `COPY . /app`. Cela garantit que toute modification du code applicatif "
            "ne provoque pas la réinstallation complète des dépendances externes (rebuild instantané < 5s vs 10min)."
        ),
        keywords=["docker", "cache", "layer", "copy", "requirements", "dependencies", "build"],
    ),
    KnowledgeSnippet(
        id="docker_slim",
        topic="docker",
        content=(
            "Images de base minimales : L'usage des tags `-slim` ou `alpine` réduit la taille de l'image de 60% à 85% "
            "(ex: python:3.11 fait ~1.1 Go alors que python:3.11-slim fait ~180 Mo). Attention au risque HITL : "
            "les paquets de compilation C/C++ (gcc, g++, make, headers) ne sont pas inclus dans les versions slim."
        ),
        keywords=["slim", "alpine", "taille", "image", "gcc", "base", "c++", "compilation"],
    ),
    KnowledgeSnippet(
        id="docker_apt_pip",
        topic="docker",
        content=(
            "Nettoyage des gestionnaires de paquets : Sous Debian/Ubuntu, toujours spécifier `--no-install-recommends` "
            "et purger les listes dans la même commande RUN (`rm -rf /var/lib/apt/lists/*`) pour économiser ~40 Mo. "
            "Avec pip, toujours utiliser `--no-cache-dir` pour éviter de stocker des archives .whl dans ~/.cache/pip."
        ),
        keywords=["apt", "pip", "no-cache-dir", "no-install-recommends", "lists", "cleanup"],
    ),
    KnowledgeSnippet(
        id="gha_cache",
        topic="cache",
        content=(
            "Cache GitHub Actions : Les actions officielles (actions/setup-python, actions/setup-node, actions/setup-java) "
            "proposent un paramètre natif `cache: pip` / `cache: npm` / `cache: maven`. Ce mécanisme réduit le temps "
            "d'installation de 70% à 90% par rapport à un téléchargement systématique. Les clés de cache doivent "
            "toujours contenir un hash dynamique du fichier lock (`${{ hashFiles('**/requirements.txt') }}`)."
        ),
        keywords=["github actions", "cache", "setup-python", "setup-node", "hashfiles", "pip", "npm"],
    ),
    KnowledgeSnippet(
        id="finops_amdahl",
        topic="finops",
        content=(
            "Loi d'Amdahl et dimensionnement de Runner CI : L'accélération obtenue en augmentant le nombre de cœurs "
            "est bornée par la fraction séquentielle du job CI. Pour un job à faible parallélisme (linting p=0.3, tests séquentiels), "
            "un runner à 8 ou 16 vCPUs est sous-utilisé et gaspille du budget. Passer sur un runner plus modeste "
            "(2 cœurs) ou sur architecture ARM64 (graviton/ampere) permet des économies de 20% à 45% sans dégradation critique."
        ),
        keywords=["finops", "runner", "amdahl", "cpu", "cores", "arm64", "cout", "scale", "pricing"],
    ),
    KnowledgeSnippet(
        id="carbon_neso",
        topic="carbon",
        content=(
            "Planification Eco-Carbone CI/CD : L'intensité carbone du réseau électrique varie de 40 à 350 gCO2/kWh "
            "selon la disponibilité éolienne/solaire et la demande crête. Les jobs non urgents (tests nocturnes, "
            "builds de maintenance) peuvent être différés dans une fenêtre de 6h à 24h pour s'exécuter lors des creux "
            "d'émissions de CO2, générant une réduction moyenne de -20% à -40% d'impact environnemental."
        ),
        keywords=["carbon", "co2", "neso", "green", "scheduler", "electricite", "delay", "intensity"],
    ),
    KnowledgeSnippet(
        id="test_impact_analysis",
        topic="test",
        content=(
            "Sélection Intelligente de Tests (TIA) : Dans les dépôts volumineux, exécuter l'ensemble des suites de tests "
            "sur chaque PR est contre-productif. L'analyse d'impact par graphe de dépendance et corrélation de commits "
            "sélectionne uniquement les tests couvrant les modules altérés, réduisant le temps de validation de 50% à 70% "
            "avec un risque de non-détection quasi nul (filet de sécurité par exécution complète sur le merge main)."
        ),
        keywords=["test", "impact", "selection", "tia", "dependance", "pytest", "pr", "fast"],
    ),
]


class KnowledgeRetriever:
    """Moteur RAG par scoring lexical et pertinence contextuelle."""
    def __init__(self, snippets: List[KnowledgeSnippet] = KNOWLEDGE_BASE):
        self.snippets = snippets

    def retrieve(self, query: str, top_k: int = 2) -> List[KnowledgeSnippet]:
        tokens = set(query.lower().replace("-", " ").replace("_", " ").split())
        scored: List[Tuple[float, KnowledgeSnippet]] = []

        for snip in self.snippets:
            # Score par correspondance de mots-clés
            kw_matches = sum(1 for kw in snip.keywords if kw in query.lower())
            
            # Score par correspondance textuelle
            snip_tokens = set(snip.content.lower().split())
            intersection = len(tokens.intersection(snip_tokens))
            score = (kw_matches * 3.0) + intersection
            if score > 0:
                scored.append((score, snip))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [item[1] for item in scored[:top_k]]
