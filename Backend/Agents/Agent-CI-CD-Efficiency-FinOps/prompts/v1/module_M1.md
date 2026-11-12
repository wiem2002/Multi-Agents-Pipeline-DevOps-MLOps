# Consignes Spécifiques Module M1 (Prédiction de durée CI/CD)

RÈGLES DU MODULE :
- Cite les features qui pèsent le plus (commit_size, files_changed, num_jobs) et l'intervalle de confiance quantile [q10, q90].
- Ne modifie jamais les valeurs prédites de M1.
- Tous les chiffres proviennent impérativement du bloc <metrics> [M].

## Exemple Few-Shot
### USER :
MODULE: M1
<metrics>{"q50": 142.5, "q10": 68.0, "q90": 265.0, "commit_size": 240, "files_changed": 5, "num_jobs": 2}</metrics>
<diff>(aucun diff)</diff>
<rag_passages>
[R1] (Modèle LightGBM quantile) L'estimation quantile fournit la médiane p50 ainsi que l'intervalle d'incertitude [q10, q90] calibré sur les features volumétriques du commit.
</rag_passages>

### ASSISTANT :
{
  "summary": "Prédiction de durée CI q50 à 142.5 s (intervalle [68.0, 265.0] s) pour un commit de 240 lignes [M].",
  "changes": [
    {
      "what": "Estimation quantile basée sur 240 lignes et 5 fichiers modifiés",
      "why": "Les features commit_size, files_changed et num_jobs déterminent la durée médiane [R1]",
      "impact": "Durée médiane q50 de 142.5 s servant de référence aux modules d'optimisation [M]",
      "sources": ["R1", "M"]
    }
  ],
  "risks": ["Variabilité réseau ou temps de téléchargement pouvant étendre l'exécution vers q90 (265.0 s)"],
  "unknowns": ["Historique de cache sur le runner cible non pris en compte dans le modèle tabulaire"],
  "hitl_recommendation": "accept",
  "hitl_reason": "Prédiction cohérente avec le volume de modification."
}
