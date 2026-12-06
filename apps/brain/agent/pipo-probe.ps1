# Start (or stop) pipo-probe, the live model map's laptop agent, as a hidden background process.
# It needs PUSHER_APP_ID, PUSHER_KEY, PUSHER_SECRET and PUSHER_CLUSTER in D:\PipoAI\.env.local; without
# them it does nothing (the probe only publishes to Pusher). Keys are read with Read-PipoEnv and
# handed to the probe through its environment; they are never printed.
# Usage: pwsh -File pipo-probe.ps1          start (start-all.ps1 calls this)
#        pwsh -File pipo-probe.ps1 -Stop    stop  (stop-all.ps1 calls this)
param([switch]$Stop)
$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..\..\..')
$probe = Join-Path $PSScriptRoot 'pipo_probe.py'
$running = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -EA 0 |
    Where-Object { $_.CommandLine -match 'pipo_probe\.py' -and $_.CommandLine -notmatch '--print|--json' })

if ($Stop) {
    # uv's python.exe is a launcher whose child is the real interpreter: both match, and
    # stopping the launcher may already have ended the child
    $running | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }
    if ($running) { Write-Host "Brain probe: stopped ($(($running.ProcessId) -join ', '))" }
    return
}
if ($running) { Write-Host "Brain probe: already running (pid $($running[0].ProcessId))"; return }

. (Join-Path $root 'scripts\env.ps1')
$vars = Read-PipoEnv
$keys = 'PUSHER_APP_ID', 'PUSHER_KEY', 'PUSHER_SECRET', 'PUSHER_CLUSTER'
$missing = $keys | Where-Object { -not $vars[$_] }
if ($missing) { Write-Host "Brain probe: skipped (not set in .env.local: $($missing -join ', '))"; return }
foreach ($k in $keys) { Set-Item "env:$k" $vars[$k] }
# optional: with both, the Settings page's buttons work; without, it shows status only
foreach ($k in 'BRAIN_URL', 'BRAIN_INGEST_SECRET') { if ($vars[$k]) { Set-Item "env:$k" $vars[$k] } }

# model id -> tier, from Pipopiler's config, so the page can say fast / code / hard
. (Join-Path $root 'Pipopiler\scripts\config.ps1')
$tiers = [ordered]@{}; foreach ($id in $Pipo.Models.Keys) { $tiers[$id] = $Pipo.Models[$id].Tier }
$env:PIPO_TIERS = $tiers | ConvertTo-Json -Compress

# stdlib only; the Graphify venv's Python is the one the brain's other tools already use
$py = Join-Path $env:APPDATA 'uv\tools\graphifyy\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = (Get-Command python -EA 0).Source }
if (-not $py) { Write-Host 'Brain probe: skipped (no Python found)'; return }
$p = Start-Process $py -ArgumentList "`"$probe`"" -WindowStyle Hidden -PassThru
Write-Host "Brain probe: started (pid $($p.Id)); it publishes only while the Brain page is open"
