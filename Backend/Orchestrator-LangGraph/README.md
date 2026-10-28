# Orchestrateur LangGraph — boucle A2 → A4 → Policy/HITL → A5

Graphe LangGraph qui relie le vrai **A2** (diagnostic) au vrai **A5** (exécution), avec un arrêt obligatoire sur
décision humaine. Décision de conception : `Backend/Agents/Agent-A5-Execution-Recovery/notes/decisions.md` (D-043).

```
diagnose (A2) ─► read_target (A5) ─► plan (A4 provisoire) ─► hitl ⏸ ─┬─► authorize (Policy) ─► execute (A5)
                                                                     └─► reject
```

| Composant | Port | Rôle |
|---|---|---|
| A2 Diagnosis & RCA | 8601 | `DiagnosisReport` (intents `incident`, `diagnosis`) |
| A5 Execution & Recovery | 8604 | `target_state` (lecture), `execute` (ApprovedAction) |
| Orchestrateur + Policy/HITL | 8605 | flux, décision humaine, autorisations signées |

## Ce qui est réel, ce qui ne l'est pas (phase I1)

- **Réel :** appels HTTP entre les services ; arrêt `interrupt` jusqu'au clic humain (persisté en SQLite) ;
  autorisation émise par Policy et liée à l'empreinte exacte de l'action ; réponses Policy signées (HMAC).
- **Provisoire :** le nœud `plan` remplace A4 (absent du dépôt) : table déterministe, **aucun calcul de risque**.
  Seuls `CODE_REGRESSION` et `DEPENDENCY_CONFLICT` (soutien ≥ 0,5) donnent un rollback ; sinon escalade humaine.
- **Simulé :** l'infrastructure de A5 (`infra_mode: SIMULATED`) ; sans télémétrie réelle, A5 répond
  `HUMAN_REVIEW / INCONCLUSIVE`, jamais `RECOVERED`. Kubernetes réel : phase I2.

## Lancement (PowerShell, depuis la racine du dépôt)

Prérequis : Python 3.11 pour A5 et l'orchestrateur ; **Python ≥ 3.12 pour A2** (sa syntaxe l'exige).

```powershell
# 1. Secrets de session (jamais commités) : les mêmes valeurs dans chaque terminal
$env:AGENTDEPLOY_POLICY_SECRET = py -c "import secrets;print(secrets.token_urlsafe(32))"
$env:ORCH_OPERATOR_TOKEN       = py -c "import secrets;print(secrets.token_urlsafe(32))"

# 2. Trois terminaux
cd "Backend\Agents\Agent-A2-Diagnosis-RCA"; .\lancer_a2.ps1 --host 127.0.0.1
cd "Backend\Agents\Agent-A5-Execution-Recovery"; .\lancer_a5.ps1
cd "Backend\Orchestrator-LangGraph"; .\lancer_orchestrateur.ps1
```

## Utilisation (API, ou Swagger sur http://127.0.0.1:8605/docs)

```powershell
$H = @{ 'X-AgentDeploy-Token' = $env:ORCH_OPERATOR_TOKEN }
$f = Invoke-RestMethod -Method Post http://127.0.0.1:8605/api/a5flow/start -Headers $H `
       -ContentType application/json -Body '{"incident_id":"INC-042"}'      # → AWAITING_HUMAN
Invoke-RestMethod -Method Post "http://127.0.0.1:8605/api/a5flow/$($f.thread_id)/decision" -Headers $H `
  -ContentType application/json -Body '{"approve":true,"reviewer":"sre-alice"}'   # → DONE (résultat A5)
```

Autres routes : `GET /api/a5flow`, `GET /api/a5flow/{id}`, `POST /api/a5flow/{id}/retry` (après un résultat A5
incertain : relance **la même** action), `GET /api/policy/decisions`.

### Entrée du workflow : dépôt Git ou zip (D-045)

```powershell
$s = Invoke-RestMethod -Method Post http://127.0.0.1:8605/api/sources/git -Headers $H `
       -ContentType application/json -Body '{"url":"https://github.com/techiescamp/mlops-for-devops"}'
# ou une archive : corps brut, nom dans X-Filename
$s = Invoke-RestMethod -Method Post http://127.0.0.1:8605/api/sources/zip -Headers ($H + @{ 'X-Filename' = 'projet.zip' }) `
       -ContentType application/zip -InFile .\projet.zip
Invoke-RestMethod -Method Post http://127.0.0.1:8605/api/a5flow/start -Headers $H -ContentType application/json `
  -Body (@{ incident_id = 'INC-042'; source_id = $s.source_id } | ConvertTo-Json)   # → source_check MATCH/MISMATCH…
```

La source est clonée/extraite dans un dossier isolé et **résumée** (rien n'est exécuté) ; elle est comparée à la
cible du catalogue et ce contrôle est montré à l'humain. Elle ne choisit **jamais** la cible. Même parcours dans la
console web : page « Remédiation orchestrée » (`#/a5/remediation`), jeton opérateur saisi dans la page.

## Sécurité

- Les deux services n'écoutent que sur la boucle locale et refusent de démarrer sans secret/jeton.
- Jeton opérateur exigé sur toutes les routes de flux ; en-tête `Host` limité à la boucle locale.
- A5 n'exécute rien si Policy est injoignable, ne signe pas avec le secret partagé, ou si l'action a changé
  depuis l'approbation.
- Limite connue : relancé sur un incident déjà traité, le nœud A4 provisoire peut proposer un nouveau rollback ;
  seul le contrôle humain l'arrête (à corriger en I2).

## Tests

```powershell
..\Agents\Agent-A5-Execution-Recovery\.venv\Scripts\python -m pytest -q
```
Dernière exécution (2026-10-28) : `144 passed`, couverture 98,32 %.
