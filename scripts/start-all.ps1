# Start the whole local stack: Pipopiler service (it starts the embeddings server and the
# model router, then restores the prompt cache) and the OpenClaw gateway.
# Usage: pwsh -File D:\PipoAI\scripts\start-all.ps1
$root = Split-Path $PSScriptRoot
& (Join-Path $PSScriptRoot 'start-pipopiler.ps1')
& pwsh -NoProfile -File (Join-Path $root 'gateway\gateway.ps1')
openclaw gateway start

# Hermes (learning engine): its gateway serves the Discord bot and Hermes's cron. It uses the fast
# model's slot 1, so it never disturbs max's cache. The nightly learning run is a separate
# Scheduled Task (agents\hermes\scripts\install-learn-task.ps1).
$hermesHome = if ($env:HERMES_HOME) { $env:HERMES_HOME } else { [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User') }
$hermes = if ($hermesHome) { Join-Path $hermesHome 'bin\hermes.exe' }
if ($hermes -and (Test-Path $hermes)) {
    $env:HERMES_HOME = $hermesHome
    & $hermes gateway start 2>&1 | Select-Object -Last 1 | ForEach-Object { Write-Host "Hermes gateway: $_" }
} else { Write-Host 'Hermes: not installed (HERMES_HOME unset); skipped' }

# Brain probe (live model map for the Brain app): hidden, sends frames only while the page is open.
# Skipped until the PUSHER_* keys are in .env.local.
& pwsh -NoProfile -File (Join-Path $root 'apps\brain\agent\pipo-probe.ps1')
