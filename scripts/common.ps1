function Add-ProjectToolPaths {
    $candidates = @()
    if ($env:USERPROFILE) { $candidates += Join-Path $env:USERPROFILE 'bin' }
    if ($env:LOCALAPPDATA) { $candidates += Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\resources\bin' }
    if ($env:ProgramFiles) { $candidates += Join-Path $env:ProgramFiles 'Docker\Docker\resources\bin' }
    $available = @($candidates | Where-Object { Test-Path $_ })
    if ($available.Count -gt 0) { $env:Path += ';' + ($available -join ';') }
}

function Assert-DockerEngine {
    param([Parameter(Mandatory)][string]$DockerPath, [string]$Context)
    $dockerArgs = @()
    if ($Context) { $dockerArgs += @('--context', $Context) }
    $dockerArgs += @('info', '--format', '{{.ServerVersion}}')

    # Capture the engine's actual connection error rather than letting PowerShell's native
    # command preference replace it with an opaque non-zero-exit exception.
    $PSNativeCommandUseErrorActionPreference = $false
    $output = & $DockerPath @dockerArgs 2>&1
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        $detail = ($output | Select-Object -Last 1 | Out-String).Trim()
        if ($detail) { $detail = " Details: $detail" }
        throw "Docker Engine is unavailable. Start or repair Docker Desktop and confirm the selected Docker context.$detail"
    }
}
