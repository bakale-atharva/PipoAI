# Experiment 6: smaller quantizations of the hard or code model, tested with the current settings.
# Starts a temporary router (same flags as the normal one, PIPO_PREREAD=1 like start.ps1) whose
# preset INI adds one section per candidate file. Each section is a copy of that model's normal
# section (context, KV type, n-cpu-moe, batch...) with only "model =" changed. The first arm is the
# file the model uses now.
#   Speed:   -Rounds rounds, order rotated; each run = load, 2.7k-token prompt pass, 96 tokens at temp 0.
#   Quality: fixed tasks at temp 0, thinking off: short questions with known answers (reasoning for
#            hard, code reading for code), tool calls (name + arguments checked), one longer answer
#            saved for reading.
# Rows go to Pipopiler/logs/quant-ab.csv and quant-quality.csv; answers to results/quality-<arm>.md.
# The normal router is ALWAYS restored afterwards. max can't reply while it runs.
# Usage: pwsh -File quant-ab.ps1 [-Model hard|code] [-Rounds 3] [-SkipSpeed] [-SkipQuality]
param([ValidateSet('hard', 'code')][string]$Model = 'hard', [int]$Rounds = 3, [switch]$SkipSpeed, [switch]$SkipQuality)
$ErrorActionPreference = 'Stop'
$root = Split-Path (Split-Path $PSScriptRoot)
$scripts = Join-Path $root 'Pipopiler\scripts'
. "$scripts\config.ps1"
$hard = Get-PipoModel $Model          # the model under test (name kept from the hard-only version)
$base = "http://$($Pipo.Host):$($Pipo.Port)"
$resDir = Join-Path $PSScriptRoot 'results'; New-Item -ItemType Directory -Force $resDir | Out-Null

$candidates = @{
    hard = [ordered]@{ 'hard-q3kxl' = 'Qwen3.6-35B-A3B-UD-Q3_K_XL.gguf'; 'hard-iq3xxs' = 'Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf' }
    code = [ordered]@{ 'code-q3kxl' = 'Qwen3-Coder-30B-A3B-Instruct-UD-Q3_K_XL.gguf'; 'code-iq3xxs' = 'Qwen3-Coder-30B-A3B-Instruct-UD-IQ3_XXS.gguf' }
}
$curPath = $Pipo.Models[$hard].Path
$arms = [ordered]@{ "$Model-current" = $curPath }
foreach ($a in $candidates[$Model].Keys) {
    $p = Join-Path $Pipo.ModelsDir $candidates[$Model][$a]
    if ($p -eq $curPath) { continue }
    if (Test-Path $p) { $arms[$a] = $p } else { Write-Host "skipping $a (not on disk)" }
}
if ($arms.Count -lt 2) { throw "need at least one candidate file next to the current one" }
$firstArm = @($arms.Keys)[0]

# --- preset INI: normal sections + one copy of the hard section per arm ---
$normalIni = Get-Content (Join-Path $Pipo.LogsDir 'router.ini')
$start = [array]::IndexOf($normalIni, "[$hard]")
if ($start -lt 0) { throw "no [$hard] section in router.ini" }
$hardLines = @(); for ($i = $start + 1; $i -lt $normalIni.Count -and $normalIni[$i] -notmatch '^\['; $i++) { if ($normalIni[$i].Trim()) { $hardLines += $normalIni[$i] } }
$ini = [Collections.Generic.List[string]]$normalIni
foreach ($a in $arms.Keys) {
    $kv = [ordered]@{}; foreach ($l in $hardLines) { $k, $val = $l -split '\s*=\s*', 2; $kv[$k] = $val }
    $kv['model'] = $arms[$a]; $kv.Remove('load-on-startup')
    $ini.Add(''); $ini.Add("[$a]"); foreach ($k in $kv.Keys) { $ini.Add("$k = $($kv[$k])") }
}
$abIni = Join-Path $Pipo.LogsDir 'router-quant.ini'
Set-Content $abIni $ini -Encoding utf8NoBOM

$routerCmd = (Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | ? CommandLine -match '--models-preset' | Select -First 1).CommandLine
if (-not $routerCmd) { throw 'normal router not running' }
$abCmd = $routerCmd.Replace((Join-Path $Pipo.LogsDir 'router.ini'), $abIni)
if ($abCmd -eq $routerCmd) { throw 'could not swap the preset path' }
$envSet = if ($Pipo.PreRead) { 'set PIPO_PREREAD=1&& ' } else { '' }

