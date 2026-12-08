# Build or update the brain's memory graph with Graphify, on Pipopiler's local models or
# NVIDIA Nemotron via the local loopback LiteLLM gateway (127.0.0.1:4000).
# Usage: pwsh -File brain-build.ps1 [-Tier fast|hard|nemotron] [-FallbackTier fast|hard] [-Full] [-BudgetMin N] [-Force]
#   -Tier fast      (default) Qwen3.5-4B on slot 1 (Hermes's slot): max's slot 0 cache is untouched.
#                   Skipped while the hard or code model is loaded, so it never swaps max's model out.
#   -Tier hard      Qwen3.6-35B on its only slot.
#   -Tier nemotron  NVIDIA hosted Nemotron via slot_proxy.py --upstream gateway (127.0.0.1:4000);
#                   only redacted vault notes leave the laptop. Falls back to -FallbackTier (default
#                   hard when -Full, else fast) if NVIDIA_API_KEY, gateway, or quota fails.
#   -Full           re-extract every file (--force). Without it, Graphify's manifest re-extracts only
#                   files that changed since the last build.
#   -BudgetMin      time limit; on timeout or failure the previous graph is restored.
#   -Force          run the fast tier even if a bigger model is loaded (it will swap models).
# Steps: build the redacted vault -> start the slot proxy (127.0.0.1:8082) -> lock Graphify to that
# proxy (cloud keys cleared, refuses any non-loopback base URL) -> graphify extract -> report.
# Output: ~\.pipoai-brain\graphify-out\graph.json, reports in ~\.pipoai-brain\reports.
param(
    [ValidateSet('fast', 'hard', 'nemotron')][string]$Tier = 'fast',
    # 'none': a failed Nemotron build just fails (keeps the previous graph), no local rebuild
    [ValidateSet('', 'fast', 'hard', 'none')][string]$FallbackTier = '',
    [switch]$Full,
    [int]$BudgetMin = 0,
    [switch]$Force
)
$ErrorActionPreference = 'Stop'
$repo  = Split-Path (Split-Path (Split-Path $PSScriptRoot))          # D:\PipoAI
. (Join-Path $repo 'Pipopiler\scripts\config.ps1')
. (Join-Path $repo 'scripts\env.ps1')
$brain = Join-Path $env:USERPROFILE '.pipoai-brain'
$vault = Join-Path $brain 'vault'
$out   = Join-Path $brain 'graphify-out'
$graph = Join-Path $out 'graph.json'
$reports = Join-Path $brain 'reports'
New-Item -ItemType Directory -Force $brain, $reports | Out-Null
$stamp  = Get-Date -Format 'yyyyMMdd-HHmm'
$report = Join-Path $reports "$stamp-$Tier.md"
function Write-Report($m) { $line = "{0:HH:mm:ss}  {1}" -f (Get-Date), $m; Write-Host $line; Add-Content $report $line }

$envVars = try { Read-PipoEnv } catch { @{} }

# Nemotron preflight: verify NVIDIA_API_KEY + local gateway availability before starting; else fall back.
if ($Tier -eq 'nemotron') {
    $fb = if ($FallbackTier) { $FallbackTier } elseif ($Full) { 'hard' } else { 'fast' }
    $hasNvidia = [bool]($env:NVIDIA_API_KEY -or $envVars['NVIDIA_API_KEY'])
    $gwModels = $null
    if ($hasNvidia) {
        $keyFile = Join-Path $brain 'gateway.key'
        $gk = if ($env:GATEWAY_MASTER_KEY) { $env:GATEWAY_MASTER_KEY } elseif ($envVars['GATEWAY_MASTER_KEY']) { $envVars['GATEWAY_MASTER_KEY'] } elseif (Test-Path $keyFile) { (Get-Content $keyFile -Raw).Trim() } else { '' }
        $hdrs = if ($gk) { @{ Authorization = "Bearer $gk" } } else { @{} }
        $gwModels = try { (Invoke-RestMethod 'http://127.0.0.1:4000/v1/models' -Headers $hdrs -TimeoutSec 3).data.id } catch { $null }
    }
    if (-not $hasNvidia -or -not ($gwModels -contains 'nemotron')) {
        $why = if (-not $hasNvidia) { 'NVIDIA_API_KEY is unset' } else { 'gateway 127.0.0.1:4000 nemotron model unavailable' }
        if ($fb -eq 'none') { Write-Report "nemotron unavailable ($why); no fallback (-FallbackTier none)"; exit 1 }
        Write-Report "nemotron unavailable ($why); falling back to local -Tier $fb"
        $fbArgs = @('-NoProfile', '-File', $PSCommandPath, '-Tier', $fb)
        if ($Full) { $fbArgs += '-Full' }
        if ($BudgetMin) { $fbArgs += @('-BudgetMin', "$BudgetMin") }
        if ($Force) { $fbArgs += '-Force' }
        & pwsh @fbArgs
        exit $LASTEXITCODE
    }
}

