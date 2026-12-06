# Stop the whole local stack: Pipopiler service first (so it doesn't restart anything),
# then the model router + embeddings servers, then the OpenClaw gateway. Hermes's gateway and
# any learning run in progress stop first, so nothing is mid-request when the router goes.
# Usage: pwsh -File D:\PipoAI\scripts\stop-all.ps1
$root = Split-Path $PSScriptRoot
& pwsh -NoProfile -File (Join-Path $root 'apps\brain\agent\pipo-probe.ps1') -Stop   # Brain probe
$hermesHome = if ($env:HERMES_HOME) { $env:HERMES_HOME } else { [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User') }
if ($hermesHome -and (Test-Path (Join-Path $hermesHome 'bin\hermes.exe'))) {
    $env:HERMES_HOME = $hermesHome
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'learn-nightly\.ps1|hermes.*--query-file' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "Hermes learning run: stopped ($($_.ProcessId))" }
    Remove-Item (Join-Path $hermesHome 'pipoai\learn.lock') -EA 0
    & (Join-Path $hermesHome 'bin\hermes.exe') gateway stop 2>&1 | Select-Object -Last 1 | ForEach-Object { Write-Host "Hermes gateway: $_" }
}
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'pipopiler-service' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "Pipopiler service: stopped ($($_.ProcessId))" }
& pwsh -NoProfile -File (Join-Path $root 'Pipopiler\scripts\stop.ps1')
openclaw gateway stop --force   # plain "stop" refuses while the gateway is a login item
