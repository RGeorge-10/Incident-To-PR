param([ValidateRange(1024,65535)][int]$LocalPort = 3000)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$Root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'common.ps1')
Add-ProjectToolPaths

$Cluster = 'incident-to-pr-sandbox'
$Context = "kind-$Cluster"
$Namespace = 'incident-to-pr-sandbox'
$pidDir = Join-Path $Root '.local'
$pidFile = Join-Path $pidDir 'k8s-sandbox-port-forward.pid'
$BackendImage = 'incident-to-pr/backend:sandbox'
$WebImage = 'incident-to-pr/web:sandbox'
$Manifest = Join-Path $Root 'lab\kubernetes\sandbox'
$Config = Join-Path $Root 'lab\kind-sandbox.yaml'
$Docker = (Get-Command docker -ErrorAction Stop).Source
$Kind = (Get-Command kind -ErrorAction Stop).Source
$Kubectl = (Get-Command kubectl -ErrorAction Stop).Source

Assert-DockerEngine -DockerPath $Docker

$clusters = & $Kind get clusters
if ($LASTEXITCODE -ne 0) { throw 'Could not list kind clusters. Check the Docker Engine connection.' }
if ($clusters -notcontains $Cluster) {
    & $Kind create cluster --config $Config --wait 5m
    if ($LASTEXITCODE -ne 0) { throw "Could not create kind cluster $Cluster." }
}

Write-Host 'Building the API and simulator image…'
& $Docker build --tag $BackendImage --file (Join-Path $Root 'backend\Dockerfile') $Root
if ($LASTEXITCODE -ne 0) { throw 'Backend image build failed.' }

Write-Host 'Building the web image…'
& $Docker build --tag $WebImage --file (Join-Path $Root 'frontend\Dockerfile') $Root
if ($LASTEXITCODE -ne 0) { throw 'Web image build failed.' }

Write-Host 'Loading images into the isolated kind cluster…'
& $Kind load docker-image $BackendImage $WebImage --name $Cluster
if ($LASTEXITCODE -ne 0) { throw 'Could not load the application images into kind.' }

& $Kubectl --context $Context apply -k $Manifest
if ($LASTEXITCODE -ne 0) { throw 'Could not apply the sandbox Kubernetes resources.' }

foreach ($deployment in @('incident-to-pr-simulator','incident-to-pr-api','incident-to-pr-web')) {
    & $Kubectl --context $Context --namespace $Namespace rollout status "deployment/$deployment" --timeout=5m
    if ($LASTEXITCODE -ne 0) { throw "Deployment $deployment did not become ready. Inspect it with kubectl --context $Context -n $Namespace get pods." }
}

$existingForward = $null
if (Test-Path $pidFile) {
    $oldPid = [int](Get-Content $pidFile -Raw)
    $existingForward = Get-CimInstance Win32_Process -Filter "ProcessId = $oldPid" -ErrorAction SilentlyContinue
    if ($existingForward -and $existingForward.CommandLine -notmatch 'kubectl.*port-forward.*incident-to-pr-web') {
        throw 'The saved port-forward PID now belongs to a different process. Inspect .local/k8s-sandbox-port-forward.pid before continuing.'
    }
    if ($existingForward) { & taskkill.exe /PID $oldPid /T /F *> $null }
    Remove-Item -LiteralPath $pidFile -Force
}

$listener = Get-NetTCPConnection -State Listen -LocalPort $LocalPort -ErrorAction SilentlyContinue | Select-Object -First 1
if ($listener) {
    throw "Local port $LocalPort is already in use. Stop its process or rerun with -LocalPort 3001 (or another free port). The cluster workloads are ready."
}

New-Item -ItemType Directory -Force $pidDir | Out-Null
$arguments = @('--context',$Context,'--namespace',$Namespace,'port-forward','service/incident-to-pr-web',"${LocalPort}:3000",'--address','127.0.0.1')
$process = Start-Process -FilePath $Kubectl -ArgumentList $arguments -WorkingDirectory $Root -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $pidDir 'k8s-sandbox-port-forward.out.log') `
    -RedirectStandardError (Join-Path $pidDir 'k8s-sandbox-port-forward.err.log')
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
    throw "The sandbox pods are ready, but the UI did not respond at $url. Inspect .local/k8s-sandbox-port-forward.err.log."
}

Write-Host "Kubernetes sandbox is ready at $url"
Write-Host "Cluster: $Cluster  Namespace: $Namespace"
Write-Host 'The simulation data is stored in a PVC and remains in this cluster until the cluster is deleted.'
