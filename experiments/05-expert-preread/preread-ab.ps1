# Experiment 5 A/B: official CPU backend vs patched with the pre-read off vs patched with it on.
# For every run it restarts a temporary router (same flags as the normal one) from the chosen
# server folder with the chosen PIPO_PREREAD value, so the hard model always starts cold.
# Each run: load, a 2.7k-token prompt pass, then 96 tokens at temperature 0 (output hashed, so
# identical text can be checked). Arm order rotates every round. The normal router is ALWAYS
# restored afterwards (start.ps1 + cache restore). The embeddings server is not touched.
# Usage: pwsh -File preread-ab.ps1 [-Rounds 3]          max can't reply while it runs.
param([int]$Rounds = 3, [string[]]$Only)
$ErrorActionPreference = 'Stop'
$root = Split-Path (Split-Path $PSScriptRoot)
$scripts = Join-Path $root 'Pipopiler\scripts'
. "$scripts\config.ps1"
$hard = Get-PipoModel hard
$base = "http://$($Pipo.Host):$($Pipo.Port)"
$csv = Join-Path $Pipo.LogsDir 'preread-ab.csv'
$officialExe = $Pipo.OfficialExe
$prereadExe = $officialExe.Replace("llama-$($Pipo.LlamaBuild)\", "llama-$($Pipo.LlamaBuild)-preread\")
if (-not (Test-Path $prereadExe)) { throw "missing $prereadExe (run build.ps1)" }
$arms = [ordered]@{
    'official'    = @{ Exe = $officialExe; Env = '' }
    'preread-off' = @{ Exe = $prereadExe;  Env = 'set PIPO_PREREAD=0&& ' }
    'preread-on'  = @{ Exe = $prereadExe;  Env = 'set PIPO_PREREAD=1&& set PIPO_PREREAD_LOG=1&& set PIPO_TRACE=0&& ' }
    # Phase C2: same build, plus the expert trace ring (must match preread-on in speed and output)
    'preread-on+trace' = @{ Exe = $prereadExe; Env = 'set PIPO_PREREAD=1&& set PIPO_PREREAD_LOG=1&& set PIPO_TRACE=1&& ' }
}
# -Only limits the run to some arms, e.g. -Only preread-on,preread-on+trace
$Only = @($Only | % { $_ -split ',' } | % Trim | ? { $_ })   # pwsh -File passes "a,b" as one string
if ($Only) { if ($bad = $Only | ? { $_ -notin $arms.Keys }) { throw "unknown arm(s): $($bad -join ', ')" }; foreach ($k in @($arms.Keys)) { if ($k -notin $Only) { $arms.Remove($k) } } }

$routerCmd = (Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | ? CommandLine -match '--models-preset' | Select -First 1).CommandLine
if (-not $routerCmd) { throw 'normal router not running' }
$routerArgs = $routerCmd.Substring($routerCmd.IndexOf('--models-preset'))   # everything after the exe

function Stop-Router {
    $ids = @(Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | ? CommandLine -match '--models-preset' | % ProcessId)
    $ids += @(Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | ? { $_.ParentProcessId -in $ids } | % ProcessId)
    foreach ($id in ($ids | Select -Unique)) { Stop-Process -Id $id -Force -EA 0 }
    Start-Sleep 3
}
function Start-ArmRouter($arm, $log) {
    $a = $arms[$arm]
    $cmd = "cmd.exe /c `"$($a.Env)`"$($a.Exe)`" $routerArgs > `"$log`" 2>&1`""
    $r = Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd; CurrentDirectory = $Pipo.Root }
    if ($r.ReturnValue -ne 0) { throw "router start failed ($($r.ReturnValue))" }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($true) { try { if ((Invoke-RestMethod "$base/models" -TimeoutSec 3).data.id -contains $hard) { break } } catch {}; if ($sw.Elapsed.TotalSeconds -gt 300) { throw "router ($arm) not up" }; Start-Sleep 2 }
    $rp = (Get-CimInstance Win32_Process -Filter "ParentProcessId=$($r.ProcessId) AND Name='llama-server.exe'").ProcessId
    Set-Content (Join-Path $Pipo.LogsDir 'server.pid') $rp
}
function Invoke-Req($prompt, $n) {
    $b = @{ model = $hard; prompt = $prompt; n_predict = $n; temperature = 0; cache_prompt = $false } | ConvertTo-Json
    Invoke-RestMethod "$base/completion" -Method Post -Body $b -ContentType 'application/json' -TimeoutSec 7200
}
function Get-CpuDll {   # which ggml-cpu file the hard model's process actually loaded
    $child = Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | ? { $_.CommandLine -match [regex]::Escape("--alias $hard") } | Select -First 1
    if (-not $child) { return '?' }
    ((Get-Process -Id $child.ProcessId).Modules | ? ModuleName -like 'ggml-cpu*' | % FileName) -join ','
}

