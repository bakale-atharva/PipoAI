# Pipopiler background service (started at login by install-autostart.ps1).
#  1. Starts LM Studio's headless server + embedding model (OpenClaw memory search).
#  2. Starts llama-server and restores the saved prompt cache.
#  3. Every few minutes: restarts the server if it died, and re-saves the prompt
#     cache when it has changed and the slot is idle (at most once per SaveEveryMin,
#     each save writes ~400 MB, so the cap limits SSD wear).
param([int]$CheckEverySec = 300, [int]$SaveEveryMin = 60)
$ErrorActionPreference = 'Continue'
. "$PSScriptRoot\config.ps1"

$mutex = [Threading.Mutex]::new($false, 'Global\PipopilerService')
if (-not $mutex.WaitOne(0)) { exit 0 }   # already running

New-Item -ItemType Directory -Force $Pipo.LogsDir | Out-Null
$logFile = Join-Path $Pipo.LogsDir 'service.log'
function Write-Log($m) { "{0:yyyy-MM-dd HH:mm:ss}  {1}" -f (Get-Date), $m | Add-Content $logFile }
$base = "http://$($Pipo.Host):$($Pipo.Port)"
function Test-Server { try { (Invoke-RestMethod "$base/health" -TimeoutSec 5).status -eq 'ok' } catch { $false } }
function Get-Slot { try { (Invoke-RestMethod "$base/slots" -TimeoutSec 10)[0] } catch { $null } }

function Start-Embeddings {
    $lms = Join-Path $env:USERPROFILE '.lmstudio\bin\lms.exe'
    if (-not (Test-Path $lms)) { Write-Log 'lms not found; skipping embeddings'; return }
    # Detached: lms spawns a daemon that would otherwise hold our handles.
    Start-Process $lms -ArgumentList 'server', 'start' -WindowStyle Hidden -Wait:$false
    Start-Sleep 15
    Start-Process $lms -ArgumentList 'load', $Pipo.EmbeddingModel, '-y' -WindowStyle Hidden -Wait:$false
    Write-Log "LM Studio server + $($Pipo.EmbeddingModel) requested"
}

function Start-Model {
    & pwsh -NoProfile -File (Join-Path $PSScriptRoot 'start.ps1') *>> $logFile
    if (Test-Server) {
        & pwsh -NoProfile -File (Join-Path $PSScriptRoot 'warm-cache.ps1') -Restore *>> $logFile
        Write-Log 'llama-server up, cache restore attempted'
    } else { Write-Log 'llama-server failed to start' }
}

Write-Log '--- service start'
Start-Embeddings
if (-not (Test-Server)) { Start-Model } else { Write-Log 'llama-server already running' }

$lastSavedTask = (Get-Slot).id_task
$lastSave = Get-Date
while ($true) {
    Start-Sleep $CheckEverySec
    if (-not (Test-Server)) { Write-Log 'llama-server down; restarting'; Start-Model; continue }
    $s = Get-Slot
    if (-not $s -or $s.is_processing) { continue }
    $changed = $s.id_task -ne $lastSavedTask -and $s.n_prompt_tokens_cache -gt 0
    if ($changed -and ((Get-Date) - $lastSave).TotalMinutes -ge $SaveEveryMin) {
        & pwsh -NoProfile -File (Join-Path $PSScriptRoot 'warm-cache.ps1') -Save *>> $logFile
        $lastSavedTask = $s.id_task; $lastSave = Get-Date
    }
}
