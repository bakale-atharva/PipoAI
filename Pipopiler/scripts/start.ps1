# Start llama-server in router mode: one server on :8080, one child process per model,
# loaded on demand by the request's "model" field (only $Pipo.ModelsMax at a time).
# Per-model flags come from $Pipo.Models in config.ps1 via a generated preset INI.
# Usage: pwsh -File start.ps1 [-TimeoutSec 900] [-Foreground]
param([int]$TimeoutSec = 900, [switch]$Foreground)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"

if (-not (Test-Path $Pipo.ServerExe)) { throw "missing: $($Pipo.ServerExe)" }
New-Item -ItemType Directory -Force $Pipo.LogsDir, $Pipo.KvCacheDir | Out-Null

# Launch through WMI so a server is fully detached and inherits no console/pipe handles
# (Start-Process -Redirect* makes callers' pipes hang until the server exits).
function Start-Detached([string[]]$argv, [string]$log) {
    $q = { param($s) if ($s -match '[\s"]') { '"' + ($s -replace '"', '\"') + '"' } else { $s } }
    # WMI-launched processes don't inherit this shell's environment, so set the switch inside cmd
    $envSet = if ($Pipo.PreRead) { 'set PIPO_PREREAD=1&& ' } else { '' }
    if ($Pipo.Trace) { $envSet += 'set PIPO_TRACE=1&& ' }
    $cmdline = 'cmd.exe /c "' + $envSet + (& $q $Pipo.ServerExe) + ' ' + (($argv | % { & $q "$_" }) -join ' ') + " > `"$log`" 2>&1`""
    $r = Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdline; CurrentDirectory = $Pipo.Root }
    if ($r.ReturnValue -ne 0) { throw "process create failed ($($r.ReturnValue))" }
    Start-Sleep 2
    $p = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($r.ProcessId) AND Name='llama-server.exe'" | Select -First 1
    if (-not $p) { Get-Content $log -Tail 30 -EA 0; throw "llama-server did not start (see $log)" }
    Get-Process -Id $p.ProcessId
}
$stamp = '{0:yyyyMMdd-HHmmss}' -f (Get-Date)

# --- embeddings server (OpenClaw memory search): CPU only, tiny ---
$ebase = "http://$($Pipo.Host):$($Pipo.EmbedPort)"
$eup = try { (Invoke-RestMethod "$ebase/health" -TimeoutSec 2).status -eq 'ok' } catch { $false }
if (-not $eup -and -not $Foreground -and (Test-Path $Pipo.EmbedPath)) {
    $eargv = @('-m', $Pipo.EmbedPath, '--alias', $Pipo.EmbedAlias, '--embedding', '--pooling', 'mean',
               '--host', $Pipo.Host, '--port', $Pipo.EmbedPort, '--device', 'none', '-ngl', '0', '-c', '2048', '-b', '2048', '-ub', '2048',   # nomic's training context is 2048
               '-np', '1', '-t', '2')
    $ep = Start-Detached $eargv (Join-Path $Pipo.LogsDir "embed-$stamp.log")
    Set-Content (Join-Path $Pipo.LogsDir 'embed.pid') $ep.Id
    Write-Host "embeddings pid $($ep.Id) on $ebase/v1"
}

$base = "http://$($Pipo.Host):$($Pipo.Port)"
try { if ((Invoke-RestMethod "$base/health" -TimeoutSec 2).status -eq 'ok') { Write-Host "already running at $base"; exit 0 } } catch {}

# --- preset INI: one section per model that exists on disk ---
$ini = [Collections.Generic.List[string]]@('version = 1', '')
foreach ($id in $Pipo.Models.Keys) {
    $m = $Pipo.Models[$id]
    if (-not (Test-Path $m.Path)) { Write-Host "skipping $id (not downloaded)"; continue }
    $ini.Add("[$id]")
    $ini.Add("model = $($m.Path)")
    $ini.Add("c = $($m.Ctx)")
    $ini.Add("n-cpu-moe = $($m.NCpuMoe)")
    $ini.Add("ctk = $($m.KvType)"); $ini.Add("ctv = $($m.KvType)")
    $ini.Add("b = $($m.Batch)"); $ini.Add("ub = $($m.UBatch)")
    $ini.Add("np = $(if ($m.Parallel) { $m.Parallel } else { $Pipo.Parallel })")
    foreach ($k in $m.Extra.Keys) { $ini.Add("$k = $($m.Extra[$k])") }
    if ($id -eq $Pipo.DefaultModel) { $ini.Add('load-on-startup = true') }
    $ini.Add('')
}
$iniPath = Join-Path $Pipo.LogsDir 'router.ini'
Set-Content $iniPath $ini -Encoding utf8NoBOM

# Shared flags: children inherit the router's command line. mmap stays on and we
# never pass --mlock, so the OS page cache holds hot experts and evicts cold ones.
$argv = @(
    '--models-preset', $iniPath, '--models-max', $Pipo.ModelsMax,
    '--host', $Pipo.Host, '--port', $Pipo.Port,
    '-ngl', $Pipo.GpuLayers, '-fa', 'on',   # no -np here: slots are per model (preset "np")
    '-t', $Pipo.Threads, '-tb', $Pipo.BatchThreads,
    '--cache-ram', $Pipo.CacheRamMiB,
    $(if ($Pipo.Repack) { '--repack' } else { '--no-repack' }),
    '--jinja', '--metrics',
    '--slot-save-path', $Pipo.KvCacheDir
)
$log = Join-Path $Pipo.LogsDir "server-$stamp.log"
Write-Host "llama-server $($argv -join ' ')"
if ($Foreground) { & $Pipo.ServerExe @argv; exit $LASTEXITCODE }

$proc = Start-Detached $argv $log
Set-Content (Join-Path $Pipo.LogsDir 'server.pid') $proc.Id
Write-Host "router pid $($proc.Id), log $log"

# Wait for the router, then for the default model to finish loading.
$sw = [Diagnostics.Stopwatch]::StartNew()
while ($sw.Elapsed.TotalSeconds -lt $TimeoutSec) {
    if ($proc.HasExited) { Get-Content $log -Tail 30; throw "llama-server exited" }
    try {   # router /health is ok before any model loads; wait for the default model's status
        $st = ((Invoke-RestMethod "$base/models" -TimeoutSec 3).data | ? id -eq $Pipo.DefaultModel).status.value
        if ($st -eq 'loaded') { Write-Host ("ready at {0}/v1 ({1} loaded) after {2:N0}s" -f $base, $Pipo.DefaultModel, $sw.Elapsed.TotalSeconds); exit 0 }
    } catch {}
    Start-Sleep 2
}
throw "not healthy after $TimeoutSec s; see $log"
