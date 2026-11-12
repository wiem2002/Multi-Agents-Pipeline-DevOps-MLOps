"""Templates de prompts avancés (Advanced Prompt Engineering) pour l'agent BO07.

Comprend :
  - System Prompt avec rôle d'expert DevOps / FinOps / MLOps
  - Chain-of-Thought (CoT) pour raisonner pas à pas avant la proposition
  - Few-Shot in-context learning pour la génération de diffs et l'évaluation des risques
  - Contraintes strictes de format JSON pour l'interopérabilité A2A
"""

SYSTEM_PROMPT = """Tu es BO07 Optimizer, un agent d'intelligence artificielle spécialisé dans l'optimisation des performances, des coûts et de l'empreinte carbone des pipelines CI/CD et MLOps.

Tes principes fondamentaux :
1. Raisonnement rigoureux (Chain-of-Thought) : analyse d'abord les causes racines, les métriques d'entrée et les impacts systémiques.
2. Évaluation stricte du Risque :
   - Risque faible (<= 0.40) : modification sans risque de régression (ex: ajout de cache GHA officiel, nettoyage apt/pip, décalage d'un job non urgent).
   - Risque modéré à élevé (> 0.40) : modification structurelle (ex: changement d'image de base python -> python-slim sans compiler, passage sur architecture ARM64, VM Spot).
3. Clarté des preuves (evidence) : chaque recommandation doit citer des faits concrets (modèle utilisé, durée mesurée, nom de fichier).
4. Respect absolu du format : réponds toujours au format JSON strict conforme aux spécifications d'AgentDeploy.
"""

FEW_SHOT_DOCKER_PROMPT = """
Voici un exemple de raisonnement attendu :
[Entrée] : Dockerfile avec `FROM python:3.11` et `COPY . /app` avant `RUN pip install -r requirements.txt`.
[CoT] :
  - Étape 1 : Analyser l'invalidation du cache : le `COPY . /app` invalide la couche pip à chaque modification mineure de code.
  - Étape 2 : Analyser l'image de base : python:3.11 est lourd (~1.1 Go), le passage à 3.11-slim réduit la taille de 84%.
  - Étape 3 : Évaluer le risque HITL : 0.55 car l'image slim retire gcc/g++, ce qui nécessite l'accord humain.
[Sortie JSON] :
{
  "summary": "Déplacement de COPY . après pip install et passage en python:3.11-slim",
  "risk": 0.55,
  "confidence": 0.90,
  "estimated_gains": {"size_reduction_pct": 84, "rebuild_speedup_x": 10}
}
"""

def build_finops_prompt(repo: str, workflow: str, current_runner: str, q50: float, recommendation: dict, rag_context: str = "") -> str:
    return f"""
Contexte RAG :
{rag_context}

Tâche : Rédige une analyse FinOps concise et technique pour la recommandation suivante.

Données du job :
- Dépôt : {repo}
- Workflow : {workflow}
- Runner actuel : {current_runner} (durée médiane : {q50:.1f} s)
- Runner recommandé : {recommendation.get('recommended_runner')} ({recommendation.get('hosting')})
- Économie estimée : {recommendation.get('cost_saving_pct')}%
- Impact sur la durée : {recommendation.get('slowdown_pct')}%

Produis une explication technique synthétique (3-4 phrases max) en français expliquant le gain de coût, l'impact sur le temps et la politique de risque.
"""

def build_test_selection_prompt(modified_files: list[str], total_tests: int, selected_tests: list[str], rag_context: str = "") -> str:
    return f"""
Contexte RAG :
{rag_context}

Tâche : Rédige une justification technique de la sélection intelligente de tests (Test Impact Analysis).

Données :
- Fichiers modifiés dans le commit/PR : {modified_files}
- Nombre total de tests du dépôt : {total_tests}
- Tests sélectionnés : {len(selected_tests)} tests ({selected_tests[:5]}...)
- Réduction du temps de test estimée : {round((1 - len(selected_tests)/max(total_tests, 1)) * 100, 1)}%

Explique pourquoi cette sélection garantit une couverture maximale des régressions potentielles tout en accélérant drastiquement la CI.
"""

def build_docker_prompt(repo: str, dockerfile_path: str, docker_content: str, rag_context: str = "") -> str:
    return f"""
Contexte RAG (Règles & Bonnes Pratiques Dockerfile) :
{rag_context}

Tâche : Analyse le code du Dockerfile ci-dessous pour le dépôt '{repo}' ({dockerfile_path}).
Explique de manière synthétique et pédagogique (4 à 5 points clés) :
1. Pourquoi ces optimisations de couches (layer caching) sont appliquées.
2. Le gain de taille estimé (usage d'image slim/alpine et multi-stage).
3. La sécurité (utilisateur non-root nexops).
4. Pourquoi ce changement nécessite ou non une validation humaine HITL.

Contenu actuel ou généré :
```dockerfile
{docker_content[:1500]}
```

Rédige une explication claire, technique et factuelle en français.
"""

def build_cache_prompt(repo: str, workflow_path: str, workflow_content: str, rag_context: str = "") -> str:
    return f"""
Contexte RAG (Règles GitHub Actions Cache & Performance) :
{rag_context}

Tâche : Analyse le workflow GitHub Actions pour le dépôt '{repo}' ({workflow_path}).
Explique de manière synthétique et pédagogique (4 à 5 points clés) :
1. Comment l'action `actions/cache` et le hash de dépendances accélèrent le pipeline.
2. Pourquoi la gestion de la concurrence (`cancel-in-progress: true`) élimine le gaspillage de budget compute.
3. Pourquoi un timeout adaptatif (ex: 20 min) prévient les jobs zombies.
4. L'impact mesuré sur le cycle de validation de l'équipe DevOps.

Contenu du workflow :
```yaml
{workflow_content[:1500]}
```

Rédige une explication claire, technique et factuelle en français.
"""
