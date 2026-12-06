# Pipopiler background service (started at login by install-autostart.ps1).
#  1. Starts the CPU-only embeddings llama-server (OpenClaw memory search; replaces LM Studio).
#  2. Starts the llama-server router (default model loads at startup) and restores
#     the default model's saved prompt cache.
#  3. Every few minutes: restarts the router if it died, and re-saves the prompt cache
#     of whichever model is loaded when it has changed and the slot is idle (at most
#     once per SaveEveryMin per model, to limit SSD wear).
#  4. Every GatewayCheckSec: when the OpenClaw gateway (re)starts, runs preload.ps1 so the
#     default model is loaded with a warm prompt cache before the first message arrives.
#  5. Every DemoteCheckSec: when another app takes VRAM, Windows (WDDM) moves part of the fast
#     model's GPU memory into shared system RAM and never moves it back, and prompt reading
#     drops from ~1,750 to ~45 tok/s until the model is reloaded. If the default model's
#     llama-server shows more than DemoteSharedMB (320) of shared GPU memory (healthy: ~200-290 MB;
#     demoted: 396-590 MB, already slow at 396) on two readings in a row while idle, save its prompt cache, unload
#     it and run preload.ps1 (~8 s load + ~2 s cache restore). At most once per DemoteBackoffMin,
#     so a VRAM hog that is still running doesn't cause a reload loop.
param([int]$CheckEverySec = 300, [int]$SaveEveryMin = 60, [int]$GatewayCheckSec = 15,
      [int]$DemoteCheckSec = 30, [int]$DemoteSharedMB = 320, [int]$DemoteBackoffMin = 10)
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

$ebase = "http://$($Pipo.Host):$($Pipo.EmbedPort)"
function Test-Embed { try { (Invoke-RestMethod "$ebase/health" -TimeoutSec 5).status -eq 'ok' } catch { $false } }

function Start-Model {   # start.ps1 starts whichever of the embeddings server / router is down
    & pwsh -NoProfile -File (Join-Path $PSScriptRoot 'start.ps1') *>> $logFile
    if (Test-Server) {
        & pwsh -NoProfile -File (Join-Path $PSScriptRoot 'warm-cache.ps1') -Restore *>> $logFile
        Write-Log 'llama-server up, cache restore attempted'
    } else { Write-Log 'llama-server failed to start' }
}

function Invoke-Preload($why) {
    Write-Log "preload ($why)"
    & pwsh -NoProfile -File (Join-Path $PSScriptRoot 'preload.ps1') *>> $logFile
}
# The OpenClaw gateway is a node process whose command line mentions openclaw and gateway;
# its process ids change whenever it (re)starts.
function Get-GatewayKey {
    $p = @(Get-CimInstance Win32_Process -Filter "Name='node.exe'" -EA 0 | ? { $_.CommandLine -match 'openclaw' -and $_.CommandLine -match 'gateway' })
    ($p.ProcessId | Sort) -join ','
}

# Shared (system-RAM) GPU memory of the llama-server child that serves model $id, in MB.
# The router runs each loaded model as a child process started with "--alias <id>".
function Get-ModelSharedMB($id) {
    $p = Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" -EA 0 |
        ? { $_.CommandLine -match "--alias $([regex]::Escape($id))(\s|$)" } | Select -First 1
    if (-not $p) { return $null }
    $s = (Get-Counter '\GPU Process Memory(*)\Shared Usage' -EA 0).CounterSamples |
        ? { $_.InstanceName -like "pid_$($p.ProcessId)_*" }
    [int](($s | Measure-Object CookedValue -Sum).Sum / 1MB)
}
function Repair-Demotion($id, $mb) {
    Write-Log "fast model demoted to shared RAM ($mb MB shared > $DemoteSharedMB); saving cache and reloading"
    & pwsh -NoProfile -File (Join-Path $PSScriptRoot 'warm-cache.ps1') -Save -Model $id *>> $logFile
    try {
        Invoke-RestMethod "$base/models/unload" -Method Post -ContentType 'application/json' `
            -Body (@{ model = $id } | ConvertTo-Json -Compress) -TimeoutSec 30 | Out-Null
    } catch { Write-Log "unload failed: $_"; return }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ((Get-LoadedModel) -eq $id -and $sw.Elapsed.TotalSeconds -lt 60) { Start-Sleep 1 }
    Invoke-Preload 'reload after VRAM demotion'
    Start-Sleep 5
    Write-Log "after reload: $(Get-ModelSharedMB $id) MB shared"
}

Write-Log '--- service start'
if (-not (Test-Server) -or -not (Test-Embed)) { Start-Model } else { Write-Log 'llama-server + embeddings already running' }
$gwKey = Get-GatewayKey
if ($gwKey) { Invoke-Preload 'service start, gateway running' }

# Per-model bookkeeping: the router swaps models, so remember each one's last saved task.
$lastSavedTask = @{}
$lastSave = @{}
$m0 = Get-LoadedModel
if ($m0) { $lastSavedTask[$m0] = (Get-Slot $m0).id_task; $lastSave[$m0] = Get-Date }
$nextCheck = (Get-Date).AddSeconds($CheckEverySec)
$nextDemote = (Get-Date).AddSeconds($DemoteCheckSec); $overCount = 0; $lastRepair = [datetime]::MinValue
while ($true) {
    Start-Sleep $GatewayCheckSec
    $k = Get-GatewayKey
    if ($k -and $k -ne $gwKey) {
        $gwKey = $k
        if (Test-Server) { Invoke-Preload "gateway started (node pid $k)" }
    } elseif (-not $k) { $gwKey = '' }
    if ((Get-Date) -ge $nextDemote) {
        $nextDemote = (Get-Date).AddSeconds($DemoteCheckSec)
        $fast = $Pipo.DefaultModel
        $mb = if ((Get-LoadedModel) -eq $fast) { Get-ModelSharedMB $fast } else { $null }
        if ($mb -gt $DemoteSharedMB) { $overCount++ } else { $overCount = 0 }
        if ($overCount -ge 2 -and ((Get-Date) - $lastRepair).TotalMinutes -ge $DemoteBackoffMin -and
            -not (Test-PipoBusy $fast -OnError $true)) {   # no reply = busy: never cut a request off
            $lastRepair = Get-Date; $overCount = 0
            Repair-Demotion $fast $mb
        }
    }
    if ((Get-Date) -lt $nextCheck) { continue }
    $nextCheck = (Get-Date).AddSeconds($CheckEverySec)
    if (-not (Test-Server)) { Write-Log 'llama-server down; restarting'; Start-Model; continue }
    if (-not (Test-Embed)) { Write-Log 'embeddings server down; restarting'; & pwsh -NoProfile -File (Join-Path $PSScriptRoot 'start.ps1') *>> $logFile }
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
