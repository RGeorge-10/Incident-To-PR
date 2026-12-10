$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$Root = Split-Path -Parent $PSScriptRoot
$pidFile = Join-Path $Root '.local\k8s-sandbox-port-forward.pid'
if (-not (Test-Path $pidFile)) {
    Write-Host 'No tracked Kubernetes sandbox port-forward is running.'
    exit 0
}

$processId = [int](Get-Content $pidFile -Raw)
$candidate = Get-CimInstance Win32_Process -Filter "ProcessId = $processId" -ErrorAction SilentlyContinue
if ($candidate) {
    if ($candidate.CommandLine -notmatch 'kubectl.*port-forward.*incident-to-pr-web') {
        throw 'The saved port-forward PID now belongs to a different process. It was not stopped.'
    }
    & taskkill.exe /PID $processId /T /F *> $null
}
Remove-Item -LiteralPath $pidFile -Force
Write-Host 'Stopped the sandbox UI port-forward. The kind cluster and its data are still running.'
