# Install/remove the free-API gateway's login item (Startup folder, like Pipopiler and the gateways).
# max's default model (gateway/nemotron) goes through this gateway, so it has to be up after every
# reboot, not only when start-all.ps1 runs. gateway.ps1 exits quietly if no free-API keys are set.
# Usage: pwsh -File gateway\install-autostart.ps1 [-Remove]
param([switch]$Remove)
$startup = [Environment]::GetFolderPath('Startup')
$cmd = Join-Path $startup 'PipoAI Gateway.cmd'
if ($Remove) { Remove-Item $cmd -EA 0; Write-Host "removed $cmd"; exit 0 }
$launcher = Join-Path $PSScriptRoot 'gateway.ps1'
$pwsh = (Get-Command pwsh).Source
@"
@echo off
rem PipoAI free-API gateway: LiteLLM on 127.0.0.1:4000 (keys come from .env.local)
start "" /min "$pwsh" -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "$launcher" -TimeoutSec 180
"@ | Set-Content -Encoding ascii $cmd
Write-Host "installed $cmd"
