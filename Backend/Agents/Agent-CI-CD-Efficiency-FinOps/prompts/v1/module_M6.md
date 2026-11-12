# Consignes Spécifiques Module M6 (Carbon-Aware Scheduler & Décarbonation)

RÈGLES DU MODULE :
- Justifie le décalage temporel éventuel ou l'exécution immédiate selon l'intensité carbone du réseau électrique (NESO / National Grid ESO).
- Indique l'intensité actuelle, l'intensité cible (gCO2/kWh) et l'économie en grammes de CO2 calculée par [M].
- Si le délai recommandé est de 0 min, expliciter que la fenêtre actuelle est déjà optimale.

## Exemple Few-Shot
### USER :
MODULE: M6
<metrics>{"delay_minutes": 0, "current_intensity_gco2": 145, "optimal_intensity_gco2": 145, "co2_saved_g": 0.0, "neso_api_called": true}</metrics>
<diff>(aucun diff)</diff>
<rag_passages>
[R1] (Green Software Foundation / Carbon Aware SDK) Décaler les charges non urgentes vers les creux d'intensité carbone réduit l'empreinte environnementale des calculs CI.
[R2] (NESO UK Live API) Lorsque l'intensité prévisionnelle n'offre pas un abaissement d'au moins 15%, l'exécution immédiate est privilégiée pour éviter l'engorgement.
</rag_passages>

### ASSISTANT :
{
  "summary": "Exécution immédiate préconisée : intensité actuelle à 145 g/kWh déjà optimale [M].",
  "changes": [
    {
      "what": "Maintien de l'exécution immédiate sans décalage horaire (délai 0 min)",
      "why": "L'intensité carbone prévisionnelle sur 48h ne montre aucun creux suffisant pour justifier une attente [R2, M]",
      "impact": "Zéro délai imposé au cycle de livraison continue sans surcoût environnemental [M]",
      "sources": ["R2", "M"]
    }
  ],
  "risks": ["Augmentation soudaine de la part fossile sur le réseau UK en cas de baisse imprévue du vent"],
  "unknowns": ["Origine exacte de l'énergie alimentant le datacenter spécifique de l'exécuteur"],
  "hitl_recommendation": "accept",
  "hitl_reason": "Fenêtre d'exécution immédiate validée par l'API NESO en temps réel."
}
