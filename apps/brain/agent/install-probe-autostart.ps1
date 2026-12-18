# Install/remove the Brain probe's login item (Startup folder, like Pipopiler and the gateways).
# The probe is how the Brain site reaches this laptop, including the Settings page's buttons, so it
# should run from login, not only when start-all.ps1 runs. It idles until a Brain page is open.
# If the network isn't up yet at login, the probe retries on its own.
# Usage: pwsh -File install-probe-autostart.ps1 [-Remove]
param([switch]$Remove)
$startup = [Environment]::GetFolderPath('Startup')
$cmd = Join-Path $startup 'PipoAI Brain probe.cmd'
if ($Remove) { Remove-Item $cmd -EA 0; Write-Host "removed $cmd"; exit 0 }
$launcher = Join-Path $PSScriptRoot 'pipo-probe.ps1'
$pwsh = (Get-Command pwsh).Source
@"
@echo off
rem PipoAI Brain probe: links this laptop to the Brain site (keys come from .env.local)
start "" /min "$pwsh" -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "$launcher"
"@ | Set-Content -Encoding ascii $cmd
Write-Host "installed $cmd"
