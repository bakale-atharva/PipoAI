# Stop the llama-server started by start.ps1.
. "$PSScriptRoot\config.ps1"
$pidFile = Join-Path $Pipo.LogsDir 'server.pid'
$ids = @()
if (Test-Path $pidFile) { $ids += [int](Get-Content $pidFile) }
# any llama-server from Pipopiler's bin folder (official or -preread build)
$ids += (Get-Process llama-server -EA 0 | ? { $_.Path -like "$($Pipo.BinDir)\*" }).Id
$ids = $ids | ? { $_ } | Select -Unique
foreach ($id in $ids) { Stop-Process -Id $id -Force -EA 0; Write-Host "stopped $id" }
Remove-Item $pidFile -EA 0
if (-not $ids) { Write-Host 'not running' }
