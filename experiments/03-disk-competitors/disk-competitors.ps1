# Experiment 3: who else uses the SSD while the hard model generates?
# Samples once a second during a 96-token generation:
#   - every process's own file I/O (IO Read/Write Bytes/sec: Search, Defender, OneDrive, browsers...)
#     Note: page-fault reads (llama-server's model pages, pagefile reads) are NOT in these counters.
#   - the drive's total reads and writes, page-in reads, pagefile writes (Pages Output/sec)
#   - llama-server's working set vs private bytes (is its own memory being paged out?)
# Usage: pwsh -File disk-competitors.ps1 [-Model hard] [-Tokens 96]
param([string]$Model = 'hard', [int]$Tokens = 96)
$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'Pipopiler\scripts\config.ps1')
$id = Get-PipoModel $Model
$base = "http://$($Pipo.Host):$($Pipo.Port)"
function Invoke-Req($prompt, $n) {
    $b = @{ model = $id; prompt = $prompt; n_predict = $n; temperature = 0; cache_prompt = $false } | ConvertTo-Json
    Invoke-RestMethod "$base/completion" -Method Post -Body $b -ContentType 'application/json' -TimeoutSec 7200
}
$pf = { (Get-CimInstance Win32_PageFileUsage | Measure CurrentUsage -Sum).Sum }
"pagefile in use before: $(& $pf) MB"
$t0 = Get-Date; $null = Invoke-Req 'Hi' 1; "load+warm: $([int]((Get-Date)-$t0).TotalSeconds)s"

$job = Start-Job {
    $c = '\Process(*)\IO Read Bytes/sec', '\Process(*)\IO Write Bytes/sec',
         '\Process(llama-server*)\Working Set', '\Process(llama-server*)\Private Bytes',
         '\PhysicalDisk(_Total)\Disk Read Bytes/sec', '\PhysicalDisk(_Total)\Disk Write Bytes/sec',
         '\Memory\Pages Input/sec', '\Memory\Pages Output/sec', '\Memory\Available MBytes'
    while ($true) {
        $s = (Get-Counter $c -EA 0).CounterSamples
        $procs = @{}
        foreach ($x in $s | ? Path -match '\\io (read|write) bytes/sec$') {
            if ($x.InstanceName -in '_total', 'idle') { continue }
            $k = $x.InstanceName -replace '#\d+$', ''
            if (-not $procs[$k]) { $procs[$k] = @{ R = 0.0; W = 0.0 } }
            if ($x.Path -match 'read') { $procs[$k].R += $x.CookedValue } else { $procs[$k].W += $x.CookedValue }
        }
        $v = { param($p) ($s | ? Path -match $p | Measure CookedValue -Sum).Sum }
        [pscustomobject]@{
            T = Get-Date; Procs = (($procs.Keys | % { "$_|$($procs[$_].R)|$($procs[$_].W)" }) -join ';')   # string: job output loses nested tables
            DiskR = (& $v 'disk read bytes') / 1MB; DiskW = (& $v 'disk write bytes') / 1MB
            PageInMB = (& $v 'pages input') * 4KB / 1MB; PageOutMB = (& $v 'pages output') * 4KB / 1MB
            LlamaWS = (& $v 'llama.*working set') / 1MB; LlamaPriv = (& $v 'llama.*private bytes') / 1MB
            AvailMB = & $v 'available mbytes'
        }
    }
}
Start-Sleep 3
$ga = Get-Date; $r = Invoke-Req 'Write a detailed explanation of how a refrigerator works, step by step.' $Tokens; $gb = Get-Date
Start-Sleep 2
Stop-Job $job; $all = Receive-Job $job; Remove-Job $job -Force
$x = $all | ? { $_.T -ge $ga -and $_.T -le $gb }
foreach ($o in $x) { $h = @{}; foreach ($e in ($o.Procs -split ';')) { $p = $e -split '\|'; if ($p.Count -eq 3) { $h[$p[0]] = @{ R = [double]$p[1]; W = [double]$p[2] } } }; $o.Procs = $h }
"pagefile in use after:  $(& $pf) MB"
"gen: $($r.timings.predicted_n) tok @ $([math]::Round($r.timings.predicted_per_second,2)) tok/s, $($x.Count) samples"
$avg = { param($p) [math]::Round(($x.$p | Measure -Average).Average, 1) }
""
"Drive totals (MB/s, average over generation)"
"  disk reads            $(& $avg DiskR)"
"  disk writes           $(& $avg DiskW)"
"  page-in reads         $(& $avg PageInMB)   (model pages + pagefile reads, all processes)"
"  pagefile writes       $(& $avg PageOutMB)   (pages written out to the pagefile / mapped files)"
"  llama-server WS/priv  $(& $avg LlamaWS) / $(& $avg LlamaPriv) MB    lowest free RAM $(($x.AvailMB | Measure -Min).Minimum) MB"
""
"Top processes by own file I/O (MB/s, average; excludes page faults)"
$names = $x | % { $_.Procs.Keys } | Sort -Unique
$rows = foreach ($n in $names) {
    $rr = ($x | % { if ($_.Procs[$n]) { $_.Procs[$n].R } else { 0 } } | Measure -Average).Average / 1MB
    $ww = ($x | % { if ($_.Procs[$n]) { $_.Procs[$n].W } else { 0 } } | Measure -Average).Average / 1MB
    [pscustomobject]@{ Process = $n; ReadMBs = [math]::Round($rr, 2); WriteMBs = [math]::Round($ww, 2) }
}
$rows | Sort { $_.ReadMBs + $_.WriteMBs } -Descending | Select -First 12 | % { '  {0,-28} read {1,7}  write {2,7}' -f $_.Process, $_.ReadMBs, $_.WriteMBs }
""
"Background services"
foreach ($s in 'WSearch', 'WinDefend', 'SysMain') { $svc = Get-Service $s -EA 0; "  $s : $($svc.Status)" }
"  OneDrive running: $([bool](Get-Process OneDrive -EA 0))"
