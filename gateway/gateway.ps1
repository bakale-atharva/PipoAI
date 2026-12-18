# Start or stop PipoAI's local free-API LiteLLM gateway on 127.0.0.1:4000/v1.
# Usage: pwsh -File gateway\gateway.ps1 [-Stop] [-Foreground] [-TimeoutSec 60] [-Config PATH]
# Also starts gateway/local_gate.py on :8083 for the "sched" model group (scheduled OpenClaw jobs),
# and gateway/remote_door.py on :4100 for per-device remote access (CORE-139).
param([switch]$Stop, [switch]$Foreground, [int]$TimeoutSec = 60, [string]$Config = '')
$ErrorActionPreference = 'Stop'

$gwDir   = $PSScriptRoot
$repo    = Split-Path $gwDir
$logsDir = Join-Path $gwDir 'logs'
$pidFile = Join-Path $logsDir 'gateway.pid'
$gwHost  = '127.0.0.1'
$gwPort  = 4000
$base    = "http://${gwHost}:${gwPort}"
$gatePort = 8083
$gateLog  = Join-Path $logsDir 'local-gate.out.log'
$doorPort = 4100
$doorLog  = Join-Path $logsDir 'remote-door.out.log'

function Stop-Gateway {
    $ids = @()
    if (Test-Path $pidFile) {
        $raw = (Get-Content $pidFile -EA 0 | Select-Object -First 1)
        if ($raw -match '^\d+$') { $ids += [int]$raw }
    }
    $listening = try {
        Get-NetTCPConnection -LocalAddress $gwHost -LocalPort $gwPort -State Listen -EA 0 |
            Select-Object -ExpandProperty OwningProcess
    } catch { @() }
    $ids += @($listening)
    $ids += @(Get-CimInstance Win32_Process -EA 0 | Where-Object { $_.CommandLine -match '--port\s+4000' -and $_.Name -match 'litellm|python' } | Select-Object -ExpandProperty ProcessId)
    $ids = @($ids | Where-Object { $_ } | Select-Object -Unique)
    foreach ($id in $ids) {
        Stop-Process -Id $id -Force -EA 0
        Write-Host "gateway: stopped $id"
    }
    $gate = Get-NetTCPConnection -LocalAddress $gwHost -LocalPort $gatePort -State Listen -EA 0 | Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($id in @($gate)) { if ($id) { Stop-Process -Id $id -Force -EA 0; Write-Host "gateway: stopped local gate $id" } }
    $door = Get-NetTCPConnection -LocalAddress $gwHost -LocalPort $doorPort -State Listen -EA 0 | Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($id in @($door)) { if ($id) { Stop-Process -Id $id -Force -EA 0; Write-Host "gateway: stopped remote door $id" } }
    Remove-Item $pidFile -EA 0
    if (-not $ids) { Write-Host 'gateway: not running' }
}

if ($Stop) { Stop-Gateway; exit 0 }

New-Item -ItemType Directory -Force $logsDir | Out-Null

# Load keys from .env.local without printing any secret values.
. (Join-Path $repo 'scripts\env.ps1')
$vars = try { Read-PipoEnv } catch { @{} }
foreach ($k in 'FREELLM_API_KEY', 'FREELLM_API_URL', 'OPENROUTER_API_KEY', 'GROQ_API_KEY', 'GEMINI_API_KEY', 'NVIDIA_API_KEY') {
    $val = $vars[$k]
    if ($val) { Set-Item "env:$k" $val } else { Remove-Item "env:$k" -EA 0 }
}
# Support alternate names if someone wrote FREELLMAPI_* instead of FREELLM_*
if (-not $env:FREELLM_API_KEY -and $vars['FREELLMAPI_API_KEY']) { $env:FREELLM_API_KEY = $vars['FREELLMAPI_API_KEY'] }
if (-not $env:FREELLM_API_URL -and $vars['FREELLMAPI_BASE_URL']) { $env:FREELLM_API_URL = $vars['FREELLMAPI_BASE_URL'] }
if ($env:FREELLM_API_KEY -and -not $env:FREELLM_API_URL) {
    $env:FREELLM_API_URL = 'http://127.0.0.1:3001/v1'
}
if ($env:FREELLM_API_URL -and $env:FREELLM_API_URL -notmatch '/v1/?$') {
    $env:FREELLM_API_URL = $env:FREELLM_API_URL.TrimEnd('/') + '/v1'
}

