# Install/remove the Pipopiler login item (Startup folder, same mechanism the
# OpenClaw gateway uses). Usage: pwsh -File install-autostart.ps1 [-Remove]
param([switch]$Remove)
$startup = [Environment]::GetFolderPath('Startup')
$cmd = Join-Path $startup 'Pipopiler.cmd'
if ($Remove) { Remove-Item $cmd -EA 0; Write-Host "removed $cmd"; exit 0 }
$svc = Join-Path $PSScriptRoot 'pipopiler-service.ps1'
$pwsh = (Get-Command pwsh).Source
@"
@echo off
rem Pipopiler: LM Studio embeddings + SSD-streamed llama-server + prompt-cache restore
start "" /min "$pwsh" -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "$svc"
"@ | Set-Content -Encoding ascii $cmd
Write-Host "installed $cmd"
