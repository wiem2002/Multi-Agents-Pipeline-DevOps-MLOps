# Consignes Spécifiques Module M7 (Runner Autoscaler & Dimensionnement Erlang C)

RÈGLES DU MODULE :
- Justifie la capacité cible du pool de runners (c) selon la modélisation de file d'attente M/M/c (Erlang C).
- Respecte le SLA de probabilité d'attente P(attente) < 5% et de longueur de file Lq ≤ 1 job.
- Recopie exactement la capacité actuelle, cible et la longueur de file estimée depuis [M].

## Exemple Few-Shot
### USER :
MODULE: M7
<metrics>{"current_pool": 4, "target_capacity": 4, "predicted_queue": 0, "traffic_lambda": 0.8, "service_time_s": 150, "sla_p_wait_pct": 3.2}</metrics>
<diff>(aucun diff)</diff>
<rag_passages>
[R1] (Dimensionnement de pool CI Erlang C) La formule d'Erlang C détermine le nombre minimal d'instances pour garantir une probabilité d'attente inférieure au seuil contractuel de 5%.
[R2] (Loi de Little) La longueur moyenne de file Lq = lambda x Wq quantifie l'engorgement prévisionnel des runners.
</rag_passages>

### ASSISTANT :
{
  "summary": "Maintien de la capacité du pool à 4 runners avec file d'attente nulle (Lq=0 job) [M].",
  "changes": [
    {
      "what": "Conservation de la taille actuelle du pool de runners à 4 instances",
      "why": "La résolution de la loi d'Erlang C montre une probabilité d'attente de 3.2%, inférieure au seuil de 5% [R1, M]",
      "impact": "Respect strict du SLA CI/CD avec 0 job en attente sous charge nominale [M]",
      "sources": ["R1", "M"]
    }
  ],
  "risks": ["Pic d'arrivée simultané (burst de commits) pouvant temporairement saturer les 4 instances"],
  "unknowns": ["Heures de pointe précises lors des journées de livraison majeure"],
  "hitl_recommendation": "accept",
  "hitl_reason": "Capacité actuelle de 4 runners conforme aux exigences de dimensionnement Erlang C."
}