$words = 1540; $sb = [Text.StringBuilder]::new(); $i = 0
while (($sb.ToString() -split ' ').Count -lt $words) { $i++; [void]$sb.Append("Record $i notes that sensor $($i*7 % 97) reported value $($i*13 % 1009) at hour $($i % 24) on day $($i % 31). ") }
$longPrompt = "Below is a log. Summarise it.`n`n$sb`n`nSummary:"
$genPrompt = 'Write a detailed explanation of how a refrigerator works, step by step.'
$sha = [Security.Cryptography.SHA256]::Create()
$rows = @()
$order = @($arms.Keys)
try {
    for ($round = 1; $round -le $Rounds; $round++) {
        $rot = ($round - 1) % $order.Count
        $thisRound = @(for ($k = 0; $k -lt $order.Count; $k++) { $order[($rot + $k) % $order.Count] })
        foreach ($arm in $thisRound) {
            Stop-Router
            $log = Join-Path $Pipo.LogsDir ("server-{0}-r{1}.log" -f $arm, $round)
            Start-ArmRouter $arm $log
            $null = Invoke-Req 'Hi' 1
            $dllPath = Get-CpuDll
            $pa = Invoke-Req $longPrompt 1
            $job = Start-Job {
                while ($true) {
                    $s = (Get-Counter '\PhysicalDisk(_Total)\Disk Read Bytes/sec', '\PhysicalDisk(_Total)\Disk Reads/sec', '\Memory\Pages Input/sec', '\Memory\Available MBytes' -EA 0).CounterSamples
                    [pscustomobject]@{
                        Bytes = ($s | ? Path -match 'read bytes').CookedValue
                        Reads = ($s | ? Path -match 'disk reads/sec').CookedValue
                        PagesIn = ($s | ? Path -match 'pages input').CookedValue
                        AvailMB = ($s | ? Path -match 'available').CookedValue
                    }
                }
            }
            Start-Sleep 2
            $ga = Invoke-Req $genPrompt 96
            Stop-Job $job; $s = Receive-Job $job; Remove-Job $job -Force
            $bytes = ($s.Bytes | Measure -Sum).Sum; $reads = ($s.Reads | Measure -Sum).Sum
            $hooks = @(Select-String $log -Pattern 'pipo-preread: (\d+) calls' -EA 0)
            $row = [pscustomobject]@{
                Time = (Get-Date -f 'yyyy-MM-dd HH:mm'); Round = $round; Arm = $arm
                PromptTokS = [math]::Round($pa.timings.prompt_per_second, 1)
                GenTokS = [math]::Round($ga.timings.predicted_per_second, 2)
                DiskMBperTok = [math]::Round((($s.Bytes | Measure -Average).Average / 1MB) / [math]::Max($ga.timings.predicted_per_second, 0.01), 0)
                AvgReadKB = if ($reads) { [math]::Round($bytes / $reads / 1KB, 0) } else { 0 }
                PagesInS = [int](($s.PagesIn | Measure -Average).Average)
                MinAvailMB = [int](($s.AvailMB | Measure -Minimum).Minimum)
                HookCalls = if ($hooks) { [int]$hooks[-1].Matches[0].Groups[1].Value } else { 0 }
                OutHash = ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($ga.content))) -replace '-').Substring(0, 12)
                CpuDll = $dllPath
            }
            $row | Export-Csv $csv -Append -NoTypeInformation
            $rows += $row
            '{0,-11} r{1}  prompt {2,5}  gen {3,5} tok/s  {4,4} MB/tok  avg read {5,4} KB  hook calls {6,6}  out {7}  [{8}]' -f $arm, $round, $row.PromptTokS, $row.GenTokS, $row.DiskMBperTok, $row.AvgReadKB, $row.HookCalls, $row.OutHash, (Split-Path (Split-Path $dllPath) -Leaf)
        }
    }
    ''
    'Summary (mean, min-max over rounds)'
    foreach ($arm in $order) {
        $x = $rows | ? Arm -eq $arm
        $f = { param($p, $d) $m = $x.$p | Measure -Average -Minimum -Maximum; '{0} ({1}-{2})' -f [math]::Round($m.Average, $d), $m.Minimum, $m.Maximum }
        '{0,-11} gen {1,-18} prompt {2,-20} MB/tok {3,-16} avg read KB {4,-14} outputs {5}' -f $arm, (& $f GenTokS 2), (& $f PromptTokS 1), (& $f DiskMBperTok 0), (& $f AvgReadKB 0), (($x.OutHash | Select -Unique) -join ',')
    }
}
finally {
    'restoring the normal router...'
    Stop-Router
    & pwsh -NoProfile -File "$scripts\start.ps1"
    & pwsh -NoProfile -File "$scripts\warm-cache.ps1" -Restore
}
