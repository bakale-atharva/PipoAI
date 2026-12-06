# Registers (or removes) the Windows Scheduled Task that runs Hermes's nightly learning pass.
# Usage: pwsh -File install-learn-task.ps1 [-At 03:00] [-Remove]
# Runs as the current user, only when logged on (no stored password, no UAC). If the laptop
# was asleep or off at that time, it runs at the next chance (StartWhenAvailable), and it
# wakes the machine if it's plugged in. learn-nightly.ps1 waits for Pipopiler to be idle
# and always reloads the fast model afterwards. 6 h limit: learning (~30 min) plus the brain's
# full rebuild on the hard model (apps\brain\agent\brain-build.ps1, its own 4 h budget).
param([string]$At = '03:00', [switch]$Remove)
$ErrorActionPreference = 'Stop'
$name = 'PipoAI Hermes learn-nightly'
if ($Remove) { Unregister-ScheduledTask -TaskName $name -Confirm:$false -EA 0; "removed '$name'"; return }

$script = Join-Path $PSScriptRoot 'learn-nightly.ps1'
$pwsh   = (Get-Command pwsh).Source
$action = New-ScheduledTaskAction -Execute $pwsh `
    -Argument "-NoProfile -WindowStyle Hidden -File `"$script`"" -WorkingDirectory $PSScriptRoot
$trigger  = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -DontStopOnIdleEnd `
    -AllowStartIfOnBatteries:$false -ExecutionTimeLimit (New-TimeSpan -Hours 6) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Description 'Hermes studies max''s transcripts on the hard tier and proposes skills (D:\PipoAI\agents\hermes).' -Force | Out-Null
$t = Get-ScheduledTask -TaskName $name
"registered '$name': daily at $At, next run $((Get-ScheduledTaskInfo -TaskName $name).NextRunTime)"
