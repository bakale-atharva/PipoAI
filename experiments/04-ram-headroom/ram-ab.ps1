# Experiment 4: does giving the hard model's experts more RAM make generation faster?
# Starts a temporary router whose preset INI adds variants of the hard model that differ only in
# how much RAM llama-server keeps for itself (compute buffer, KV cache, prompt cache, checkpoints),
# runs them round-robin (-Rounds times each), then ALWAYS restores the normal router (start.ps1 +
# cache restore). Each run: load + warm, a 2.7k-token prompt pass, then 96 generated tokens.
# Usage: pwsh -File ram-ab.ps1 [-Set run1|run2] [-Rounds 3]
# max can't reply while it runs (about 20-25 minutes).
param([string]$Set = 'run2', [int]$Rounds = 3)
$ErrorActionPreference = 'Stop'
$scripts = Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'Pipopiler\scripts'
. "$scripts\config.ps1"
$hard = Get-PipoModel hard
$base = "http://$($Pipo.Host):$($Pipo.Port)"
$csv = Join-Path $Pipo.LogsDir 'ram-ab.csv'

# --- variants: the hard model's normal section plus overrides ---
$sets = @{
    run1 = [ordered]@{
        'hard-base'   = @{}
        'hard-ub1024' = @{ ub = 1024 }
        'hard-c32k'   = @{ c = 32768 }
        'hard-lean'   = @{ ub = 1024; c = 32768; 'cache-ram' = 0; 'ctx-checkpoints' = 8 }
    }
    run2 = [ordered]@{
        'hard-base'         = @{}
        'hard-c32k'         = @{ c = 32768 }
        'hard-q4kv'         = @{ ctk = 'q4_0'; ctv = 'q4_0' }
        'hard-q4kv-nocache' = @{ ctk = 'q4_0'; ctv = 'q4_0'; 'cache-ram' = 0 }
    }
    run3 = [ordered]@{
        'hard-base'      = @{}
        'hard-c32k'      = @{ c = 32768 }
        'hard-c48k-q4kv' = @{ c = 49152; ctk = 'q4_0'; ctv = 'q4_0' }
        'hard-c32k-q4kv' = @{ c = 32768; ctk = 'q4_0'; ctv = 'q4_0' }
    }
}
$variants = $sets[$Set]
if (-not $variants) { throw "unknown -Set $Set (known: $($sets.Keys -join ', '))" }
$normalIni = Get-Content (Join-Path $Pipo.LogsDir 'router.ini')
$start = [array]::IndexOf($normalIni, "[$hard]")
if ($start -lt 0) { throw "no [$hard] section in router.ini" }
$hardLines = @(); for ($i = $start + 1; $i -lt $normalIni.Count -and $normalIni[$i] -notmatch '^\['; $i++) { if ($normalIni[$i].Trim()) { $hardLines += $normalIni[$i] } }
$ini = [Collections.Generic.List[string]]$normalIni
foreach ($v in $variants.Keys) {
    $kv = [ordered]@{}; foreach ($l in $hardLines) { $k, $val = $l -split '\s*=\s*', 2; $kv[$k] = $val }
    foreach ($k in $variants[$v].Keys) { $kv[$k] = $variants[$v][$k] }
    $kv.Remove('load-on-startup')
    $ini.Add(''); $ini.Add("[$v]"); foreach ($k in $kv.Keys) { $ini.Add("$k = $($kv[$k])") }
}
$abIni = Join-Path $Pipo.LogsDir 'router-ab.ini'
Set-Content $abIni $ini -Encoding utf8NoBOM

function Stop-Router {
    $pidFile = Join-Path $Pipo.LogsDir 'server.pid'
    $rp = if (Test-Path $pidFile) { [int](Get-Content $pidFile) } else { 0 }
    # the router's own process, its model children, and the cmd.exe wrapper's child
    $ids = @(Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | ? { $_.ProcessId -eq $rp -or $_.ParentProcessId -eq $rp -or $_.CommandLine -match '--models-preset' } | % ProcessId)
    $ids += @(Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | ? { $_.ParentProcessId -in $ids } | % ProcessId)
    foreach ($id in ($ids | Select -Unique)) { Stop-Process -Id $id -Force -EA 0 }
    Start-Sleep 3
}
function Invoke-Req($model, $prompt, $n) {
    $b = @{ model = $model; prompt = $prompt; n_predict = $n; temperature = 0; cache_prompt = $false } | ConvertTo-Json
    Invoke-RestMethod "$base/completion" -Method Post -Body $b -ContentType 'application/json' -TimeoutSec 7200
}

