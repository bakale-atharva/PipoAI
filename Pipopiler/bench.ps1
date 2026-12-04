# Benchmark the running llama-server: prompt eval + generation speed, plus SSD reads, RAM and VRAM.
# Usage: pwsh -File bench.ps1 [-Model fast|hard|code|<id>] [-PromptTokens 2000] [-GenTokens 128] [-Label "..."]
# Asking for a model that isn't loaded makes the router load it first (not counted in the speeds,
# but included in WallS).
param([string]$Model = '', [int]$PromptTokens = 2000, [int]$GenTokens = 128, [string]$Label = '')
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"
$id = Get-PipoModel $Model
$base = "http://$($Pipo.Host):$($Pipo.Port)"

# ~1.3 tokens per word for this filler; vary numbers so nothing collapses into repeats.
$words = [int]($PromptTokens / 1.3)
$sb = [Text.StringBuilder]::new()
$i = 0
while (($sb.ToString() -split ' ').Count -lt $words) {
    $i++; [void]$sb.Append("Record $i notes that sensor $($i*7 % 97) reported value $($i*13 % 1009) at hour $($i % 24) on day $($i % 31). ")
}
$prompt = "Below is a log. Summarise the main trends in five bullet points.`n`n$sb`n`nSummary:"

# Sample disk / RAM / VRAM in the background while the request runs.
$sampler = Start-Job {
    while ($true) {
        $d = (Get-Counter '\PhysicalDisk(_Total)\Disk Read Bytes/sec' -EA 0).CounterSamples.CookedValue
        $r = (Get-Counter '\Memory\Available MBytes' -EA 0).CounterSamples.CookedValue
        $v = [int]((nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits) | Select -First 1)
        [pscustomobject]@{ DiskMBs = [math]::Round($d/1MB,1); AvailMB = $r; VramMB = $v }
        Start-Sleep 1
    }
}
$body = @{ model = $id; prompt = $prompt; n_predict = $GenTokens; temperature = 0; cache_prompt = $false } | ConvertTo-Json
$sw = [Diagnostics.Stopwatch]::StartNew()
$res = Invoke-RestMethod "$base/completion" -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 7200
$sw.Stop()
Stop-Job $sampler; $s = Receive-Job $sampler; Remove-Job $sampler -Force

$t = $res.timings
$row = [pscustomobject]@{
    Time        = (Get-Date -f 'yyyy-MM-dd HH:mm')
    Model       = $id
    Label       = $Label
    PromptTok   = $t.prompt_n
    PromptTokS  = [math]::Round($t.prompt_per_second, 1)
    GenTok      = $t.predicted_n
    GenTokS     = [math]::Round($t.predicted_per_second, 2)
    WallS       = [math]::Round($sw.Elapsed.TotalSeconds, 1)
    PeakDiskMBs = ($s.DiskMBs | Measure -Max).Maximum
    AvgDiskMBs  = [math]::Round(($s.DiskMBs | Measure -Average).Average, 1)
    MinAvailMB  = ($s.AvailMB | Measure -Min).Minimum
    PeakVramMB  = ($s.VramMB | Measure -Max).Maximum
}
$row | Format-List
$csv = Join-Path $Pipo.LogsDir 'bench.csv'
$row | Export-Csv $csv -Append -NoTypeInformation -Force   # -Force: older rows lack the Model column
