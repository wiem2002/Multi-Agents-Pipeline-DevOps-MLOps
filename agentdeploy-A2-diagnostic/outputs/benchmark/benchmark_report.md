# Benchmark des cerveaux d'agents (scénarios tenus à l'écart)

## A2 — Diagnostic

| cerveau | n | exactitude | affirmé à tort | abstention | rappel preuves | CONFIG_ERROR | hallucinations bloquées | appels d'outils | durée (s) |
|---|---|---|---|---|---|---|---|---|---|
| expert | 35 | 1 | 0 | 0.286 | 1.0 | 1 | 0 | 10.314 | 1.031 |
| expert (procédure v5) | 35 | 1 | 0 | 0.286 | 1.0 | 1 | 0 | 10.314 | 0.33 |
| LLM gpt-4.1-mini | 35 | 0.971 | 0.029 | 0.257 | 0.925 | 1 | 9 | 11.143 | 17.283 |
| mock:mock-hallucinate | 35 | 1 | 0 | 0.286 | 1.0 | 1 | 65 | 11.314 | 0.399 |