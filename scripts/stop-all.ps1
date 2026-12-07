# Stop the whole local stack: Pipopiler service first (so it doesn't restart anything),
# then the model router + embeddings servers, then the OpenClaw gateway. Hermes's gateway and
# any learning run in progress stop first, so nothing is mid-request when the router goes.
# Usage: pwsh -File D:\PipoAI\scripts\stop-all.ps1
#        -KeepProbe leaves the Brain probe running (the Settings page's Stop all uses it: the probe
#        is what runs the page's buttons, so stopping it would leave nothing to start things again)
param([switch]$KeepProbe)
$root = Split-Path $PSScriptRoot
if (-not $KeepProbe) { & pwsh -NoProfile -File (Join-Path $root 'apps\brain\agent\pipo-probe.ps1') -Stop }   # Brain probe
$hermesHome = if ($env:HERMES_HOME) { $env:HERMES_HOME } else { [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User') }
if ($hermesHome -and (Test-Path (Join-Path $hermesHome 'bin\hermes.exe'))) {
    $env:HERMES_HOME = $hermesHome
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'learn-nightly\.ps1|hermes.*--query-file' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "Hermes learning run: stopped ($($_.ProcessId))" }
    Remove-Item (Join-Path $hermesHome 'pipoai\learn.lock') -EA 0
    & (Join-Path $hermesHome 'bin\hermes.exe') gateway stop 2>&1 | Select-Object -Last 1 | ForEach-Object { Write-Host "Hermes gateway: $_" }
}
& (Join-Path $PSScriptRoot 'stop-pipopiler.ps1')
& pwsh -NoProfile -File (Join-Path $root 'gateway\gateway.ps1') -Stop
openclaw gateway stop --force   # plain "stop" refuses while the gateway is a login item