function Stop-Router {
    $ids = @(Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | ? CommandLine -match '--models-preset' | % ProcessId)
    $ids += @(Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | ? { $_.ParentProcessId -in $ids } | % ProcessId)
    foreach ($id in ($ids | Select -Unique)) { Stop-Process -Id $id -Force -EA 0 }
    Start-Sleep 3
}
function Start-AbRouter {
    $log = Join-Path $Pipo.LogsDir ('server-quant-{0:yyyyMMdd-HHmmss}.log' -f (Get-Date))
    $r = Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ CommandLine = "cmd.exe /c `"$envSet$abCmd > `"$log`" 2>&1`""; CurrentDirectory = $Pipo.Root }
    if ($r.ReturnValue -ne 0) { throw "router start failed ($($r.ReturnValue))" }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while ($true) { try { if ((Invoke-RestMethod "$base/models" -TimeoutSec 3).data.id -contains $firstArm) { break } } catch {}; if ($sw.Elapsed.TotalSeconds -gt 300) { throw 'temporary router not up' }; Start-Sleep 2 }
    Start-Sleep 2
    $rp = (Get-CimInstance Win32_Process -Filter "ParentProcessId=$($r.ProcessId) AND Name='llama-server.exe'").ProcessId
    Set-Content (Join-Path $Pipo.LogsDir 'server.pid') $rp
}
function Invoke-Req($model, $prompt, $n) {
    $b = @{ model = $model; prompt = $prompt; n_predict = $n; temperature = 0; cache_prompt = $false } | ConvertTo-Json
    Invoke-RestMethod "$base/completion" -Method Post -Body $b -ContentType 'application/json' -TimeoutSec 7200
}
function Invoke-Chat($model, $user, $max, $tools) {
    $b = [ordered]@{ model = $model; messages = @(@{ role = 'user'; content = $user }); max_tokens = $max; temperature = 0
                     chat_template_kwargs = @{ enable_thinking = $false } }
    if ($tools) { $b.tools = $tools }
    Invoke-RestMethod "$base/v1/chat/completions" -Method Post -Body ($b | ConvertTo-Json -Depth 12) -ContentType 'application/json' -TimeoutSec 7200
}
function New-Tool($name, $desc, $props) {
    @{ type = 'function'; function = @{ name = $name; description = $desc
        parameters = @{ type = 'object'; properties = $props; required = @($props.Keys) } } }
}

