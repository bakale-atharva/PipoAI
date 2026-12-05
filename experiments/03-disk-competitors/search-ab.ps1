# Experiment 3 A/B: hard-model speed with Windows Search running vs paused.
# Run it once per condition with a label; each run reloads the hard model cold (by loading the
# fast model in between), then does a 2.7k-token prompt pass and 96 generated tokens.
# Usage: pwsh -File search-ab.ps1 -Label search-on [-Runs 3]     (pause Search, then -Label search-off)
param([Parameter(Mandatory)][string]$Label, [int]$Runs = 3)
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'Pipopiler\scripts\config.ps1')
$hard = Get-PipoModel hard; $fast = Get-PipoModel fast
$base = "http://$($Pipo.Host):$($Pipo.Port)"
$csv = Join-Path $Pipo.LogsDir 'search-ab.csv'
function Invoke-Req($model, $prompt, $n) {
    $b = @{ model = $model; prompt = $prompt; n_predict = $n; temperature = 0; cache_prompt = $false } | ConvertTo-Json
    Invoke-RestMethod "$base/completion" -Method Post -Body $b -ContentType 'application/json' -TimeoutSec 7200
}
$words = 1540; $sb = [Text.StringBuilder]::new(); $i = 0
while (($sb.ToString() -split ' ').Count -lt $words) { $i++; [void]$sb.Append("Record $i notes that sensor $($i*7 % 97) reported value $($i*13 % 1009) at hour $($i % 24) on day $($i % 31). ") }
$longPrompt = "Below is a log. Summarise it.`n`n$sb`n`nSummary:"
"$Label : Windows Search is $((Get-Service WSearch).Status)"
$rows = @()
for ($run = 1; $run -le $Runs; $run++) {
    $null = Invoke-Req $fast 'Hi' 1            # unload the hard model so every run starts cold
    $null = Invoke-Req $hard 'Hi' 1
    $pa = Invoke-Req $hard $longPrompt 1
    $job = Start-Job {
        while ($true) {
            $s = (Get-Counter '\PhysicalDisk(_Total)\Disk Read Bytes/sec', '\Process(searchindexer*)\IO Read Bytes/sec', '\Memory\Available MBytes' -EA 0).CounterSamples
            [pscustomobject]@{
                DiskMBs = (($s | ? Path -match 'physicaldisk').CookedValue) / 1MB
                IdxMBs  = (($s | ? Path -match 'searchindexer' | Measure CookedValue -Sum).Sum) / 1MB
                AvailMB = ($s | ? Path -match 'available').CookedValue
            }
        }
    }
    Start-Sleep 2
    $ga = Invoke-Req $hard 'Write a detailed explanation of how a refrigerator works, step by step.' 96
    Stop-Job $job; $s = Receive-Job $job; Remove-Job $job -Force
    $row = [pscustomobject]@{
        Time = (Get-Date -f 'yyyy-MM-dd HH:mm'); Label = $Label; Run = $run
        PromptTokS = [math]::Round($pa.timings.prompt_per_second, 1)
        GenTokS = [math]::Round($ga.timings.predicted_per_second, 2)
        DiskMBperTok = [math]::Round((($s.DiskMBs | Measure -Average).Average) / [math]::Max($ga.timings.predicted_per_second, 0.01), 0)
        IndexerMBs = [math]::Round(($s.IdxMBs | Measure -Average).Average, 1)
        MinAvailMB = [int](($s.AvailMB | Measure -Minimum).Minimum)
    }
    $row | Export-Csv $csv -Append -NoTypeInformation
    $rows += $row
    '{0} r{1}  prompt {2,5} tok/s  gen {3,5} tok/s  {4,4} MB/tok  indexer {5,5} MB/s  min free {6,4} MB' -f $Label, $run, $row.PromptTokS, $row.GenTokS, $row.DiskMBperTok, $row.IndexerMBs, $row.MinAvailMB
}
$m = $rows.GenTokS | Measure -Average -Minimum -Maximum
'{0}: gen {1} tok/s ({2}-{3})' -f $Label, [math]::Round($m.Average, 2), $m.Minimum, $m.Maximum
$null = Invoke-Req $fast 'Hi' 1   # leave the fast model loaded for max
