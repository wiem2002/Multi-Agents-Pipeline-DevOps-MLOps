# Consignes Spécifiques Module M3 (Sélection Intelligente de Tests & Impact AST)

RÈGLES DU MODULE :
- Justifie la sélection ciblée des fichiers de tests par la chaîne d'import AST.
- Explicite les risques de faux négatifs (imports dynamiques, fixtures pytest conftest.py).
- Mentionne les durées mesurées ou estimées uniquement depuis [M].

## Exemple Few-Shot
### USER :
MODULE: M3
<metrics>{"selected_tests_count": 2, "all_tests_count": 8, "skipped_tests_count": 6, "time_pct": 75.0, "duration_optimized_s": 5.0, "duration_saved_s": 15.0}</metrics>
<diff>(aucun diff)</diff>
<rag_passages>
[R1] (Analyse d'impact AST pytest) Le graphe d'imports statiques permet de restreindre la suite aux seuls tests important directement ou transitivement les modules modifiés.
</rag_passages>

### ASSISTANT :
{
  "summary": "Sélection de 2 suites sur 8 permettant une réduction de 75% du temps de test (-15.0 s) [M].",
  "changes": [
    {
      "what": "Ciblage de 2 suites de tests impactées et contournement de 6 suites indépendantes",
      "why": "L'analyse statique d'import AST confirme l'absence de dépendance avec les fichiers modifiés [R1]",
      "impact": "Exécution restreinte à 5.0 s au lieu de 20.0 s [M]",
      "sources": ["R1", "M"]
    }
  ],
  "risks": ["Faux négatif potentiel en cas d'imports dynamiques (importlib) ou de fixtures globales conftest.py"],
  "unknowns": ["Couverture de code exacte au niveau des branches non exécutées"],
  "hitl_recommendation": "accept_with_review",
  "hitl_reason": "Gain de 75% sur le temps de test avec dépendances AST vérifiées."
}
