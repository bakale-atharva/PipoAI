# Apply agents/hermes/config/config.patch.yaml to Hermes's own config ($env:HERMES_HOME).
# Usage: pwsh -File hermes-apply.ps1 [-DryRun]
# Re-runnable: every value is set, not appended. Hermes's state is never committed.
param([switch]$DryRun)
$ErrorActionPreference = 'Stop'

# Hermes lives in C:\Users\nitin\.hermes (not the installer's %LOCALAPPDATA% default: the
# Claude desktop app redirects writes there into its private package folder).
if (-not $env:HERMES_HOME) { $env:HERMES_HOME = [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User') }
if (-not $env:HERMES_HOME) { throw 'HERMES_HOME is not set (expected C:\Users\nitin\.hermes)' }
$hermes = Join-Path $env:HERMES_HOME 'bin\hermes.exe'
if (-not (Test-Path $hermes)) { throw "hermes not found at $hermes" }

$patch = Join-Path (Split-Path $PSScriptRoot) 'config\config.patch.yaml'
$sets = [ordered]@{}; $pipo = @{}
foreach ($line in Get-Content $patch) {
    if ($line -match '^\s*(#|$)') { continue }
    if ($line -notmatch '^([A-Za-z0-9_.\-]+):\s*(.*)$') { throw "can't parse patch line: $line" }
    $key, $val = $Matches[1], $Matches[2].Trim()
    if ($key -like 'pipoai.*') { $pipo[$key] = $val | ConvertFrom-Json -NoEnumerate } else { $sets[$key] = $val }
}

function Invoke-Hermes([string[]]$HermesArgs) {
    if ($DryRun) { Write-Host "would run: hermes $($HermesArgs -join ' ')"; return }
    $out = & $hermes @HermesArgs 2>&1
    if ($LASTEXITCODE) { throw "hermes $($HermesArgs -join ' ') failed: $out" }
}

# 0. the LiteLLM gateway's key (providers.pipo-gateway reads it via key_env) goes into
#    Hermes's own .env, from .env.local or ~/.pipoai-brain/gateway.key. Never printed.
$repo = Split-Path (Split-Path (Split-Path $PSScriptRoot))
. (Join-Path $repo 'scripts\env.ps1')
$envVars = try { Read-PipoEnv } catch { @{} }
$keyFile = Join-Path $env:USERPROFILE '.pipoai-brain\gateway.key'
$gwKey = if ($envVars['GATEWAY_MASTER_KEY']) { $envVars['GATEWAY_MASTER_KEY'] } elseif (Test-Path $keyFile) { (Get-Content $keyFile -Raw).Trim() } else { '' }
if (-not $gwKey) { throw 'No gateway key: start the gateway once (gateway\gateway.ps1) so it creates ~/.pipoai-brain/gateway.key' }
$hEnv = Join-Path $env:HERMES_HOME '.env'
if ($DryRun) { Write-Host "would set GATEWAY_MASTER_KEY in $hEnv (value not shown)" }
else {
    $lines = [System.Collections.Generic.List[string]]::new()
    $found = $false
    if (Test-Path $hEnv) {
        foreach ($l in Get-Content $hEnv) {
            if ($l -match '^\s*GATEWAY_MASTER_KEY\s*=') { if (-not $found) { $lines.Add("GATEWAY_MASTER_KEY=$gwKey"); $found = $true } }
            else { $lines.Add($l) }
        }
    }
    if (-not $found) { $lines.Add("GATEWAY_MASTER_KEY=$gwKey") }
    Set-Content $hEnv $lines -Encoding utf8
}
Remove-Variable gwKey

# 1. plain config keys
foreach ($k in $sets.Keys) { Invoke-Hermes @('config', 'set', $k, $sets[$k]) }

# 2. toolsets off per platform
foreach ($p in $pipo['pipoai.toolsets.platforms']) {
    Invoke-Hermes (@('tools', 'disable', '--platform', $p) + @($pipo['pipoai.toolsets.disable']))
}

# 3. skills: disable every BUNDLED skill not on the keep list. Only names in Hermes's
#    .bundled_manifest are touched, so skills Hermes learns (agent-created, /learn) are
#    never disabled. New bundled skills from a later `hermes update` get caught on re-run.
$keep = @($pipo['pipoai.skills.keep'])
$manifest = Join-Path $env:HERMES_HOME 'skills\.bundled_manifest'
if (-not (Test-Path $manifest)) { throw "missing $manifest; can't tell bundled skills from learned ones" }
$bundled = Get-Content $manifest | ForEach-Object { ($_ -split ':', 2)[0].Trim() } | Where-Object { $_ } | Sort-Object -Unique
$missing = $keep | Where-Object { $_ -notin $bundled }
if ($missing) { Write-Warning "keep-list skills not bundled: $($missing -join ', ')" }
$off = @($bundled | Where-Object { $_ -notin $keep })
Invoke-Hermes @('config', 'set', 'skills.disabled', (ConvertTo-Json -InputObject $off -Compress))

# 4. the curator maintains learned skills (prunes, consolidates, archives); keep it running
Invoke-Hermes @('curator', 'resume')

# 5. persona: add PipoAI's role + the approve/reject rules (config\soul.pipoai.md) to SOUL.md,
#    between markers, so re-runs replace the block and Hermes's own text stays as it is.
$soul = Join-Path $env:HERMES_HOME 'SOUL.md'
$block = "<!-- pipoai:begin (from D:\PipoAI\agents\hermes\config\soul.pipoai.md; edit there) -->`n" +
    (Get-Content (Join-Path (Split-Path $PSScriptRoot) 'config\soul.pipoai.md') -Raw).Trim() + "`n<!-- pipoai:end -->"
$cur = if (Test-Path $soul) { Get-Content $soul -Raw } else { '' }
$new = if ($cur -match '(?s)<!-- pipoai:begin.*?<!-- pipoai:end -->') {
    [regex]::Replace($cur, '(?s)<!-- pipoai:begin.*?<!-- pipoai:end -->', { $block })
} else { $cur.TrimEnd() + "`n`n" + $block + "`n" }
if ($DryRun) { Write-Host "would update $soul (pipoai block, $($block.Length) chars)" }
elseif ($new -ne $cur) { Set-Content $soul $new -Encoding utf8 -NoNewline }

if (-not $DryRun) {
    Write-Host "Applied $($sets.Count) keys, toolsets off: $($pipo['pipoai.toolsets.disable'] -join ', ')"
    Write-Host "Bundled skills kept: $(@($bundled | Where-Object { $_ -in $keep }).Count) of $($bundled.Count); learned skills untouched"
    Write-Host 'Restart the gateway (hermes gateway restart) if it is running.'
}
