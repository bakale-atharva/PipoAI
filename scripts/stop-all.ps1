# Stop the whole local stack: Pipopiler service first (so it doesn't restart anything),
# then the model router + embeddings servers, then the OpenClaw gateway.
# Usage: pwsh -File D:\PipoAI\scripts\stop-all.ps1
$root = Split-Path $PSScriptRoot
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'pipopiler-service' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "Pipopiler service: stopped ($($_.ProcessId))" }
& pwsh -NoProfile -File (Join-Path $root 'Pipopiler\scripts\stop.ps1')
openclaw gateway stop --force   # plain "stop" refuses while the gateway is a login item
