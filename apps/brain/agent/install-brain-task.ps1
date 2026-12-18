# Registers (or removes) "PipoAI brain-update": the daytime incremental update of the brain's
# memory graph on the fast model (slot 1), every 4 hours: 07:00, 11:00, 15:00, 19:00, 23:00.
# The 03:00 full rebuild on the hard model is part of the Hermes learn-nightly task instead.
# Usage: pwsh -File install-brain-task.ps1 [-Remove]
# Current user, only when logged on (no stored password, no UAC). A missed run is not made up
# (the next one covers it). brain-build.ps1 skips the run while the hard or code model is loaded.
param([switch]$Remove)
$ErrorActionPreference = 'Stop'
$name = 'PipoAI brain-update'
if ($Remove) { Unregister-ScheduledTask -TaskName $name -Confirm:$false -EA 0; "removed '$name'"; return }

$script = Join-Path $PSScriptRoot 'brain-build.ps1'
$pwsh   = (Get-Command pwsh).Source
$action = New-ScheduledTaskAction -Execute $pwsh `
    -Argument "-NoProfile -WindowStyle Hidden -File `"$script`" -Tier nemotron -FallbackTier fast" -WorkingDirectory $PSScriptRoot
$triggers = '07:00', '11:00', '15:00', '19:00', '23:00' | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
$settings = New-ScheduledTaskSettingsSet -DontStopOnIdleEnd -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Action $action -Trigger $triggers -Settings $settings `
    -Principal $principal -Description 'Incremental update of the PipoAI brain memory graph on the fast model (D:\PipoAI\apps\brain).' -Force | Out-Null
"registered '$name': daily at 07:00, 11:00, 15:00, 19:00, 23:00; next run $((Get-ScheduledTaskInfo -TaskName $name).NextRunTime)"
