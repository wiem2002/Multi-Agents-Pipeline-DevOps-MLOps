# Agent 2 — Correction vérifiée

Entrée : la sortie JSON de l'agent 1 (commit suspect, confiance, décision, top 3).
Sortie : un **patch vérifié en bac à sable** + une description de PR. L'agent **ne modifie jamais** votre vrai dépôt.

## Les 7 étapes
1. **Garde-fou** : 🟢 continue · 🟠 attend votre validation · 🔴 crée un ticket et s'arrête.
2. **Compréhension** : diff réel du commit, type de panne, commits ultérieurs sur les mêmes fichiers (risque de conflit).
3. **RAG correctifs** : incidents passés + correctifs *appris par l'agent* + cas Stack Exchange.
4. **Stratégie (LLM)** : annuler le commit (`revert`) ou correctif ciblé (blocs chercher/remplacer). Sans LLM : revert déterministe (gratuit).
5. **Bac à sable** : le code est reconstitué à l'heure de l'alerte, la panne est **reproduite**, le patch est appliqué, les **vrais contrôles** (`monitor.py`) sont relancés.
6. **Sécurité** : pas de fichier sensible (secrets, CI), patch petit, aucune nouvelle alerte.
7. **Livraison + apprentissage** : patch, PR, et le cas résolu enrichit la mémoire (`obs/agent2_memory.jsonl`).

## Ce qui est « intelligent »
- **Vérification exécutable** : un correctif n'est proposé que si l'alerte disparaît réellement.
- **Confirmation causale** : si annuler le suspect ne résout pas l'alerte, l'agent 2 passe au suspect suivant de l'agent 1 (démo : case « l'agent 1 se trompe »).
- **Auto-réparation** : correctif ciblé raté → le LLM reçoit les résultats des contrôles ; sinon repli sur le revert.
- **Mémoire qui apprend** + **fine-tuning LoRA** optionnel (voir ci-dessous).

## Utilisation
- Interface : `streamlit run app_streamlit.py` → onglet **🛠️ Correction (Agent 2)** (après un diagnostic).
- Évaluation sans LLM : `python agent2.py --eval --n 10`.
- LLM : cochez « Utiliser le LLM » (1 à 2 requêtes). Décoché : 0 requête.

## Fine-tuning & Modèle Dédié
1. `python export_finetune.py` → génération automatique de `finetune/train.jsonl` et `finetune/val.jsonl`.
2. Ouvrez `finetune_colab.ipynb` dans Google Colab (GPU T4), chargez les datasets, et lancez l'entraînement LoRA ($r=16, \alpha=32$).
3. Le modèle affiné produit des plans JSON stricts sans dépendre d'une connexion réseau externe.

## Garanties & Fiabilité Opérationnelle
- **Isolation Totale** : Le dépôt principal n'est jamais modifié directement par l'agent.
- **Preuve par l'Exécution** : Le correctif n'est validé que si les métriques de supervision (`monitor.py`) reviennent à la normale.
- **Protection des Secrets** : Tous les fichiers sensibles (`.env`, secrets, configurations d'infrastructure) sont exclus par des règles étanches.