$sha = [Security.Cryptography.SHA256]::Create()
$order = @($arms.Keys)
try {
    Stop-Router
    Start-AbRouter
    "temporary router up"

    # ---------------- speed ----------------
    if (-not $SkipSpeed) {
        $csv = Join-Path $Pipo.LogsDir 'quant-ab.csv'
        $words = 1540; $sb = [Text.StringBuilder]::new(); $i = 0
        while (($sb.ToString() -split ' ').Count -lt $words) { $i++; [void]$sb.Append("Record $i notes that sensor $($i*7 % 97) reported value $($i*13 % 1009) at hour $($i % 24) on day $($i % 31). ") }
        $longPrompt = "Below is a log. Summarise it.`n`n$sb`n`nSummary:"
        $genPrompt = 'Write a detailed explanation of how a refrigerator works, step by step.'
        $rows = @()
        for ($round = 1; $round -le $Rounds; $round++) {
            $rot = ($round - 1) % $order.Count
            $thisRound = @(for ($k = 0; $k -lt $order.Count; $k++) { $order[($rot + $k) % $order.Count] })
            foreach ($arm in $thisRound) {
                $null = Invoke-Req $arm 'Hi' 1          # loads this arm (models-max 1 unloads the previous one)
                $pa = Invoke-Req $arm $longPrompt 1
                $job = Start-Job {
                    while ($true) {
                        $s = (Get-Counter '\PhysicalDisk(_Total)\Disk Read Bytes/sec', '\PhysicalDisk(_Total)\Disk Reads/sec', '\Memory\Available MBytes' -EA 0).CounterSamples
                        [pscustomobject]@{
                            Bytes = ($s | ? Path -match 'read bytes').CookedValue
                            Reads = ($s | ? Path -match 'disk reads/sec').CookedValue
                            AvailMB = ($s | ? Path -match 'available').CookedValue
                        }
                    }
                }
                Start-Sleep 2
                $ga = Invoke-Req $arm $genPrompt 96
                Stop-Job $job; $s = Receive-Job $job; Remove-Job $job -Force
                $bytes = ($s.Bytes | Measure -Sum).Sum; $reads = ($s.Reads | Measure -Sum).Sum
                $row = [pscustomobject]@{
                    Time = (Get-Date -f 'yyyy-MM-dd HH:mm'); Round = $round; Arm = $arm
                    FileGB = [math]::Round((Get-Item $arms[$arm]).Length / 1GB, 2)
                    PromptTokS = [math]::Round($pa.timings.prompt_per_second, 1)
                    GenTokS = [math]::Round($ga.timings.predicted_per_second, 2)
                    DiskMBperTok = [math]::Round((($s.Bytes | Measure -Average).Average / 1MB) / [math]::Max($ga.timings.predicted_per_second, 0.01), 0)
                    AvgReadKB = if ($reads) { [math]::Round($bytes / $reads / 1KB, 0) } else { 0 }
                    MinAvailMB = [int](($s.AvailMB | Measure -Minimum).Minimum)
                    OutHash = ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($ga.content))) -replace '-').Substring(0, 12)
                }
                $row | Export-Csv $csv -Append -NoTypeInformation
                $rows += $row
                '{0,-12} r{1}  prompt {2,5}  gen {3,5} tok/s  {4,4} MB/tok  avg read {5,4} KB  min free {6,5} MB' -f $arm, $round, $row.PromptTokS, $row.GenTokS, $row.DiskMBperTok, $row.AvgReadKB, $row.MinAvailMB
            }
        }
        ''
        'Speed summary (mean, min-max over rounds)'
        foreach ($arm in $order) {
            $x = $rows | ? Arm -eq $arm
            $f = { param($p, $d) $m = $x.$p | Measure -Average -Minimum -Maximum; '{0} ({1}-{2})' -f [math]::Round($m.Average, $d), $m.Minimum, $m.Maximum }
            '{0,-12} gen {1,-18} prompt {2,-20} MB/tok {3,-16} avg read KB {4}' -f $arm, (& $f GenTokS 2), (& $f PromptTokS 1), (& $f DiskMBperTok 0), (& $f AvgReadKB 0)
        }
    }

    # ---------------- quality ----------------
    if (-not $SkipQuality) {
        $qcsv = Join-Path $Pipo.LogsDir 'quant-quality.csv'
        $codeQs = @(
            @{ Q = 'What does this Python print? Answer with just the output.  print(sorted([3, 1, 2])[::-1])'; A = '\[\s*3,\s*2,\s*1\s*\]' }
            @{ Q = 'What does this Python print? Answer with just the output.  x = [1, 2, 3]; y = x; y.append(4); print(len(x))'; A = '^\D*4\D*$' }
            @{ Q = "What does this JavaScript expression evaluate to? Answer with just the value.  typeof null"; A = '(?i)object' }
            @{ Q = "What does this Python print? Answer with just the output.  print('-'.join(str(i * i) for i in range(4)))"; A = '0-1-4-9' }
            @{ Q = 'In SQL, which keyword removes duplicate rows from a SELECT result? Answer with just the keyword.'; A = '(?i)\bDISTINCT\b' }
            @{ Q = 'What does this Python print? Answer with just the output.  d = {}; d.setdefault("a", []).append(1); d.setdefault("a", []).append(2); print(d["a"])'; A = '\[\s*1,\s*2\s*\]' }
        )
        $reason = @(
            @{ Q = 'A bat and a ball cost $1.10 in total. The bat costs $1.00 more than the ball. How much does the ball cost, in cents? Answer with just the number.'; A = '^\D*5\D*$' }
            @{ Q = 'What is 17 * 23? Answer with just the number.'; A = '\b391\b' }
            @{ Q = 'All bloops are razzies and all razzies are lazzies. Are all bloops definitely lazzies? Answer yes or no.'; A = '(?i)^\W*yes' }
            @{ Q = 'A train leaves at 14:35 and arrives at 17:10 the same day. How many minutes is the trip? Answer with just the number.'; A = '\b155\b' }
            @{ Q = 'How many times does the letter r appear in the word strawberry? Answer with just the number.'; A = '^\D*3\D*$' }
            @{ Q = 'Sort ascending: 42, 7, 19, 3, 88. Answer as a comma-separated list only.'; A = '3,\s*7,\s*19,\s*42,\s*88' }
        )
        $tools = @(
            (New-Tool 'get_weather' 'Current weather for a city' ([ordered]@{ city = @{ type = 'string' } }))
            (New-Tool 'read_file' 'Read a text file from disk' ([ordered]@{ path = @{ type = 'string' } }))
            (New-Tool 'web_search' 'Search the web' ([ordered]@{ query = @{ type = 'string' } }))
            (New-Tool 'send_message' 'Post a message to a chat channel' ([ordered]@{ channel = @{ type = 'string' }; text = @{ type = 'string' } }))
        )
        $toolTasks = @(
            @{ Q = "What's the weather in Pune right now?"; Name = 'get_weather'; Check = { param($a) $a.city -match '(?i)pune' } }
            @{ Q = 'Show me what is in D:\notes\todo.txt'; Name = 'read_file'; Check = { param($a) $a.path -match '(?i)todo\.txt' } }
            @{ Q = 'Look up the latest llama.cpp release on the web.'; Name = 'web_search'; Check = { param($a) $a.query -match '(?i)llama' } }
            @{ Q = "Post 'build done' to the #dev channel."; Name = 'send_message'; Check = { param($a) $a.channel -match '(?i)dev' -and $a.text -match '(?i)build done' } }
        )
        if ($Model -eq 'code') { $reason = $codeQs }
        $explain = if ($Model -eq 'code') {
            'Write a Python function merge_intervals(intervals) that merges overlapping [start, end] intervals and returns them sorted. Include a short docstring. Code only.'
        } else { 'In 3 sentences, explain why reading a file in large pieces from an SSD is faster than reading it in many small pieces.' }
        $explainMax = if ($Model -eq 'code') { 320 } else { 200 }
        foreach ($arm in $order) {
            $null = Invoke-Req $arm 'Hi' 1
            $md = [Collections.Generic.List[string]]@("# Quality answers: $arm", '', "File: ``$(Split-Path $arms[$arm] -Leaf)``", '')
            $rOk = 0; $tOk = 0
            $md.Add($(if ($Model -eq 'code') { '## Code questions' } else { '## Reasoning' })); $md.Add('')
            foreach ($t in $reason) {
                $ans = ((Invoke-Chat $arm $t.Q 48 $null).choices[0].message.content ?? '').Trim()
                $ok = $ans -match $t.A; if ($ok) { $rOk++ }
                $md.Add("- $(if ($ok) {'PASS'} else {'FAIL'}): $($t.Q)"); $md.Add("  - answer: ``$($ans -replace '\s+', ' ')``")
            }
            $md.Add(''); $md.Add('## Tool calls'); $md.Add('')
            foreach ($t in $toolTasks) {
                $msg = (Invoke-Chat $arm $t.Q 160 $tools).choices[0].message
                $call = @($msg.tool_calls)[0]
                $ok = $false; $shown = ($msg.content ?? '') -replace '\s+', ' '
                if ($call) {
                    $shown = "$($call.function.name)($($call.function.arguments))"
                    try { $args0 = $call.function.arguments | ConvertFrom-Json; $ok = ($call.function.name -eq $t.Name) -and (& $t.Check $args0) } catch { $ok = $false }
                }
                if ($ok) { $tOk++ }
                $md.Add("- $(if ($ok) {'PASS'} else {'FAIL'}): $($t.Q)"); $md.Add("  - call: ``$shown``")
            }
            $md.Add(''); $md.Add('## Longer answer (read and judge)'); $md.Add(''); $md.Add("> $explain"); $md.Add('')
            $md.Add(((Invoke-Chat $arm $explain $explainMax $null).choices[0].message.content ?? '').Trim())
            Set-Content (Join-Path $resDir "quality-$arm.md") $md -Encoding utf8NoBOM
            [pscustomobject]@{ Time = (Get-Date -f 'yyyy-MM-dd HH:mm'); Arm = $arm; Reasoning = "$rOk/$($reason.Count)"; ToolCalls = "$tOk/$($toolTasks.Count)" } | Export-Csv $qcsv -Append -NoTypeInformation
            '{0,-12} reasoning {1}/{2}  tool calls {3}/{4}' -f $arm, $rOk, $reason.Count, $tOk, $toolTasks.Count
        }
    }
}
finally {
    'restoring the normal router...'
    Stop-Router
    & pwsh -NoProfile -File "$scripts\start.ps1"
    & pwsh -NoProfile -File "$scripts\warm-cache.ps1" -Restore
}
