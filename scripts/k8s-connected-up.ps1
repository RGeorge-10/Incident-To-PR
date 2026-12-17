param([ValidateRange(1024,65535)][int]$LocalPort = 3000)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'common.ps1')
Add-ProjectToolPaths

$Cluster = 'incident-to-pr'
$Context = "kind-$Cluster"
$Namespace = 'incident-to-pr'
$Manifest = Join-Path $Root 'lab\kubernetes\connected'
$envPath = Join-Path $Root '.env'
$pidDir = Join-Path $Root '.local'
$pidFile = Join-Path $pidDir 'k8s-connected-port-forward.pid'
$BackendImage = 'incident-to-pr/backend:connected'
$WebImage = 'incident-to-pr/web:connected'
$Docker = (Get-Command docker -ErrorAction Stop).Source
$Kind = (Get-Command kind -ErrorAction Stop).Source
$Kubectl = (Get-Command kubectl -ErrorAction Stop).Source

Assert-DockerEngine -DockerPath $Docker
$clusters = & $Kind get clusters
if ($LASTEXITCODE -ne 0 -or $clusters -notcontains $Cluster) {
    throw 'The connected profile requires the real dependency lab. Run .\scripts\lab-up.ps1 first.'
}
& $Kubectl --context $Context create namespace $Namespace --dry-run=client -o yaml | & $Kubectl --context $Context apply -f -
if ($LASTEXITCODE -ne 0) { throw 'Could not create the connected application namespace.' }
foreach ($requiredService in @(
        @{ namespace = 'online-boutique'; name = 'incident-to-pr-prometheus-server' },
        @{ namespace = 'observability'; name = 'incident-to-pr-loki' })) {
    $service = & $Kubectl --context $Context --namespace $requiredService.namespace get service $requiredService.name --ignore-not-found -o name
    if (-not $service) { throw "Required live dependency $($requiredService.name) is missing. Run .\scripts\lab-up.ps1 and inspect its rollout first." }
}
$application = & $Kubectl --context $Context --namespace argocd get application online-boutique --ignore-not-found -o name
if (-not $application) {
    Write-Host 'Argo CD Application is not configured yet. You can connect GitHub and configure repositories in the dashboard; rerun lab-up.ps1 after saving a GitOps repository.'
}

# GitHub App credentials are entered in the dashboard after it starts.
# DASHBOARD_SETUP_TOKEN, LLM_API_KEY and LLM_MODEL are optional defaults: when the environment
# or .env sets them, they are stored as a Kubernetes Secret in this kind cluster (D-126).
$secretNames = @('DASHBOARD_SETUP_TOKEN','LLM_API_KEY','LLM_MODEL')
$secretData = [ordered]@{}
foreach ($name in $secretNames) {
    $value = [Environment]::GetEnvironmentVariable($name)
    if ($value) { $secretData[$name] = $value }
}
if (Test-Path -LiteralPath $envPath) {
    foreach ($line in Get-Content -LiteralPath $envPath) {
        if ($line -match '^\s*([A-Z_]+)\s*=(.*)$' -and $secretNames -contains $matches[1] -and -not $secretData.Contains($matches[1])) {
            $value = $matches[2].Trim().Trim('"').Trim("'")
            if ($value) { $secretData[$matches[1]] = $value }
        }
    }
}
if ($secretData.Count -gt 0) {
    $secret = [ordered]@{ apiVersion = 'v1'; kind = 'Secret'; type = 'Opaque'
        metadata = [ordered]@{ name = 'incident-to-pr-secrets'; namespace = $Namespace }
        stringData = $secretData }
    (ConvertTo-Json -InputObject $secret -Depth 8 -Compress) | & $Kubectl --context $Context apply -f - | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not apply the connected profile secret.' }
    Write-Host "Stored in the cluster secret: $($secretData.Keys -join ', ')"
}

