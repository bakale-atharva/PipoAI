# Turn Tailscale Funnel remote access on/off, check status, or manage per-device keys (CORE-139).
# Usage: pwsh -File gateway\remote.ps1 [-On] [-Off] [-Status] [-Add NAME] [-Revoke NAME] [-List]
param(
    [switch]$On,
    [switch]$Off,
    [switch]$Status,
    [string]$Add = '',
    [string]$Revoke = '',
    [switch]$List
)
$ErrorActionPreference = 'Stop'

$gwDir  = $PSScriptRoot
$venvPy = Join-Path $gwDir '.venv\Scripts\python.exe'
$doorPy = Join-Path $gwDir 'remote_door.py'

function Get-TailscaleExe {
    $cmd = Get-Command tailscale -EA 0
    if ($cmd) { return $cmd.Source }
    $fallback = 'C:\Program Files\Tailscale\tailscale.exe'
    if (Test-Path $fallback) { return $fallback }
    throw "tailscale CLI not found (expected on PATH or at $fallback)"
}

function Get-Funnel8443Lines {
    param([string[]]$Lines)
    $out = @()
    $in8443 = $false
    foreach ($line in $Lines) {
        if ($line -match '^\S.*:8443\b') {
            $in8443 = $true
            $out += $line
            continue
        }
        if ($in8443) {
            if ($line -match '^https?://' -or [string]::IsNullOrWhiteSpace($line)) {
                $in8443 = $false
            } else {
                $out += $line
            }
        }
    }
    return $out
}

if ($Add) {
    if (-not (Test-Path $venvPy)) { throw "gateway venv missing: $venvPy" }
    & $venvPy $doorPy add $Add
    exit $LASTEXITCODE
}

if ($Revoke) {
    if (-not (Test-Path $venvPy)) { throw "gateway venv missing: $venvPy" }
    & $venvPy $doorPy revoke $Revoke
    exit $LASTEXITCODE
}

if ($List) {
    if (-not (Test-Path $venvPy)) { throw "gateway venv missing: $venvPy" }
    & $venvPy $doorPy list
    exit $LASTEXITCODE
}

if ($On) {
    $ts = Get-TailscaleExe
    $tsOut = (& $ts status 2>&1 | Out-String)
    $tsCode = $LASTEXITCODE
    if ($tsCode -ne 0 -or $tsOut -match 'Tailscale is stopped|Logged out|NeedsLogin') {
        throw "Start Tailscale first (tray icon > Connect, or 'tailscale up')"
    }

    $funnelLines = @(& $ts funnel status 2>&1)
    $section8443 = Get-Funnel8443Lines -Lines $funnelLines
    if ($section8443.Count -gt 0) {
        $joined = $section8443 -join "`n"
        if ($joined -notmatch '127\.0\.0\.1:4100|localhost:4100') {
            throw "Port :8443 is already used in Tailscale Funnel by something else; refusing to overwrite:`n$joined"
        }
    }

    & $ts funnel --bg --https=8443 http://127.0.0.1:4100 | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "tailscale funnel --https=8443 failed ($LASTEXITCODE)" }

    $st = (& $ts status --json | Out-String) | ConvertFrom-Json
    $dns = ([string]$st.Self.DNSName).TrimEnd('.')
    if (-not $dns) { throw 'Could not determine Tailscale Self.DNSName' }
    Write-Host "Remote access ON: https://${dns}:8443/v1"
    exit 0
}

if ($Off) {
    $ts = Get-TailscaleExe
    & $ts funnel --https=8443 off | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "tailscale funnel --https=8443 off failed ($LASTEXITCODE)" }
    Write-Host 'Remote access OFF'
    exit 0
}

if ($Status) {
    $ts = Get-TailscaleExe
    $funnelLines = @(& $ts funnel status 2>&1)
    $section8443 = Get-Funnel8443Lines -Lines $funnelLines
    if ($section8443.Count -gt 0) {
        Write-Host 'funnel :8443:'
        $section8443 | ForEach-Object { Write-Host "  $_" }
    } else {
        Write-Host 'funnel :8443: off'
    }

    $doorUp = [bool](Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 4100 -State Listen -EA 0)
    $gwUp   = [bool](Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 4000 -State Listen -EA 0)
    Write-Host ("remote door (127.0.0.1:4100): {0}" -f $(if ($doorUp) { 'up' } else { 'down' }))
    Write-Host ("gateway     (127.0.0.1:4000): {0}" -f $(if ($gwUp) { 'up' } else { 'down' }))
    exit 0
}

Write-Host 'Usage: pwsh -File gateway\remote.ps1 [-On] [-Off] [-Status] [-Add NAME] [-Revoke NAME] [-List]'
exit 1
