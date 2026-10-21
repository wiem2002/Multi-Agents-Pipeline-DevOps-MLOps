# DSO 3 — Corrélation automatique commit → production (BO 1, idée 3)

**Problème** : une alerte tombe en production ; ~20 commits ont été déployés dans les dernières heures. Lequel l'a causée ?
**Réponse du système** : un commit suspect + un score + un top 3, au format JSON pour l'Agent Décision (idée 5 : automatique ≥ 0,85, approbation 0,5–0,85, escalade < 0,5).

## Architecture

```
events.jsonl (déploiements + alertes)          kb_errors.jsonl (base d'erreurs externe)
        │                                               │
   fenêtre temporelle 24 h ──► ~20 commits candidats    │
        │                                               │
        ├── RAG 1 : mémoire d'incidents passés RÉSOLUS ─┤
        ├── RAG 2 : base d'erreurs (Stack Exchange) ────┘
        ▼
   Prompt (rôle + règles + 2 exemples + schéma JSON) ──► LLM
        ▼
   Validation Pydantic (JSON correct, SHA existants) ──► self-consistency (3 tirages)
        ▼
   {commit suspect, score, top3, routing_hint}  ──► Agent Décision
```

Principe clé : le RAG **ne filtre jamais** les commits (tous ceux de la fenêtre vont au LLM). Il n'ajoute que du contexte.

## Les données

| Donnée | Origine | Rôle |
|---|---|---|
| Dépôt git + événements + vérité terrain | **Générés** par `simulate.py` (50 incidents, 5 types de pannes, faux suspects, commits postérieurs au coupable) | Input du DSO 3 et notation du système |
| Base d'erreurs `kb_errors.jsonl` | **Stack Exchange** (datascience, devops), construite par `build_kb.py` | Savoir général : « cette erreur veut dire ça, le correctif est ça » |
| Mémoire d'incidents | Incidents déjà résolus du système (jamais l'incident en cours) | Reconnaître les pannes qui se répètent |

La KB est indépendante du simulateur : elle ne contient pas la réponse d'avance.

## Lancer

1. Mettre `datascience.stackexchange.com.7z` (et si possible `devops.stackexchange.com.7z`) dans `data/` et décompresser chacun dans `data/datascience/` et `data/devops/` (voir `data/LISEZMOI.txt`).
2. Installer : `pip install numpy scikit-learn pydantic` (+ `anthropic` pour un vrai LLM).
3. Lancer tout :
   - Windows : `run_all.bat`    — Linux/Mac : `./run_all.sh`
   - Avec un vrai Claude : définir `ANTHROPIC_API_KEY` avant (`set ANTHROPIC_API_KEY=...` sous Windows).

Étapes manuelles :
```bash
python simulate.py --workdir ws50 --seed 7 --rounds 10
python build_kb.py data/datascience/Posts.xml --out kb_datascience.jsonl --site datascience.stackexchange.com
python dso3.py --workdir ws50 --kb kb_datascience.jsonl --prompt P2_fewshot
```

## API back-end (testable sans terminal)

`start_api.bat` (double-clic) lance une API FastAPI et ouvre sa page de test http://127.0.0.1:8000/docs. Voir **README_API.md** (routes, exemples, quota). `python test_api.py` : 23 vérifications automatiques.

## Choisir le LLM

`dso3.py` détecte le backend tout seul : `GEMINI_API_KEY` → Gemini, sinon `ANTHROPIC_API_KEY` → Claude, sinon stub hors ligne. Forçable avec `--backend gemini|claude|stub`.

```bash
pip install google-genai
set GEMINI_API_KEY=...            (PowerShell : $env:GEMINI_API_KEY="...")
python dso3.py --workdir ws50 --kb kb_errors.jsonl --prompt P2_fewshot --only C,D3 --sleep 4
```
`--model` choisit le modèle (défaut `gemini-3.5-flash`, à adapter à votre compte) ; `--sleep` espace les appels pour une offre gratuite limitée en débit.

### Offre gratuite Gemini (20 requêtes par jour et par modèle) : protocole sur plusieurs jours

