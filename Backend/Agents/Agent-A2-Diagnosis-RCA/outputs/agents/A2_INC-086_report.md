# Rapport d'incident INC-086 — training-pipeline
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** training-pipeline : job_failure_rate à 1.0 (normal 0.02). Hypothèse principale, à confirmer : Saturation mémoire du conteneur / GPU (suspectée) (LOG-201, LOG-202, LOG-203, MET-86). Incident similaire : INC-044. Prochaine vérification : consulter la courbe mémoire du pod sur 1 h.

## Chronologie
- `2026-10-15T14:52:00Z` [log] **LOG-201** — ERROR torch.cuda.OutOfMemoryError: CUDA out of memory. Tried to allocate 2048 MiB
- `2026-10-15T14:53:00Z` [log] **LOG-203** — ERROR worker 3 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-15T14:54:00Z` [metric] **MET-86** — gpu memory usage 99% of 16GB on runner gpu-02
- `2026-10-15T15:00:00Z` [log (fenêtre)] **LOG-202** — ERROR torch.cuda.OutOfMemoryError: CUDA out of memory. Tried to allocate 1024 MiB
- `2026-10-15T15:00:00Z` [A1] **INC-086-DETECT** — A1 AnomalyEvent: job_failure_rate=1.0 (baseline 0.02)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 1.0) — Saturation mémoire du conteneur / GPU (suspectée)
   - Preuves : LOG-201, LOG-202, LOG-203, MET-86
   - Vérifications suivantes : consulter la courbe mémoire du pod sur 1 h; comparer batch size / limites avant-après

**Incidents similaires (mémoire) :** INC-044

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-086 — 5 faits, 0 donnée(s) manquante(s), 0 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte H1 → LOG-203 → INC-086-ALERT (force 0.79) · fichier outputs/agents/A2_INC-086_causal_graph.svg
**Procédures à suivre (RAG) :** RB-INF-02, RB-INF-04
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)