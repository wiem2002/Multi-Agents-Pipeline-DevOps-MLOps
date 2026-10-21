# 🛡️ DSO 3 — Studio MLOps & SRE Multi-Agents : Détection & Correction Vérifiée

Système complet de corrélation automatique **Commit ➔ Production (Agent 1 / DSO 3)** et de **Correction Vérifiée en Bac à Sable (Agent 2)** intégrant :
- 🗄️ **Base de Données Unifiée SQLite** (`dso3.db`) avec schéma relationnel, indexation et traçabilité.
- 🧩 **Moteur RAG Hybride Multi-Sources** : Dense (TF-IDF sublinéaire) + Lexical (BM25) + Fusion RRF sur Incidents résolus, Base technique StackExchange (2700+ cas) et Mémoire de l'Agent 2.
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
| `dso3_final/app_streamlit.py` | Interface Streamlit complète à 8 onglets (Détection, Correction, DB, RAG, Prompts, LoRA, Évaluation, Quota). |
| `dso3_final/db.py` | Gestionnaire de la base SQLite (`dso3.db`), synchronisation JSONL, historique et tracker de quota. |
| `dso3_final/rag_engine.py` | RAG Hybride (Dense + BM25 + RRF) interrogeant les incidents passés, la KB StackExchange et la mémoire de l'agent. |
| `dso3_final/prompt_engine.py` | Schémas Pydantic, Few-Shot dynamique, Chain of Thought (CoT) et prompts d'auto-réparation. |
| `dso3_final/fine_tune_hub.py` | Hub de Fine-Tuning LoRA, génération de datasets d'instruction, simulateur d'entraînement et benchmark. |
| `dso3_final/quota_guard.py` | Garde-fou de quota strict (max 20 appels/jour), cache SQLite déterministe et repli local intelligent. |
| `dso3_final/agent2.py` | Agent 2 de correction vérifiée en bac à sable (revert + patch chirurgical + `monitor.py` replay). |
| `dso3_final/dso3.py` | Cœur algorithmique de l'Agent 1 (corrélation commit -> alerte, ablations et statistiques). |
| `dso3_final/monitor.py` | Contrôles réels d'observabilité (import, latence p95, dérive PSI, mémoire OOM, tests flaky). |
| `dso3_final/finetune_colab.ipynb` | Notebook Jupyter prêt pour Google Colab avec GPU T4 gratuit. |