# --- start the temporary router (same flags as start.ps1, different preset INI) ---
$routerCmd = (Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | ? CommandLine -match '--models-preset' | Select -First 1).CommandLine
if (-not $routerCmd) { throw 'normal router not running' }
$abCmd = $routerCmd.Replace((Join-Path $Pipo.LogsDir 'router.ini'), $abIni)
if ($abCmd -eq $routerCmd) { throw 'could not swap the preset path' }
$abLog = Join-Path $Pipo.LogsDir ('server-ab-{0:yyyyMMdd-HHmmss}.log' -f (Get-Date))
try {
    Stop-Router
    $r = Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ CommandLine = "cmd.exe /c `"$abCmd > `"$abLog`" 2>&1`""; CurrentDirectory = $Pipo.Root }
    if ($r.ReturnValue -ne 0) { throw "router start failed ($($r.ReturnValue))" }
    Start-Sleep 3
    $rp = (Get-CimInstance Win32_Process -Filter "ParentProcessId=$($r.ProcessId) AND Name='llama-server.exe'").ProcessId
    Set-Content (Join-Path $Pipo.LogsDir 'server.pid') $rp
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($true) { try { if ((Invoke-RestMethod "$base/models" -TimeoutSec 3).data.id -contains 'hard-base') { break } } catch {}; if ($sw.Elapsed.TotalSeconds -gt 300) { throw 'temporary router not up' }; Start-Sleep 2 }
    "temporary router up (pid $rp)"

    $words = 1540; $sb = [Text.StringBuilder]::new(); $i = 0
    while (($sb.ToString() -split ' ').Count -lt $words) { $i++; [void]$sb.Append("Record $i notes that sensor $($i*7 % 97) reported value $($i*13 % 1009) at hour $($i % 24) on day $($i % 31). ") }
    $longPrompt = "Below is a log. Summarise it.`n`n$sb`n`nSummary:"
    $genPrompt = 'Write a detailed explanation of how a refrigerator works, step by step.'
    $rows = @()
    for ($round = 1; $round -le $Rounds; $round++) {
        foreach ($v in $variants.Keys) {
            $null = Invoke-Req $v 'Hi' 1
            $pa = Invoke-Req $v $longPrompt 1
            $job = Start-Job {
                while ($true) {
                    $s = (Get-Counter '\Process(llama-server*)\Working Set - Private', '\PhysicalDisk(_Total)\Disk Read Bytes/sec', '\Memory\Available MBytes', '\Paging File(_Total)\% Usage' -EA 0).CounterSamples
                    [pscustomobject]@{
                        PrivMB  = (($s | ? Path -match 'working set' | Measure CookedValue -Maximum).Maximum) / 1MB
                        DiskMBs = (($s | ? Path -match 'disk read').CookedValue) / 1MB
                        AvailMB = ($s | ? Path -match 'available').CookedValue
                        PfPct   = ($s | ? Path -match 'paging file').CookedValue
                    }
                }
            }
            Start-Sleep 2
            $ga = Invoke-Req $v $genPrompt 96
            Stop-Job $job; $s = Receive-Job $job; Remove-Job $job -Force
            $row = [pscustomobject]@{
                Time = (Get-Date -f 'yyyy-MM-dd HH:mm'); Round = $round; Variant = $v
                PromptTokS = [math]::Round($pa.timings.prompt_per_second, 1)
                GenTokS = [math]::Round($ga.timings.predicted_per_second, 2)
                DiskMBperTok = [math]::Round((($s.DiskMBs | Measure -Average).Average) / [math]::Max($ga.timings.predicted_per_second, 0.01), 0)
                LlamaPrivMB = [int](($s.PrivMB | Measure -Maximum).Maximum)
                MinAvailMB = [int](($s.AvailMB | Measure -Minimum).Minimum)
                PagefilePct = [math]::Round(($s.PfPct | Measure -Maximum).Maximum, 1)
            }
            $row | Export-Csv $csv -Append -NoTypeInformation
            $rows += $row
            '{0} r{1}  prompt {2,5} tok/s  gen {3,5} tok/s  {4,4} MB/tok  llama private {5,5} MB  min free {6,4} MB  pagefile {7}%' -f $v, $round, $row.PromptTokS, $row.GenTokS, $row.DiskMBperTok, $row.LlamaPrivMB, $row.MinAvailMB, $row.PagefilePct
        }
    }
    ''
    'Summary (mean, min-max over rounds)'
    foreach ($v in $variants.Keys) {
        $x = $rows | ? Variant -eq $v
        $f = { param($p, $d) $m = $x.$p | Measure -Average -Minimum -Maximum; '{0} ({1}-{2})' -f [math]::Round($m.Average, $d), $m.Minimum, $m.Maximum }
        '{0,-12} gen {1,-18} prompt {2,-20} MB/tok {3,-16} llama private MB {4}' -f $v, (& $f GenTokS 2), (& $f PromptTokS 1), (& $f DiskMBperTok 0), (& $f LlamaPrivMB 0)
    }
}
finally {
    'restoring the normal router...'
    Stop-Router
    & pwsh -NoProfile -File "$scripts\start.ps1"
    & pwsh -NoProfile -File "$scripts\warm-cache.ps1" -Restore
}
