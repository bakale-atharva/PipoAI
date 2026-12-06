# Start the whole local stack: Pipopiler service (it starts the embeddings server and the
# model router, then restores the prompt cache) and the OpenClaw gateway.
# Usage: pwsh -File D:\PipoAI\scripts\start-all.ps1
$root = Split-Path $PSScriptRoot
$svc = Join-Path $root 'Pipopiler\scripts\pipopiler-service.ps1'

if (Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'pipopiler-service' }) {
    Write-Host 'Pipopiler service: already running'
    # make sure the default model is loaded with a warm prompt cache before the gateway's first message
    & pwsh -NoProfile -File (Join-Path $root 'Pipopiler\scripts\preload.ps1')
} else {
    $pwsh = (Get-Command pwsh).Source
    $cmd = "`"$pwsh`" -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$svc`""
    $r = Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd }   # detached
    Write-Host "Pipopiler service: started (pid $($r.ProcessId)); the fast model takes ~1 min to load"
}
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