Write-Host 'Building backend and web images…'
& $Docker build --tag $BackendImage --file (Join-Path $Root 'backend\Dockerfile') $Root
if ($LASTEXITCODE -ne 0) { throw 'Backend image build failed.' }
& $Docker build --tag $WebImage --file (Join-Path $Root 'frontend\Dockerfile') $Root
if ($LASTEXITCODE -ne 0) { throw 'Web image build failed.' }
& $Kind load docker-image $BackendImage $WebImage --name $Cluster
if ($LASTEXITCODE -ne 0) { throw 'Could not load the application images into kind.' }
& $Kubectl --context $Context apply -k $Manifest
if ($LASTEXITCODE -ne 0) { throw 'Could not apply the connected Kubernetes resources.' }
foreach ($deployment in @('incident-to-pr-api','incident-to-pr-web')) {
    & $Kubectl --context $Context --namespace $Namespace rollout restart "deployment/$deployment"
    if ($LASTEXITCODE -ne 0) { throw "Could not restart $deployment to use the updated image and configuration." }
}
$nativeCanIPreference = $PSNativeCommandUseErrorActionPreference
$PSNativeCommandUseErrorActionPreference = $false
$podRead = & $Kubectl --context $Context auth can-i list pods --as=system:serviceaccount:incident-to-pr:incident-to-pr-api --namespace online-boutique
$podReadExit = $LASTEXITCODE
$deploymentRead = & $Kubectl --context $Context auth can-i list deployments.apps --as=system:serviceaccount:incident-to-pr:incident-to-pr-api --namespace online-boutique
$deploymentReadExit = $LASTEXITCODE
$secretRead = & $Kubectl --context $Context auth can-i get secrets --as=system:serviceaccount:incident-to-pr:incident-to-pr-api --namespace online-boutique
$secretReadExit = $LASTEXITCODE
$deploymentWrite = & $Kubectl --context $Context auth can-i patch deployments.apps --as=system:serviceaccount:incident-to-pr:incident-to-pr-api --namespace online-boutique
$deploymentWriteExit = $LASTEXITCODE
$argoRead = & $Kubectl --context $Context auth can-i get applications.argoproj.io/online-boutique --as=system:serviceaccount:incident-to-pr:incident-to-pr-api --namespace argocd
$argoReadExit = $LASTEXITCODE
$PSNativeCommandUseErrorActionPreference = $nativeCanIPreference
if ($podReadExit -ne 0 -or $podRead.Trim() -ne 'yes') { throw 'The API observer ServiceAccount lacks the expected pod metadata read permission.' }
if ($deploymentReadExit -ne 0 -or $deploymentRead.Trim() -ne 'yes') { throw 'The API observer ServiceAccount lacks the expected Deployment metadata read permission.' }
if ($secretReadExit -gt 1 -or $secretRead.Trim() -ne 'no') { throw 'The API observer ServiceAccount has unexpected permission to read Kubernetes Secrets.' }
if ($deploymentWriteExit -gt 1 -or $deploymentWrite.Trim() -ne 'no') { throw 'The API observer ServiceAccount has unexpected permission to mutate Deployments.' }
if ($argoReadExit -ne 0 -or $argoRead.Trim() -ne 'yes') { throw 'The API observer ServiceAccount cannot read the Online Boutique Argo CD Application.' }
foreach ($deployment in @('incident-to-pr-api','incident-to-pr-web')) {
    & $Kubectl --context $Context --namespace $Namespace rollout status "deployment/$deployment" --timeout=5m
    if ($LASTEXITCODE -ne 0) { throw "Deployment $deployment did not become ready. Inspect its pods and logs." }
}

if (Test-Path -LiteralPath $pidFile) {
    $oldPid = [int](Get-Content -LiteralPath $pidFile -Raw)
    $oldProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $oldPid" -ErrorAction SilentlyContinue
    if ($oldProcess -and $oldProcess.CommandLine -notmatch 'kubectl.*port-forward.*incident-to-pr-web') {
        throw 'The saved connected port-forward PID now belongs to a different process; it was not stopped.'
    }
    if ($oldProcess) { & taskkill.exe /PID $oldPid /T /F *> $null }
    Remove-Item -LiteralPath $pidFile -Force
}
if (Get-NetTCPConnection -State Listen -LocalPort $LocalPort -ErrorAction SilentlyContinue) {
    throw "Local port $LocalPort is already in use. Rerun with -LocalPort 3001 (or another free port)."
}
New-Item -ItemType Directory -Force $pidDir | Out-Null
$KubectlArgs = @('--context',$Context,'--namespace',$Namespace,'port-forward','service/incident-to-pr-web',"${LocalPort}:3000",'--address','127.0.0.1')
$process = Start-Process -FilePath $Kubectl -ArgumentList $KubectlArgs -WorkingDirectory $Root -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $pidDir 'k8s-connected-port-forward.out.log') `
    -RedirectStandardError (Join-Path $pidDir 'k8s-connected-port-forward.err.log')
Set-Content -LiteralPath $pidFile -Value $process.Id
$url = "http://127.0.0.1:$LocalPort/"
$ready = $false
for ($attempt = 0; $attempt -lt 45; $attempt++) {
    Start-Sleep -Seconds 1
    try {
        $response = Invoke-WebRequest -Uri $url -TimeoutSec 2 -UseBasicParsing
        if ($response.StatusCode -eq 200) { $ready = $true; break }
    } catch { }
}
if (-not $ready) {
    if (Get-Process -Id $process.Id -ErrorAction SilentlyContinue) { & taskkill.exe /PID $process.Id /T /F *> $null }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
    throw "The connected workloads are ready, but the UI did not respond at $url. Inspect the connected port-forward log."
}
Write-Host "Connected dashboard is ready at $url"
Write-Host 'This profile uses the real GitHub App, Online Boutique Kubernetes API, Prometheus, Loki, and Argo CD.'
Write-Host 'Stop only the local UI connection with .\scripts\k8s-connected-stop.ps1.'
