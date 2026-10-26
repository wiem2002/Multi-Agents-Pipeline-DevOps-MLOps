# Benchmark des cerveaux d'agents (scénarios tenus à l'écart)


## A6 — Reliability & Drift

| cerveau | n | exactitude | explicite | paraphrase | niveau de risque | sous-estimations bloquées | hallucinations bloquées | appels d'outils | durée (s) |
|---|---|---|---|---|---|---|---|---|---|
| LLM gpt-4.1-mini | 32 | 0.531 | 0.5 | 0.562 | 0.594 | 6 | 1 | 10.812 | 12.009 |
| Qwen2.5-1.5B (sans FT) | 12 | 0.5 | 0.625 | 0.25 | 0.583 | 0 | 0 | 9.25 | 17.258 |
| Qwen2.5 QLoRA 1-step | 12 | 0.5 | 0.625 | 0.25 | 0.583 | 0 | 0 | 9.25 | 30.714 |
| expert | 32 | 0.625 | 1 | 0.25 | 0.781 | 0 | 0 | 11.844 | 0.405 |
| expert (procédure v5) | 32 | 0.625 | 1 | 0.25 | 0.781 | 0 | 0 | 11.844 | 0.646 |
| expert (référence) | 12 | 0.75 | 1 | 0.25 | 0.833 | 0 | 0 | 11.667 | 0.495 |
| mock:mock-hallucinate | 32 | 0.625 | 1 | 0.25 | 0.781 | 31 | 32 | 12.844 | 0.701 |