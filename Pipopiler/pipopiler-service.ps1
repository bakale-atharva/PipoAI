# Pipopiler background service (started at login by install-autostart.ps1).
#  1. Starts LM Studio's headless server + embedding model (OpenClaw memory search).
#  2. Starts the llama-server router (default model loads at startup) and restores
#     the default model's saved prompt cache.
#  3. Every few minutes: restarts the router if it died, and re-saves the prompt cache
#     of whichever model is loaded when it has changed and the slot is idle (at most
#     once per SaveEveryMin per model, to limit SSD wear).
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
# Router mode: at most one model is loaded; return its id (or $null).
function Get-LoadedModel {
    try { ((Invoke-RestMethod "$base/models" -TimeoutSec 10).data | ? { $_.status.value -eq 'loaded' } | Select -First 1).id } catch { $null }
}
function Get-Slot($id) {
    if (-not $id) { return $null }
    try { (Invoke-RestMethod "$base/slots?model=$([uri]::EscapeDataString($id))" -TimeoutSec 10)[0] } catch { $null }
}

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

# Per-model bookkeeping: the router swaps models, so remember each one's last saved task.
$lastSavedTask = @{}
$lastSave = @{}
$m0 = Get-LoadedModel
if ($m0) { $lastSavedTask[$m0] = (Get-Slot $m0).id_task; $lastSave[$m0] = Get-Date }
while ($true) {
    Start-Sleep $CheckEverySec
    if (-not (Test-Server)) { Write-Log 'llama-server down; restarting'; Start-Model; continue }
    $id = Get-LoadedModel
    $s = Get-Slot $id
    if (-not $s -or $s.is_processing) { continue }
    $changed = $s.id_task -ne $lastSavedTask[$id] -and $s.n_prompt_tokens_cache -gt 0
    $due = -not $lastSave[$id] -or ((Get-Date) - $lastSave[$id]).TotalMinutes -ge $SaveEveryMin
    if ($changed -and $due) {
        & pwsh -NoProfile -File (Join-Path $PSScriptRoot 'warm-cache.ps1') -Save -Model $id *>> $logFile
        $lastSavedTask[$id] = $s.id_task; $lastSave[$id] = Get-Date
    }
}
