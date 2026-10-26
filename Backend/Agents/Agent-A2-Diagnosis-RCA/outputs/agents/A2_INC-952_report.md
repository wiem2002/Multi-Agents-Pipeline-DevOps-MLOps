# Rapport d'incident INC-952 — reco-batch
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-952 sur le service reco-batch est très probablement dû à un conflit de dépendance causé par la mise à jour de pydantic de la version 1.10.13 vers >=2.0, entraînant un ImportError sur 'BaseSettings' (preuves CI-816, DEP-879, LOG-123, LOG-221). Cette hypothèse est la mieux soutenue par les preuves et la chronologie. Une erreur de configuration est suspectée mais moins probable, et une saturation des ressources est peu probable vu les métriques normales. Prochaine vérification recommandée : comparer les dépendances installées dans l'image déployée avec celles attendues en entraînement.

## Chronologie
- `2026-10-16T15:33:00Z` [ci] **CI-816** — RUN-281 docker build: Successfully installed pydantic-2.8.2
- `2026-10-16T15:49:00Z` [deploy] **DEP-879** — Deployment D-283 commit 56689c: requirements.txt pydantic==1.10.13 -> pydantic>=2.0
- `2026-10-16T15:56:00Z` [log] **LOG-123** — ERROR Worker failed to boot: ImportError: cannot import name 'BaseSettings' from 'pydantic'
- `2026-10-16T15:58:00Z` [metric] **MET-797** — node memory usage 57% (normal range 55-70%)
- `2026-10-16T16:00:00Z` [log (fenêtre)] **LOG-221** — ERROR Worker failed to boot: ImportError: cannot import name 'BaseSettings' from 'pydantic'
- `2026-10-16T16:00:00Z` [A1] **INC-952-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.07 (baseline 0.002)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.82) — Mise à jour de pydantic 1.10.13 vers >=2.0 causant un ImportError sur BaseSettings (suspecté)
   - Preuves : DEP-879, CI-816, LOG-123, LOG-221
   - Vérifications suivantes : image_packages
2. **CONFIG_ERROR** (soutien 0.17) — Erreur de configuration liée à une variable d'environnement ou chemin manquant provoquant l'échec du worker (suspecté)
   - Preuves : LOG-123, LOG-221
   - Vérifications suivantes : config_diff
3. **RESOURCE_EXHAUSTION** (soutien 0.02) — Saturation des ressources node improbable car métriques mémoire normales (suspecté)
   - Preuves : MET-797
   - Vérifications suivantes : memory_history

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-952 — 7 faits, 1 donnée(s) manquante(s), 3 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-879 → H1 → LOG-123 → INC-952-ALERT (force 0.57) · fichier outputs/agents/A2_INC-952_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-03, RB-CFG-01, RB-CASC-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)