# Start the whole local stack: Pipopiler service (it starts the embeddings server and the
# model router, then restores the prompt cache) and the OpenClaw gateway.
# Usage: pwsh -File D:\PipoAI\scripts\start-all.ps1
$root = Split-Path $PSScriptRoot
$svc = Join-Path $root 'Pipopiler\scripts\pipopiler-service.ps1'

if (Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'pipopiler-service' }) {
    Write-Host 'Pipopiler service: already running'
    # make sure the default model is loaded with a warm prompt cache before the gateway's first message
    & pwsh -NoProfile -File (Join-Path $root 'Pipopiler\scripts\preload.ps1')
} else {
    $pwsh = (Get-Command pwsh).Source
    $cmd = "`"$pwsh`" -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$svc`""
    $r = Invoke-CimMethod Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd }   # detached
    Write-Host "Pipopiler service: started (pid $($r.ProcessId)); the fast model takes ~1 min to load"
}
openclaw gateway start
