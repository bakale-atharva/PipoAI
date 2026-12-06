# Make the default model ready before OpenClaw's first message: load it in the router if another
# model (or none) is loaded, then restore its saved prompt cache. Safe to run any time: it does
# nothing when the default model is already loaded, and it
# waits (up to -WaitBusySec) instead of interrupting a model that is mid-reply.
# Called by pipopiler-service.ps1 (at service start and whenever the OpenClaw gateway starts)
# and by scripts\start-all.ps1.
# Usage: pwsh -File preload.ps1 [-Model fast] [-TimeoutSec 600] [-WaitBusySec 600]
param([string]$Model = '', [int]$TimeoutSec = 600, [int]$WaitBusySec = 600)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"
$id = Get-PipoModel $Model
$base = "http://$($Pipo.Host):$($Pipo.Port)"

function Get-Models { (Invoke-RestMethod "$base/models" -TimeoutSec 10).data }
function Get-Slot($m) { try { (Invoke-RestMethod "$base/slots?model=$([uri]::EscapeDataString($m))" -TimeoutSec 10)[0] } catch { $null } }

try { $models = Get-Models } catch { Write-Host 'router not running; start it with start.ps1 first'; exit 1 }
$loaded = ($models | ? { $_.status.value -eq 'loaded' } | Select -First 1).id

if ($loaded -eq $id) {
    # Already loaded: its slot was warmed when it loaded and may hold a newer conversation since.
    # (This llama-server build's /slots doesn't report cache size, so we can't check; don't overwrite.)
    Write-Host "$id already loaded; nothing to do"; exit 0
}
if ($loaded -ne $id) {
    # don't cut off a reply in progress on the other model
    if ($loaded) {
        $sw = [Diagnostics.Stopwatch]::StartNew()
        while (Test-PipoBusy $loaded) {   # any slot (max's or Hermes's) mid-reply
            if ($sw.Elapsed.TotalSeconds -gt $WaitBusySec) { Write-Host "$loaded still busy after $WaitBusySec s; not switching"; exit 2 }
            Start-Sleep 5
        }
    }
    Write-Host "loading $id (currently loaded: $(if ($loaded) { $loaded } else { 'none' }))"
    $sw = [Diagnostics.Stopwatch]::StartNew()
    Invoke-RestMethod "$base/models/load" -Method Post -ContentType 'application/json' -Body (@{ model = $id } | ConvertTo-Json -Compress) -TimeoutSec 30 | Out-Null
    while ((($m = Get-Models | ? id -eq $id).status.value) -ne 'loaded') {
        if ($sw.Elapsed.TotalSeconds -gt $TimeoutSec) { Write-Host "$id not loaded after $TimeoutSec s"; exit 3 }
        Start-Sleep 2
    }
    Write-Host ("{0} loaded in {1:N0}s" -f $id, $sw.Elapsed.TotalSeconds)
}

# just loaded, so the slot is empty: warm it from the saved file
& pwsh -NoProfile -File (Join-Path $PSScriptRoot 'warm-cache.ps1') -Restore -Model $id
Write-Host "$id ready"
