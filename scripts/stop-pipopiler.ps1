# Stop Pipopiler: its service first (so it doesn't restart anything), then the model router and
# embeddings servers. max and Hermes can't answer until it is started again.
# stop-all.ps1 and the Brain's Settings page both use this.
# Usage: pwsh -File D:\PipoAI\scripts\stop-pipopiler.ps1
$root = Split-Path $PSScriptRoot
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'pipopiler-service' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "Pipopiler service: stopped ($($_.ProcessId))" }
& pwsh -NoProfile -File (Join-Path $root 'Pipopiler\scripts\stop.ps1')
