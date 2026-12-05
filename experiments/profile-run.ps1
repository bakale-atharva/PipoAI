# Profile one model: a 2.7k-token prompt pass, then 96 generated tokens, sampling once a second:
# CPU (total, per core, llama-server), page faults, SSD reads/busy/queue, GPU and free RAM.
# Usage: pwsh -File profile-run.ps1 [-Model hard|code|fast] [-Out <csv>]   (the per-second samples go to -Out)
# max can't reply while it runs; ask for the fast model afterwards to load it back.
param([string]$Model = 'hard', [string]$Out = '')
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path $PSScriptRoot) 'Pipopiler\scripts\config.ps1')
if (-not $Out) { $Out = Join-Path $Pipo.LogsDir "profile-$Model.csv" }
$id = Get-PipoModel $Model
$base = "http://$($Pipo.Host):$($Pipo.Port)"
function Invoke-Req($prompt, $n) {
    $b = @{ model = $id; prompt = $prompt; n_predict = $n; temperature = 0; cache_prompt = $false } | ConvertTo-Json
    Invoke-RestMethod "$base/completion" -Method Post -Body $b -ContentType 'application/json' -TimeoutSec 7200
}
# load the model first (not profiled)
$t0 = Get-Date; $null = Invoke-Req 'Hi' 1; "load+warm: $([int]((Get-Date)-$t0).TotalSeconds)s"

$sampler = Start-Job {
    $c = '\Processor(_Total)\% Processor Time', '\Processor(*)\% Processor Time', '\Process(llama-server*)\% Processor Time',
         '\Memory\Page Reads/sec', '\Memory\Pages Input/sec', '\Memory\Available MBytes',
         '\PhysicalDisk(_Total)\Disk Read Bytes/sec', '\PhysicalDisk(_Total)\% Idle Time', '\PhysicalDisk(_Total)\Avg. Disk Read Queue Length'
    while ($true) {
        $s = (Get-Counter $c -EA 0).CounterSamples
        $g = (nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits | Select -First 1)
        $cores = $s | ? { $_.Path -match 'processor\((\d+)\)' } | % { [math]::Round($_.CookedValue) }
        [pscustomobject]@{
            T = Get-Date; CpuTot = [math]::Round(($s | ? Path -match 'processor\(_total\)').CookedValue, 1)
            Cores = ($cores -join ',')
            LlamaCpu = [math]::Round((($s | ? Path -match 'process\(llama' | Measure CookedValue -Sum).Sum) / 8, 1)
            PageReads = [math]::Round(($s | ? Path -match 'page reads').CookedValue)
            PagesIn = [math]::Round(($s | ? Path -match 'pages input').CookedValue)
            AvailMB = ($s | ? Path -match 'available').CookedValue
            DiskMBs = [math]::Round(($s | ? Path -match 'read bytes').CookedValue / 1MB, 1)
            DiskBusy = [math]::Round(100 - ($s | ? Path -match 'idle time').CookedValue, 1)
            DiskQ = [math]::Round(($s | ? Path -match 'queue').CookedValue, 2)
            Gpu = [int]$g
        }
    }
}
Start-Sleep 3
$words = 1540; $sb = [Text.StringBuilder]::new(); $i = 0
while (($sb.ToString() -split ' ').Count -lt $words) { $i++; [void]$sb.Append("Record $i notes that sensor $($i*7 % 97) reported value $($i*13 % 1009) at hour $($i % 24) on day $($i % 31). ") }
$pa = Get-Date; $ra = Invoke-Req "Below is a log. Summarise it.`n`n$sb`n`nSummary:" 1; $pb = Get-Date
Start-Sleep 2
$ga = Get-Date; $rb = Invoke-Req 'Write a detailed explanation of how a refrigerator works, step by step.' 96; $gb = Get-Date
Start-Sleep 2
Stop-Job $sampler; $s = Receive-Job $sampler; Remove-Job $sampler -Force
$s | Export-Csv $Out -NoTypeInformation
function Summ($name, $a, $b) {
    $x = $s | ? { $_.T -ge $a -and $_.T -le $b }
    $avg = { param($p) [math]::Round(($x.$p | Measure -Average).Average, 1) }
    $coreAvg = 0..7 | % { $k = $_; [math]::Round(($x | % { [double](($_.Cores -split ',')[$k]) } | Measure -Average).Average) }
    [pscustomobject]@{ Phase = $name; Samples = $x.Count; CpuTot = & $avg CpuTot; LlamaCpu = & $avg LlamaCpu; PerCore = ($coreAvg -join ' ')
        PageReadsS = & $avg PageReads; PagesInS = & $avg PagesIn; DiskMBs = & $avg DiskMBs; DiskBusy = & $avg DiskBusy; DiskQ = & $avg DiskQ; Gpu = & $avg Gpu; MinAvailMB = ($x.AvailMB | Measure -Min).Minimum }
}
"prompt: $($ra.timings.prompt_n) tok @ $([math]::Round($ra.timings.prompt_per_second,1)) tok/s"
"gen:    $($rb.timings.predicted_n) tok @ $([math]::Round($rb.timings.predicted_per_second,2)) tok/s"
Summ 'prompt' $pa $pb | Format-List
Summ 'generate' $ga $gb | Format-List