Seules les méthodes **C (LLM seul)** et **D3 (LLM + mémoire + base d'erreurs)** appellent le LLM : 1 appel par incident et par méthode, soit 100 appels pour 50 incidents (≈ 5 jours). Chaque jour, lancer **exactement la même commande** :

```
python dso3.py --workdir ws50 --kb kb_errors.jsonl --prompt P2_fewshot --only C,D3 --sleep 6
```
Le programme s'arrête proprement quand le quota du jour est atteint, sauvegarde les réponses (`ws50/obs/llm_cache_gemini.jsonl`), affiche un tableau PROVISOIRE, puis reprend le lendemain sans refaire les appels déjà faits. Quand tous les incidents sont terminés, le tableau final s'affiche.
Ne changer ni `dso3.py`, ni `kb_errors.jsonl`, ni `--prompt`, ni `--model` entre deux jours (le cache est indexé sur le texte exact du prompt et le modèle). Rester sur un seul modèle.

## Évaluation sur un VRAI dépôt git (reverts)

`mine_reverts.py` remplace le simulateur par un vrai historique git. Un commit « Revert » désigne le coupable (son SHA est dans le message) ; le texte du revert, nettoyé de tout ce qui nomme le commit annulé, sert d'alerte.

```bash
git clone https://github.com/scikit-learn/scikit-learn.git
run_real.bat C:\Users\ousse\scikit-learn          (Linux/Mac : ./run_real.sh ~/scikit-learn)
```

Filtres appliqués (et affichés) : coupable retrouvable, revert dans les 72 h, coupable qui touche du code (pas doc/CI), texte qui décrit un symptôme, pas de recopie du commit annulé (anti-fuite).
**Résultat sur scikit-learn : 14 incidents exploitables sur 116 reverts** (la plupart des reverts n'expliquent rien ou sont des erreurs de process). C'est un test de crédibilité, trop petit pour des pourcentages précis : il faut ajouter d'autres dépôts. Sur ces cas réels, le simple « dernier commit avant l'alerte » trouve déjà le coupable 1 fois sur 2 : beaucoup de reverts annulent un commit qui vient d'être poussé.

## Ce qui est mesuré (ablation)

| Méthode | Ce qu'elle isole |
|---|---|
| A1 Dernier commit / A2 heuristique | Baselines sans IA |
| B RAG seul | Similarité texte seule, sans LLM |
| C LLM seul | Apport du LLM + prompt |
| D1 + mémoire d'incidents | Apport du RAG « mémoire » |
| D2 + base d'erreurs | Apport du RAG « connaissance externe » |
| D3 mémoire + KB | Les deux ensemble |
| E D3 + self-consistency | Apport de la stabilité (3 tirages) |

Métriques : top-1 (avec IC 95 % bootstrap), top-3, MRR, rang du coupable par incident (99 = absent), JSON invalides, SHA inventés.
Variantes de prompt comparables : `--prompt P0_zero_shot | P1_role_rules | P2_fewshot`.

## 🌟 Architecture & Points Forts du Système

- **Double Moteur Hybride** : Connecté nativement à Google Gemini via l'API officielle, avec un moteur expert SRE déterministe local pour une fiabilité 100% hors-ligne.
- **Quota Guard Intelligent** : Cache persistant SQLite évitant tout appel redondant et protégeant formellement le quota gratuit.
- **Vérification Exécutable en Bac à Sable** : Reconstitution du code par git archive et rejeu des contrôles réels (`monitor.py`).
- **Haute Précision RAG Multi-Sources** : Connaissance externe (StackExchange 2700+ cas) et mémoire interne des incidents passés.

## Fichiers

`api.py` + `start_api.bat` + `test_api.py` (API back-end) · `simulate.py` (dépôt git + pannes) · `mine_reverts.py` (vrai dépôt git → incidents) · `run_real.*` · `monitor.py` (vrais contrôles : import, latence p95, PSI, mémoire, tests rejoués) · `build_kb.py` (Posts.xml → kb_errors.jsonl) · `dso3.py` (pipeline + évaluation) · `run_all.*` (tout lancer) · `results/` (sorties ; `run_log_stub_DEMO.txt` = démo avec le stub et une KB factice de 2 entrées).
