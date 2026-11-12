# Installe la cible Kubernetes reelle de la demo I2 (D-044) sur le cluster Docker Desktop.
#   .\deploy\k8s\installer_demo.ps1        (depuis le dossier de l'agent A5)
# 1. resout les digests de deux versions officielles de nginx (aucun digest invente) ;
#    LIMITE : confiance au premier usage (tag -> digest au moment du pull, sans verification de signature) ;
#    acceptable pour une demo locale, pas pour une production (y figer les digests ou verifier par cosign) ;
# 2. applique namespace + RBAC + ValidatingAdmissionPolicy + Deployment, en version 1 puis 2 (2 revisions) ;
# 3. ecrit dans data\runtime\k8s\ (ignore par git, ACL reservee a l'utilisateur courant) : jeton du
#    ServiceAccount (1 h), CA du cluster, variables d'environnement pour A5, catalogue pour l'orchestrateur.
# Les droits d'administration du cluster ne servent qu'a cette installation ; A5 n'utilise ensuite que le
# jeton du ServiceAccount a5-executor (un seul Deployment, changement d'image epinglee uniquement).
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")
$ctx = "docker-desktop"
$ns = "agentdeploy-demo"
$out = "data\runtime\k8s"

function Invoke-Checked([string]$what, [scriptblock]$cmd) {
    # PowerShell 5.1 ne s'arrete pas sur l'echec d'une commande native : on verifie le code de sortie.
    $result = & $cmd
    if ($LASTEXITCODE -ne 0) { throw "echec : $what (code $LASTEXITCODE)" }
    return $result
}

Invoke-Checked "cluster docker-desktop injoignable (activez Kubernetes dans Docker Desktop)" {
    kubectl --context $ctx get nodes --request-timeout=10s
} | Out-Null

# Dossier des secrets : ACL reservee a l'utilisateur courant AVANT d'y ecrire le jeton.
New-Item -ItemType Directory -Force $out | Out-Null
Invoke-Checked "ACL du dossier $out" { icacls $out /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)F" } | Out-Null

function Resolve-Digest([string]$tag) {
    Invoke-Checked "docker pull $tag" { docker pull -q $tag } | Out-Null
    $ref = Invoke-Checked "docker inspect $tag" { docker inspect --format "{{index .RepoDigests 0}}" $tag }
    if ($ref -notmatch "@sha256:[0-9a-f]{64}$") { throw "digest introuvable pour $tag" }
    return "docker.io/library/" + ($ref -replace "^(docker\.io/)?(library/)?", "")
}

$v1 = Resolve-Digest "nginx:1.27-alpine"
$v2 = Resolve-Digest "nginx:1.28-alpine"
Write-Host "  version 1 : $v1"
Write-Host "  version 2 : $v2"

$manifest = Get-Content "deploy\k8s\demo.yaml" -Raw -Encoding utf8
foreach ($img in @($v1, $v2)) {
    Invoke-Checked "kubectl apply ($img)" { ($manifest -replace "__IMAGE__", $img) | kubectl --context $ctx apply -f - }
    Invoke-Checked "rollout ($img)" { kubectl --context $ctx -n $ns rollout status deployment/prediction-api --timeout=180s }
}

$token = Invoke-Checked "creation du jeton" { kubectl --context $ctx -n $ns create token a5-executor --duration=1h }
Set-Content -Path "$out\token" -Value $token -NoNewline -Encoding ascii
$caData = Invoke-Checked "lecture du CA" {
    kubectl --context $ctx config view --raw --minify -o "jsonpath={.clusters[0].cluster.certificate-authority-data}"
}
$root = (Get-Location).Path
[IO.File]::WriteAllBytes((Join-Path $root "$out\ca.crt"), [Convert]::FromBase64String($caData))
$server = Invoke-Checked "lecture de l'URL de l'API" {
    kubectl --context $ctx config view --minify -o "jsonpath={.clusters[0].cluster.server}"
}

@"
`$env:A5_INFRA = 'kubernetes'
`$env:A5_K8S_API = '$server'
`$env:A5_K8S_TOKEN_FILE = '$root\$out\token'
`$env:A5_K8S_CA_FILE = '$root\$out\ca.crt'
`$env:A5_K8S_ENV = 'staging'
`$env:A5_K8S_NAMESPACES = '$ns'
"@ | Set-Content -Path "$out\a5-k8s.env.ps1" -Encoding utf8
# UTF-8 sans BOM (Set-Content -Encoding utf8 de PowerShell 5.1 en ajoute un, que json.loads refuse)
[IO.File]::WriteAllText((Join-Path $root "$out\catalog.json"),
    '{"prediction-api": {"namespace": "agentdeploy-demo", "deployment": "prediction-api"}}',
    (New-Object Text.UTF8Encoding $false))

Write-Host ""
Write-Host "Cible installee. Revisions :"
kubectl --context $ctx -n $ns get rs -l app=prediction-api -o custom-columns=NOM:.metadata.name,REVISION:.metadata.annotations.deployment\.kubernetes\.io/revision,PRETS:.status.readyReplicas
Write-Host ""
Write-Host "Avant de lancer A5 :            . .\$out\a5-k8s.env.ps1   (jeton valable 1 h : relancer ce script ensuite)"
Write-Host "Avant de lancer l'orchestrateur : `$env:ORCH_CATALOG_FILE = '$root\$out\catalog.json'"
