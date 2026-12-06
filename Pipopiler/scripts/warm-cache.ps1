# Save or restore a model's prompt cache (slot 0) to/from the SSD, through the router.
# Slot 0 is max's: OpenClaw pins its requests there (id_slot 0); Hermes uses slot 1 on the fast model.
# Usage: pwsh -File warm-cache.ps1 -Save    [-Model phi-4-mini|fast|hard|code]
#        pwsh -File warm-cache.ps1 -Restore [-Model ...]
#        pwsh -File warm-cache.ps1 -Info    [-Model ...]
# -Model defaults to $Pipo.DefaultModel. Works only on a model that is already loaded
# (asking the router about an unloaded model would load it).
param([switch]$Save, [switch]$Restore, [switch]$Info, [string]$Model = '', [string]$File = '')
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"
$id   = Get-PipoModel $Model
$name = if ($File) { $File } else { Get-PipoSlotFile $id }
$base = "http://$($Pipo.Host):$($Pipo.Port)"
$path = Join-Path $Pipo.KvCacheDir $name

$st = ((Invoke-RestMethod "$base/models" -TimeoutSec 10).data | ? id -eq $id).status.value
if ($st -ne 'loaded') { Write-Host "$id is $st; nothing to do"; exit 0 }
function Get-Slot { (Invoke-RestMethod "$base/slots?model=$([uri]::EscapeDataString($id))" -TimeoutSec 10)[0] }

if ($Info -or (-not $Save -and -not $Restore)) {
    $s = Get-Slot
    "${id} slot 0: processing=$($s.is_processing) cached_tokens=$($s.n_prompt_tokens_cache) prompt_tokens=$($s.n_prompt_tokens)"
    if (Test-Path $path) { "file: $path  {0:N0} MB  saved {1}" -f ((Get-Item $path).Length/1MB), (Get-Item $path).LastWriteTime }
    else { "file: none" }
    exit 0
}

if ((Get-Slot).is_processing) { throw "$id slot 0 is busy; try again when the current turn ends" }
$action = if ($Save) { 'save' } else { 'restore' }
if ($Restore -and -not (Test-Path $path)) { Write-Host "no saved cache at $path; nothing to restore"; exit 0 }

$sw = [Diagnostics.Stopwatch]::StartNew()
# Save goes to a temp file first: an empty slot 0 (e.g. after a reload whose restore was skipped)
# must never overwrite a good saved cache. /slots doesn't report an idle slot's size, so check after.
$target = if ($Save) { "$name.new" } else { $name }
# The router picks the model from the JSON body ("model"); the query string is not enough.
$r = Invoke-RestMethod "$base/slots/0?action=$action" -Method Post -ContentType 'application/json' `
        -Body (@{ filename = $target; model = $id } | ConvertTo-Json -Compress) -TimeoutSec 600
$n = if ($Save) { $r.n_saved } else { $r.n_restored }
if ($Save) {
    $tmp = Join-Path $Pipo.KvCacheDir $target
    if ($n -gt 0 -or -not (Test-Path $path)) { Move-Item $tmp $path -Force }
    else { Remove-Item $tmp -EA 0; Write-Host "$id slot 0 is empty; kept the previous saved cache"; exit 0 }
}
"{0} {1}d {2} tokens in {3:N1}s  ({4:N0} MB)" -f $id, $action, $n, $sw.Elapsed.TotalSeconds, ((Get-Item $path).Length/1MB)
