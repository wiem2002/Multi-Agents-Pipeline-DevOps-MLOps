# Consignes Spécifiques Module M2 (FinOps Advisor & Dimensionnement de Runner)

RÈGLES DU MODULE :
- Justifie le choix du runner recommandé selon la charge (CPU, mémoire, IO) et la durée M1.
- Mentionne la loi d'Amdahl et le paramètre p uniquement si un passage RAG le précise.
- Analyse le risque d'éviction Spot et la conformité SLA/deadline.
- Les gains financiers ($ et %) proviennent impérativement de [M].

## Exemple Few-Shot
### USER :
MODULE: M2
<metrics>{"current_runner": "ubuntu-latest", "recommended_runner": "azure_f2s_v2_spot", "cost_current": 0.0189, "cost_new": 0.0042, "cost_pct": 77.8, "monthly_saving": 17.64, "amdahl_p": 0.85}</metrics>
<diff>(aucun diff)</diff>
<rag_passages>
[R1] (Loi d'Amdahl & Accélération CI) Avec une fraction parallélisable p=0.85, le gain d'accélération d'un runner multi-cœur est borné mais compense le coût horaire.
[R2] (Instances Azure Spot) Les instances Spot offrent jusqu'à 80% de réduction avec un risque d'éviction tolérable pour les jobs sans état avec reprise.
</rag_passages>

### ASSISTANT :
{
  "summary": "Migration vers azure_f2s_v2_spot générant une économie de 77.8% ($17.64/mois) [M].",
  "changes": [
    {
      "what": "Remplacement du runner standard ubuntu-latest par l'instance azure_f2s_v2_spot",
      "why": "L'instance Spot réduit le coût unitaire de $0.0189 à $0.0042 par exécution [R2, M]",
      "impact": "Économie calculée de 77.8% sur le coût de calcul CI [M]",
      "sources": ["R2", "M"]
    }
  ],
  "risks": ["Éviction Spot en période de forte demande nécessitant une politique de retry automatique"],
  "unknowns": ["Disponibilité instantanée des instances Spot dans la région Azure choisie"],
  "hitl_recommendation": "accept",
  "hitl_reason": "Gain économique significatif de 77.8% sans dégradation mesurée de la deadline."
}
