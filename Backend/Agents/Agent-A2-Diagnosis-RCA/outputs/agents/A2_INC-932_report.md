# Rapport d'incident INC-932 — reco-batch
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** La cause racine probable est un conflit de dépendance suite à la montée de version de pydantic 1.10.13 vers >=2.0, entraînant un ImportError sur BaseSettings (preuves DEP-448, LOG-142, LOG-188, LOG-245). Une erreur de configuration est suspectée en second lieu, mais affaiblie par la métrique mémoire normale (preuves DEP-448, LOG-155, LOG-189, MET-293). La saturation des ressources est peu probable. Prochaines vérifications en lecture seule : comparer les packages installés dans l'image et l'environnement d'exécution, vérifier les variables d'environnement et chemins de configuration.

## Chronologie
- `2026-10-02T10:30:00Z` [deploy] **DEP-448** — Deployment D-901 commit c0c40e: requirements.txt pydantic==1.10.13 -> pydantic>=2.0
- `2026-10-02T10:34:00Z` [log] **LOG-142** — ERROR Worker failed to boot: ImportError: cannot import name 'BaseSettings' from 'pydantic'
- `2026-10-02T10:40:00Z` [log] **LOG-155** — ERROR request_id=74794 POST /predict status=503 upstream worker unavailable
- `2026-10-02T10:45:00Z` [log (fenêtre)] **LOG-188** — ERROR Worker failed to boot: ImportError: cannot import name 'BaseSettings' from 'pydantic'
- `2026-10-02T10:45:00Z` [log (fenêtre)] **LOG-245** — ERROR Worker failed to boot: ImportError: cannot import name 'BaseSettings' from 'pydantic'
- `2026-10-02T10:45:00Z` [log (fenêtre)] **LOG-189** — ERROR request_id=74794 POST /predict status=503 upstream worker unavailable
- `2026-10-02T10:45:00Z` [A1] **INC-932-DETECT** — A1 AnomalyEvent: pod_restarts=17 (baseline 0)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.77) — Montée de version de pydantic 1.10.13 vers >=2.0 causant un ImportError sur BaseSettings (suspecté)
   - Preuves : DEP-448, LOG-142, LOG-188, LOG-245
   - Vérifications suivantes : image_packages; code_diff
2. **CONFIG_ERROR** (soutien 0.21) — Erreur de configuration possible liée à une variable d'environnement ou chemin manquant après déploiement (suspecté)
   - Preuves : DEP-448, LOG-155, LOG-189
   - Vérifications suivantes : config_diff

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-932 — 8 faits, 1 donnée(s) manquante(s), 3 point(s) de vigilance, cohérence OK
**Procédures à suivre (RAG) :** RB-DEP-03, RB-CFG-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)