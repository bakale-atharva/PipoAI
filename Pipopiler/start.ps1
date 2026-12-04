# Start llama-server with SSD-streaming settings from config.ps1.
# Usage: pwsh -File start.ps1 [-NCpuMoe 40] [-Threads 6] [-KvCacheType q4_0] [-CtxSize 65536] [-Foreground]
param([string]$ModelFile = '', [int]$NCpuMoe = -1, [int]$Threads = -1, [string]$KvCacheType = '', [int]$CtxSize = -1, [int]$UBatch = -1,
      [int]$TimeoutSec = 900, [switch]$Foreground)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"
if ($ModelFile)      { $Pipo.ModelFile = $ModelFile; $Pipo.ModelPath = Join-Path $Pipo.ModelsDir $ModelFile }
if ($NCpuMoe -ge 0)  { $Pipo.NCpuMoe = $NCpuMoe }
if ($Threads -gt 0)  { $Pipo.Threads = $Threads }
if ($KvCacheType)    { $Pipo.KvCacheType = $KvCacheType }
if ($CtxSize -gt 0)  { $Pipo.CtxSize = $CtxSize }
if ($UBatch -gt 0)   { $Pipo.UBatchSize = $UBatch; $Pipo.BatchSize = [math]::Max($Pipo.BatchSize, $UBatch) }

foreach ($p in $Pipo.ServerExe, $Pipo.ModelPath) { if (-not (Test-Path $p)) { throw "missing: $p" } }
New-Item -ItemType Directory -Force $Pipo.LogsDir, $Pipo.KvCacheDir | Out-Null

$base = "http://$($Pipo.Host):$($Pipo.Port)"
try { if ((Invoke-RestMethod "$base/health" -TimeoutSec 2).status -eq 'ok') { Write-Host "already running at $base"; exit 0 } } catch {}

# mmap stays on (llama.cpp default) and we never pass --mlock: the OS page cache
# holds the hot experts and evicts cold ones back to the SSD.
$argv = @(
    '-m', $Pipo.ModelPath,
    '--alias', $Pipo.ModelAlias,
    '--host', $Pipo.Host, '--port', $Pipo.Port,
    '-ngl', $Pipo.GpuLayers, '--n-cpu-moe', $Pipo.NCpuMoe,
    '-c', $Pipo.CtxSize, '-np', $Pipo.Parallel,
    '-fa', 'on', '-ctk', $Pipo.KvCacheType, '-ctv', $Pipo.KvCacheType,
    '-b', $Pipo.BatchSize, '-ub', $Pipo.UBatchSize,
    '-t', $Pipo.Threads, '-tb', $Pipo.BatchThreads,
    # (no --cache-reuse: unsupported for this hybrid-attention model; plain prefix caching still works)
    '--checkpoint-min-step', $Pipo.CheckpointMinStep, '--ctx-checkpoints', $Pipo.CtxCheckpoints,
    '--cache-ram', $Pipo.CacheRamMiB,
    $(if ($Pipo.Repack) { '--repack' } else { '--no-repack' }),
    $(if ($Pipo.NoHost) { '--no-host' }),
    '--jinja', '--metrics',
    '--slot-save-path', $Pipo.KvCacheDir
)
$log = Join-Path $Pipo.LogsDir ("server-{0:yyyyMMdd-HHmmss}.log" -f (Get-Date))
Write-Host "llama-server $($argv -join ' ')"
if ($Foreground) { & $Pipo.ServerExe @argv; exit $LASTEXITCODE }

# Launch through WMI so the server is fully detached and inherits no console/pipe
# handles (Start-Process -Redirect* makes callers' pipes hang until the server exits).
$q = { param($s) if ($s -match '[\s"]') { '"' + ($s -replace '"', '\"') + '"' } else { $s } }
$cmdline = 'cmd.exe /c "' + (& $q $Pipo.ServerExe) + ' ' + (($argv | % { & $q "$_" }) -join ' ') + " > `"$log`" 2>&1`""
$r = Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdline; CurrentDirectory = $Pipo.Root }
if ($r.ReturnValue -ne 0) { throw "process create failed ($($r.ReturnValue))" }
Start-Sleep 2
$proc = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($r.ProcessId) AND Name='llama-server.exe'" | Select -First 1
if (-not $proc) { Get-Content $log -Tail 30 -EA 0; throw 'llama-server did not start' }
$proc = Get-Process -Id $proc.ProcessId
Set-Content (Join-Path $Pipo.LogsDir 'server.pid') $proc.Id
Write-Host "pid $($proc.Id), log $log"

$sw = [Diagnostics.Stopwatch]::StartNew()
while ($sw.Elapsed.TotalSeconds -lt $TimeoutSec) {
    if ($proc.HasExited) { Get-Content $log -Tail 30; throw "llama-server exited" }
    try { if ((Invoke-RestMethod "$base/health" -TimeoutSec 2).status -eq 'ok') {
        Write-Host ("ready at {0}/v1 after {1:N0}s" -f $base, $sw.Elapsed.TotalSeconds); exit 0 } } catch {}
    Start-Sleep 2
}
throw "not healthy after $TimeoutSec s; see $log"
