# Évaluation de fiabilité — web-checkout (resilience_check)
**Niveau de risque :** MEDIUM
**Plancher calculé par la politique :** MEDIUM

**Synthèse.** web-checkout : la bascule ne fonctionnerait pas en l'état ; risque MEDIUM, dépendance(s) bloquante(s) redis

## Constats (signaux calculés par les modèles A6)
- **A6-S07:web-checkout** · `RECOVERY_NOT_READY` — dépendance(s) absente(s) de la région de secours : redis; model-registry : dernier exercice de bascule il y a 210 jours (> 90); prediction-api : capacité de secours 2/6 réplicas → runbook RB-DR-01
- **A6-S05:web-checkout** · `NO_CASCADE` — si le service tombait, services exposés : aucun service

## Vérifications recommandées (lecture seule)
- lire l'état de réplication des dépendances bloquantes et le compte rendu du dernier exercice de bascule

## Limites
- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes
- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL