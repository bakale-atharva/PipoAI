# Windows Scheduled Tasks for the /brain/scheduled page (sched_sync.py). Only these two tasks, only
# these actions; times are checked before use. Output of -Action list is JSON.
param(
    [Parameter(Mandatory)][ValidateSet('list', 'enable', 'disable', 'run', 'settimes')][string]$Action,
    [ValidateSet('PipoAI brain-update', 'PipoAI Hermes learn-nightly')][string]$Task,
    [string]$Times = ''
)
$ErrorActionPreference = 'Stop'
$names = 'PipoAI brain-update', 'PipoAI Hermes learn-nightly'
function ms($d) { if (-not $d -or $d.Year -lt 2000) { $null } else { ([DateTimeOffset]$d).ToUnixTimeMilliseconds() } }
if ($Action -ne 'list' -and -not $Task) { throw '-Task is required' }
switch ($Action) {
    'list' {
        $out = foreach ($n in $names) {
            $t = Get-ScheduledTask -TaskName $n -EA SilentlyContinue
            if (-not $t) { continue }
            $i = $t | Get-ScheduledTaskInfo
            [pscustomobject]@{
                name       = $n
                enabled    = ($t.State -ne 'Disabled')
                running    = ($t.State -eq 'Running')
                times      = @($t.Triggers | Where-Object StartBoundary | ForEach-Object { ([datetime]$_.StartBoundary).ToString('HH:mm') })
                nextRun    = ms $i.NextRunTime
                lastRun    = ms $i.LastRunTime
                lastResult = $i.LastTaskResult
            }
        }
        ConvertTo-Json -InputObject @($out) -Depth 4 -Compress
    }
    'enable'  { Enable-ScheduledTask -TaskName $Task | Out-Null; 'ok' }
    'disable' { Disable-ScheduledTask -TaskName $Task | Out-Null; 'ok' }
    'run'     { Start-ScheduledTask -TaskName $Task; 'ok' }
    'settimes' {
        if ($Times -notmatch '^([01]\d|2[0-3]):[0-5]\d(,([01]\d|2[0-3]):[0-5]\d){0,7}$') { throw 'times must be HH:MM, comma separated, 1-8 of them' }
        $trig = $Times.Split(',') | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
        Set-ScheduledTask -TaskName $Task -Trigger $trig | Out-Null; 'ok'
    }
}