$isNemotron = ($Tier -eq 'nemotron')
$model = if ($isNemotron) { 'nemotron' } else { Get-PipoModel $Tier }
$slot  = if ($Tier -eq 'fast') { 1 } else { 0 }
$upstream = if ($isNemotron) { 'gateway' } else { 'pipopiler' }
$expectedUpstream = if ($isNemotron) { '127.0.0.1:4000' } else { '127.0.0.1:8080' }
if (-not $BudgetMin) { $BudgetMin = if ($Tier -eq 'hard') { 240 } else { 60 } }
# per-chunk input cap: Nemotron has large context; fast slot 1 shares 64k with max (~44k), hard has 64k alone
# Nemotron at 48k: one 142 KB call that silently skipped a file, so Graphify refused the smaller graph (2026-12-08)
$chunk = if ($isNemotron) { 16000 } elseif ($Tier -eq 'fast') { 12000 } else { 24000 }
$concurrency = if ($isNemotron) { '2' } else { '1' }
$python = (Get-Command python).Source
$proxyPort = 8082
$base = "http://$($Pipo.Host):$($Pipo.Port)"

$lock = Join-Path $brain 'build.lock'
if ((Test-Path $lock) -and ((Get-Date) - (Get-Item $lock).LastWriteTime).TotalHours -lt 6) {
    # a build that died leaves its lock behind; only a live owner blocks this run
    $owner = Get-Content $lock -EA 0
    if ($owner -match '^\d+$' -and (Get-Process -Id ([int]$owner) -EA 0)) { Write-Host 'another brain build is running'; exit 0 }
    Write-Host "removing stale lock (pid $owner is gone)"
}
Set-Content $lock $PID
$proxy = $null; $backup = "$graph.prev"; $ok = $false
try {
    Write-Report "brain build ${stamp}: tier $Tier ($model, upstream $upstream, slot $slot), $(if ($Full) { 'full' } else { 'incremental' }), budget $BudgetMin min"

    if (-not $isNemotron) {
        # the fast run never swaps max's model out from under you
        $loaded = @((Invoke-RestMethod "$base/models" -TimeoutSec 10).data | Where-Object { $_.status.value -eq 'loaded' }).id
        if ($Tier -eq 'fast' -and -not $Force -and ($loaded | Where-Object { $_ -ne $model })) {
            Write-Report "skipped: $($loaded -join ', ') is loaded (run with -Force to swap)"; return
        }
    }

    # 1. vault (redacts secrets before anything reads it)
    & $python (Join-Path $PSScriptRoot 'build_vault.py') --vault $vault 2>&1 | ForEach-Object { Write-Report "vault: $_" }
    if ($LASTEXITCODE) { throw "build_vault.py failed ($LASTEXITCODE)" }

    # 2. slot proxy (loopback only, forwards only to Pipopiler or local gateway)
    $plog = Join-Path $reports "$stamp-$Tier-proxy.log"
    $proxy = Start-Process $python -ArgumentList @("`"$(Join-Path $PSScriptRoot 'slot_proxy.py')`"", '--port', $proxyPort, '--slot', $slot, '--upstream', $upstream, '--log', "`"$plog`"") `
        -WindowStyle Hidden -PassThru
    $up = $false
    foreach ($i in 1..20) { try { $null = Invoke-RestMethod "http://127.0.0.1:$proxyPort/models" -TimeoutSec 5; $up = $true; break } catch { Start-Sleep -Milliseconds 500 } }
    if (-not $up) { throw "slot proxy did not start on 127.0.0.1:$proxyPort" }

    # 3. lock Graphify to the local proxy: clear every cloud credential and backend override
    $cloud = '^(OPENAI|ANTHROPIC|CLAUDE|GEMINI|GOOGLE|MOONSHOT|KIMI|DEEPSEEK|AZURE|AWS|BEDROCK|OLLAMA|GROQ|MISTRAL|OPENROUTER|TOGETHER|XAI|GRAPHIFY|NVIDIA)_'
    Get-ChildItem env: | Where-Object { $_.Name -match $cloud } | ForEach-Object { Remove-Item "env:$($_.Name)" }
    $env:GRAPHIFY_BACKEND = 'openai'
    $env:OPENAI_BASE_URL  = "http://127.0.0.1:$proxyPort/v1"
    $env:OPENAI_API_KEY   = 'pipopiler-local'     # not a secret: proxy attaches gateway key in gateway mode
    $env:OPENAI_MODEL     = $model
    # 4096 cut off big files (AGENTS.md) and made Graphify split chunks down to single files
    $env:GRAPHIFY_MAX_OUTPUT_TOKENS = '8192'
    if (([uri]$env:OPENAI_BASE_URL).Host -ne '127.0.0.1') { throw "refusing to run: base URL $env:OPENAI_BASE_URL is not loopback" }

    # 4. extract (keep the previous graph until the new one is good)
    if (Test-Path $graph) { Copy-Item $graph $backup -Force }
    $glog = Join-Path $reports "$stamp-$Tier-graphify.log"
    $gargs = @('extract', "`"$vault`"", '--out', "`"$brain`"", '--backend', 'openai', '--model', $model,
               '--max-concurrency', $concurrency, '--token-budget', $chunk, '--api-timeout', '3600')
    if ($Full) { $gargs += '--force' }
    $t0 = Get-Date
    # uv's copy by path: an older graphify.exe in the system Python's Scripts folder shadows it on PATH
    $gexe = Join-Path (uv tool dir --bin) 'graphify.exe'
    if (-not (Test-Path $gexe)) { throw "graphify not found at $gexe (uv tool install `"graphifyy[openai,mcp]`")" }
    $g = Start-Process $gexe -ArgumentList $gargs -NoNewWindow -PassThru `
        -RedirectStandardOutput $glog -RedirectStandardError "$glog.err"
    if (-not $g.WaitForExit($BudgetMin * 60 * 1000)) {
        $g.Kill($true); throw "graphify ran past the $BudgetMin min budget; stopped"
    }
    $mins = [math]::Round(((Get-Date) - $t0).TotalMinutes, 1)
    Get-Content "$glog.err", $glog -EA 0 | Select-Object -Last 15 | ForEach-Object { Write-Report "graphify: $_" }
    if ($g.ExitCode) { throw "graphify exited $($g.ExitCode)" }
    if (-not (Test-Path $graph)) { throw "graphify finished but wrote no graph.json" }

    # 5. name the communities (the brain's regions) and write GRAPH_REPORT.md + graph.html.
    #    extract leaves them as "Community N"; one short call per batch of communities.
    $clog = Join-Path $reports "$stamp-$Tier-label.log"
    $c = Start-Process $gexe -ArgumentList @('cluster-only', "`"$brain`"", '--backend=openai', "--model=$model",
            "--max-concurrency=$concurrency", '--batch-size=40') -NoNewWindow -PassThru -RedirectStandardOutput $clog -RedirectStandardError "$clog.err"
    $left = [math]::Max(1, $BudgetMin - ((Get-Date) - $t0).TotalMinutes)
    if (-not $c.WaitForExit([int]($left * 60 * 1000))) { $c.Kill($true); Write-Report 'naming communities ran out of time; kept placeholder names' }
    elseif ($c.ExitCode) { Write-Report "naming communities failed (exit $($c.ExitCode)); kept placeholder names" }
    $mins = [math]::Round(((Get-Date) - $t0).TotalMinutes, 1)

    $j = Get-Content $graph -Raw | ConvertFrom-Json
    $comms = @($j.nodes | ForEach-Object { $_.community } | Where-Object { $null -ne $_ } | Sort-Object -Unique).Count
    $edges = if ($j.links) { $j.links.Count } else { @($j.edges).Count }
    $calls = @(Get-Content $plog -EA 0 | Where-Object { $_ -match '/chat/completions' })
    $escUp = [regex]::Escape($expectedUpstream)
    $offbox = @(Get-Content $plog -EA 0 | Where-Object { $_ -notmatch "upstream=$escUp|upstream error|^\S+ \S+\s+$" })
    Write-Report "done in $mins min: $($j.nodes.Count) nodes, $edges edges, $comms communities; $($calls.Count) model calls, all to $expectedUpstream"
    if ($offbox) { Write-Report "WARNING: proxy log has unexpected lines: $($offbox -join ' | ')" }
    $ok = $true

    # 6. send the graph to the Brain web app (keys from .env.local; values never printed)
    $env:BRAIN_URL = $envVars['BRAIN_URL']; $env:BRAIN_INGEST_SECRET = $envVars['BRAIN_INGEST_SECRET']
    & $python (Join-Path $PSScriptRoot 'upload.py') --tier $Tier --built-at $stamp 2>&1 | ForEach-Object { Write-Report "upload: $_" }
    Remove-Item env:BRAIN_INGEST_SECRET -EA 0
} catch {
    Write-Report "FAILED: $($_.Exception.Message)"
    if (Test-Path $backup) { Copy-Item $backup $graph -Force; Write-Report 'kept the previous graph' }
    $global:LASTEXITCODE = 1
} finally {
    if ($proxy -and -not $proxy.HasExited) { Stop-Process -Id $proxy.Id -Force }
    Remove-Item $backup, $lock -EA 0
}
if (-not $ok) {
    if ($isNemotron) {
        $fb = if ($FallbackTier) { $FallbackTier } elseif ($Full) { 'hard' } else { 'fast' }
        if ($fb -eq 'none') { Write-Report 'nemotron build failed; no fallback (-FallbackTier none)'; exit 1 }
        Write-Report "nemotron build failed; falling back to local -Tier $fb"
        $fbArgs = @('-NoProfile', '-File', $PSCommandPath, '-Tier', $fb)
        if ($Full) { $fbArgs += '-Full' }
        if ($BudgetMin) { $fbArgs += @('-BudgetMin', "$BudgetMin") }
        if ($Force) { $fbArgs += '-Force' }
        & pwsh @fbArgs
        exit $LASTEXITCODE
    }
    exit 1
}