# Local loopback-only master key: GATEWAY_MASTER_KEY in .env.local, or ~/.pipoai-brain/gateway.key.
$keyFile = Join-Path $env:USERPROFILE '.pipoai-brain\gateway.key'
$masterKey = $vars['GATEWAY_MASTER_KEY']
if (-not $masterKey) {
    if (Test-Path $keyFile) {
        $masterKey = (Get-Content $keyFile -Raw).Trim()
    }
    if (-not $masterKey) {
        New-Item -ItemType Directory -Force (Split-Path $keyFile) | Out-Null
        $bytes = New-Object byte[] 24
        [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $masterKey = 'sk-pipo-gw-' + ([Convert]::ToHexString($bytes)).ToLowerInvariant()
        Set-Content -Path $keyFile -Value $masterKey -NoNewline -Encoding utf8NoBOM
    }
}
$env:GATEWAY_MASTER_KEY = $masterKey
$env:LITELLM_LOCAL_MODEL_COST_MAP = 'True'

# Local gate for the "sched" group (local_gate.py): stdlib-only, loopback, hidden.
$venvPyGate = Join-Path $gwDir '.venv\Scripts\python.exe'
if (-not (Get-NetTCPConnection -LocalAddress $gwHost -LocalPort $gatePort -State Listen -EA 0) -and (Test-Path $venvPyGate)) {
    # via cmd.exe like LiteLLM below: Start-Process -Redirect* would make the gate inherit this script's
    # stdout, and anything reading this script's output would then wait until the gate exits
    # cmd /c strips a leading quote, so quote paths only when they contain spaces (as for LiteLLM below)
    $qq = { param($s) if ($s -match '[\s"]') { '"' + ($s -replace '"', '\"') + '"' } else { $s } }
    $decideArg = if ($vars['PIPO_DECIDE_LOCAL'] -eq '1') { ' --decide' } else { '' }
    $gateCmd = (& $qq $venvPyGate) + ' ' + (& $qq (Join-Path $gwDir 'local_gate.py')) + " --port $gatePort$decideArg > `"$gateLog`" 2>&1"
    Start-Process -FilePath 'cmd.exe' -ArgumentList @('/c', $gateCmd) -WorkingDirectory $gwDir -WindowStyle Hidden | Out-Null
    Write-Host "gateway: local gate starting on ${gwHost}:${gatePort}$decideArg"
}

function Start-Door {
    $venvPyDoor = Join-Path $gwDir '.venv\Scripts\python.exe'
    if (-not (Get-NetTCPConnection -LocalAddress $gwHost -LocalPort $doorPort -State Listen -EA 0) -and (Test-Path $venvPyDoor)) {
        $qq = { param($s) if ($s -match '[\s"]') { '"' + ($s -replace '"', '\"') + '"' } else { $s } }
        $doorCmd = (& $qq $venvPyDoor) + ' ' + (& $qq (Join-Path $gwDir 'remote_door.py')) + " serve --port $doorPort > `"$doorLog`" 2>&1"
        Start-Process -FilePath 'cmd.exe' -ArgumentList @('/c', $doorCmd) -WorkingDirectory $gwDir -WindowStyle Hidden | Out-Null
        Write-Host "gateway: remote door starting on ${gwHost}:${doorPort}"
    }
}

# Already healthy?
$up = try {
    $null = Invoke-RestMethod "$base/v1/models" -Headers @{ Authorization = "Bearer $masterKey" } -TimeoutSec 2
    $true
} catch { $false }
if ($up) {
    Start-Door
    Write-Host "gateway: already running at $base/v1"
    exit 0
}

$venvPy   = Join-Path $gwDir '.venv\Scripts\python.exe'
$litellm  = Join-Path $gwDir '.venv\Scripts\litellm.exe'
if (-not (Test-Path $venvPy) -or -not (Test-Path $litellm)) {
    throw "gateway venv missing; run: uv sync --project `"$gwDir`""
}

$runtimeCfg = if ($Config) {
    (Resolve-Path $Config).Path
} else {
    $dst = Join-Path $logsDir 'litellm.runtime.yaml'
    & $venvPy (Join-Path $gwDir 'prepare_config.py') --src (Join-Path $gwDir 'litellm.config.yaml') --dst $dst | Out-Host
    if ($LASTEXITCODE -eq 2) {
        Write-Host 'gateway: no free-API keys set in .env.local; skipped'
        exit 0
    }
    if ($LASTEXITCODE -ne 0) { throw "prepare_config.py failed ($LASTEXITCODE)" }
    $dst
}

$argv = @('--config', $runtimeCfg, '--host', $gwHost, '--port', "$gwPort")
if ($Foreground) {
    & $litellm @argv
    exit $LASTEXITCODE
}

$stamp = '{0:yyyyMMdd-HHmmss}' -f (Get-Date)
$log = Join-Path $logsDir "gateway-$stamp.log"

# Launch detached and hidden while inheriting this process's environment (API keys stay in memory only).
$q = { param($s) if ($s -match '[\s"]') { '"' + ($s -replace '"', '\"') + '"' } else { $s } }
$cmdline = (& $q $litellm) + ' ' + (($argv | ForEach-Object { & $q "$_" }) -join ' ') + " > `"$log`" 2>&1"
$starter = Start-Process -FilePath 'cmd.exe' -ArgumentList @('/c', $cmdline) -WorkingDirectory $gwDir -WindowStyle Hidden -PassThru
if (-not $starter) { throw 'gateway process launch failed' }

$sw = [Diagnostics.Stopwatch]::StartNew()
$procId = $null
while ($sw.Elapsed.TotalSeconds -lt $TimeoutSec) {
    if (-not $procId) {
        $conn = Get-NetTCPConnection -LocalAddress $gwHost -LocalPort $gwPort -State Listen -EA 0 | Select-Object -First 1
        if ($conn) { $procId = $conn.OwningProcess }
    }
    try {
        $models = Invoke-RestMethod "$base/v1/models" -Headers @{ Authorization = "Bearer $masterKey" } -TimeoutSec 2
        if ($models.data) {
            if ($procId) { Set-Content $pidFile $procId -Encoding utf8NoBOM }
            $names = @($models.data | ForEach-Object id) -join ', '
            Write-Host ("gateway: ready at {0}/v1 (pid {1}, {2:N1}s): {3}" -f $base, $procId, $sw.Elapsed.TotalSeconds, $names)
            Start-Door
            exit 0
        }
    } catch {}
    Start-Sleep -Milliseconds 500
}
Get-Content $log -Tail 30 -EA 0
throw "gateway not healthy on $base after $TimeoutSec s (see $log)"
