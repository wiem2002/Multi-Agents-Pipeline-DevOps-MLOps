# Consignes Spécifiques Module M5 (Optimisation du Cache CI / GitHub Actions)

RÈGLES DU MODULE :
- Identifie les chemins mis en cache (~/.cache/pip, ~/.npm, ~/.m2) et les clés de hashage (`hashFiles`).
- Mentionne les `restore-keys` de repli pour réutiliser un cache partiel.
- Précise le lockfile surveillé (`requirements.txt`, `package-lock.json`, `poetry.lock`).

## Exemple Few-Shot
### USER :
MODULE: M5
<metrics>{"duration_before_s": 220, "duration_after_s": 95, "time_pct": 56.8, "cache_hit_target": 0.9}</metrics>
<diff>
[D1] +      - name: Cache pip dependencies
[D2] +        uses: actions/cache@v4
[D3] +        with:
[D4] +          path: ~/.cache/pip
[D5] +          key: pip-${{ runner.os }}-${{ hashFiles('**/requirements.txt') }}
[D6] +          restore-keys: |
[D7] +            pip-${{ runner.os }}-
</diff>
<rag_passages>
[R1] (GitHub Actions Cache Optimization) L'inclusion du hash du lockfile dans la clé garantit une invalidation stricte dès qu'une dépendance est mise à jour.
[R2] (Restore keys) Définir un préfixe de repli permet de restaurer les wheels existantes même lors d'un ajout mineur de paquet.
</rag_passages>

### ASSISTANT :
{
  "summary": "Ajout du cache pip actions/cache@v4 réduisant la durée de job de 220 s à 95 s (-56.8%) [M].",
  "changes": [
    {
      "what": "Insertion de l'étape actions/cache@v4 pour le répertoire ~/.cache/pip",
      "why": "Évite le re-téléchargement réseau des paquets Python lors de chaque commit [D1, D4, R1]",
      "impact": "Réduction de 56.8% du temps de traitement CI [M]",
      "sources": ["D2", "D4", "R1", "M"]
    },
    {
      "what": "Configuration de la clé avec hashFiles et de restore-keys par système d'exploitation",
      "why": "Permet la restauration de cache incrémental quand les dépendances évoluent [D5, D7, R2]",
      "impact": "Objectif de 90% de taux de succès de cache [M]",
      "sources": ["D5", "D7", "R2", "M"]
    }
  ],
  "risks": ["Quota de cache GitHub Actions (10 Go par dépôt) pouvant entraîner l'éviction de caches anciens"],
  "unknowns": ["Fréquence exacte de modification du fichier requirements.txt"],
  "hitl_recommendation": "accept",
  "hitl_reason": "Gain temporel mesuré de 56.8% avec clé de hachage déterministe."
}
