# 🛡️ DSO 3 — Studio MLOps & SRE Multi-Agents : Détection, Correction & Immunité

Système complet et autonome en boucle fermée :
- 🎯 **Agent 1 (Détection & Diagnostic)** : Corrélation automatique **Commit ➔ Production** avec RAG Hybride Multi-Sources et Prompt CoT.
- 🛠️ **Agent 2 (Correction Vérifiée)** : Correction chirurgicale en bac à sable isolé (revert + patch) et rejeu d'observabilité (`monitor.py`).
- 🛡️ **Agent 3 (Immunité & Post-Mortem SRE)** : Synthèse automatique de tests de non-régression (`pytest`), validation birectionnelle d'immunité, simulation de déploiement Canary et génération de rapports Post-Mortems SRE Blameless standardisés.
- 🗄️ **Base de Données Unifiée SQLite** (`dso3.db`) avec schéma relationnel, indexation et traçabilité.
- 🧩 **Moteur RAG Hybride Multi-Sources** : Dense (TF-IDF sublinéaire) + Lexical (BM25) + Fusion RRF sur Incidents résolus, Base technique StackExchange (2700+ cas) et Mémoire des Agents.
- 🔬 **Prompt Engineering Studio** : Zero-Shot (P0), Role+Rules (P1), Few-Shot Dynamique (P2), Chain of Thought (P3 CoT) et Auto-Réparation avec validation Pydantic stricte.
- 🧠 **Hub de Fine-Tuning LoRA / QLoRA** : Génération de jeux de données d'instructions (`train.jsonl`, `val.jsonl`), entraînement simulé/local avec courbe de perte, et export pour Google Colab (GPU T4 gratuit).
- 🛡️ **Quota Guard & Cache Strict** : Limiteur rigoureux protégeant le compte de l'utilisateur contre le dépassement du quota journalier gratuit (**max 20 requêtes/jour**), avec cache déterministe (0 token) et bascule transparente sur moteur local hors-ligne.

---

## 🚀 Démarrage Rapide

### Option 1 : Interface Streamlit (Recommandé)
Double-cliquez sur `start_streamlit.bat` (ou dans le terminal) :
```bash
.\start_streamlit.bat
```
L'interface s'ouvre à l'adresse **http://localhost:8501**.

### Option 2 : API FastAPI Back-End
Dans `dso3_final` :
```bash
cd dso3_final
.\start_api.bat
```
Documentation Swagger interactive : **http://127.0.0.1:8000/docs**.

### Option 3 : Évaluation en Ligne de Commande
```bash
cd dso3_final
python agent2.py --eval --n 5
```

---

## 📂 Architecture des Fichiers

| Fichier | Rôle |
|---|---|
| `dso3_final/app_streamlit.py` | Interface Streamlit complète à 9 onglets (Détection, Correction, Immunité, DB, RAG, Prompts, LoRA, Évaluation, Quota). |
| `dso3_final/agent3.py` | Agent 3 d'immunité CI/CD, post-mortem SRE blameless et déploiement progressif Canary. |
| `dso3_final/agent2.py` | Agent 2 de correction vérifiée en bac à sable (revert + patch chirurgical + `monitor.py` replay). |
| `dso3_final/dso3.py` | Cœur algorithmique de l'Agent 1 (corrélation commit -> alerte, ablations et statistiques). |
| `dso3_final/db.py` | Gestionnaire de la base SQLite (`dso3.db`), synchronisation JSONL, historique, quota tracker, post-mortems et tests d'immunité. |
| `dso3_final/monitor.py` | Contrôles réels d'observabilité (import, latence p95, dérive PSI, mémoire OOM, tests flaky). |
| `dso3_final/finetune_colab.ipynb` | Notebook Jupyter prêt pour Google Colab avec GPU T4 gratuit. |
