# Save or restore llama-server's prompt cache (slot 0) to/from the SSD.
# Usage: pwsh -File warm-cache.ps1 -Save      # after a turn has filled the cache
#        pwsh -File warm-cache.ps1 -Restore   # right after start.ps1
#        pwsh -File warm-cache.ps1 -Info
param([switch]$Save, [switch]$Restore, [switch]$Info, [string]$File = '')
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"
$name = if ($File) { $File } else { $Pipo.SlotFile }
$base = "http://$($Pipo.Host):$($Pipo.Port)"
$path = Join-Path $Pipo.KvCacheDir $name

function Get-Slot { (Invoke-RestMethod "$base/slots" -TimeoutSec 10)[0] }

if ($Info -or (-not $Save -and -not $Restore)) {
    $s = Get-Slot
    "slot 0: processing=$($s.is_processing) cached_tokens=$($s.n_prompt_tokens_cache) prompt_tokens=$($s.n_prompt_tokens)"
    if (Test-Path $path) { "file: $path  {0:N0} MB  saved {1}" -f ((Get-Item $path).Length/1MB), (Get-Item $path).LastWriteTime }
    else { "file: none" }
    exit 0
}

if ((Get-Slot).is_processing) { throw 'slot 0 is busy; try again when the current turn ends' }
$action = if ($Save) { 'save' } else { 'restore' }
if ($Restore -and -not (Test-Path $path)) { Write-Host "no saved cache at $path; nothing to restore"; exit 0 }

$sw = [Diagnostics.Stopwatch]::StartNew()
$r = Invoke-RestMethod "$base/slots/0?action=$action" -Method Post -ContentType 'application/json' `
        -Body (@{ filename = $name } | ConvertTo-Json -Compress) -TimeoutSec 600
$n = if ($Save) { $r.n_saved } else { $r.n_restored }
"{0}d {1} tokens in {2:N1}s  ({3:N0} MB)" -f $action, $n, $sw.Elapsed.TotalSeconds, ((Get-Item $path).Length/1MB)
