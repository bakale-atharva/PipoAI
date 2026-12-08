# Configure remote HTTP MCP servers (Networth.os and Velo) for OpenClaw from D:\PipoAI\.env.local.
# Reads NETWORTH_MCP_URL, NETWORTH_MCP_TOKEN, VELO_MCP_URL, VELO_MCP_TOKEN via Read-PipoEnv,
# writes non-empty values into ~\.openclaw\.env (never into the repo, never printed), patches
# mcp.servers.networth and mcp.servers.velo (streamable-http), and optionally probes them to keep
# read-only tools visible in tools.toolSearch.exclude while write tools stay deferred.
# Usage: pwsh -File scripts\openclaw-mcp-secrets.ps1 [-DryRun] [-Probe]
param([switch]$DryRun, [switch]$Probe)
$ErrorActionPreference = 'Stop'

$repo = Split-Path $PSScriptRoot
. (Join-Path $PSScriptRoot 'env.ps1')
$vars = Read-PipoEnv

$openclawDir = Join-Path $env:USERPROFILE '.openclaw'
$dotEnvPath  = Join-Path $openclawDir '.env'

$specs = @(
    @{ Name = 'networth'; UrlKey = 'NETWORTH_MCP_URL'; TokenKey = 'NETWORTH_MCP_TOKEN' },
    @{ Name = 'velo';     UrlKey = 'VELO_MCP_URL';     TokenKey = 'VELO_MCP_TOKEN' }
)

$envUpdates = [ordered]@{}
$serverPatches = [ordered]@{}

foreach ($sp in $specs) {
    $url = $vars[$sp.UrlKey]
    $tok = $vars[$sp.TokenKey]
    if (-not $url) {
        Write-Host "skipped $($sp.Name): $($sp.UrlKey) not set in .env.local"
        continue
    }
    if ($url -notmatch '^https?://') {
        throw "$($sp.UrlKey) must start with http:// or https://"
    }
    $envUpdates[$sp.UrlKey] = $url
    $entry = [ordered]@{
        enabled          = $true
        url              = "`${$($sp.UrlKey)}"
        transport        = 'streamable-http'
        requestTimeoutMs = 60000
    }
    if ($tok) {
        $envUpdates[$sp.TokenKey] = $tok
        $entry.headers = @{ Authorization = "Bearer `${$($sp.TokenKey)}" }
    }
    $serverPatches[$sp.Name] = $entry
}

if (-not $serverPatches.Count) {
    Write-Host 'No remote MCP server URLs set in .env.local; nothing to apply.'
    exit 0
}

# Update ~/.openclaw/.env idempotently without printing secret values.
if (-not $DryRun) {
    New-Item -ItemType Directory -Force $openclawDir | Out-Null
    $lines = if (Test-Path $dotEnvPath) { @(Get-Content $dotEnvPath) } else { @() }
    $handled = @{}
    $outLines = [System.Collections.Generic.List[string]]::new()
    foreach ($line in $lines) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=') {
            $k = $Matches[1]
            if ($envUpdates.Contains($k)) {
                $outLines.Add("$k=$($envUpdates[$k])")
                $handled[$k] = $true
                continue
            }
        }
        $outLines.Add($line)
    }
    foreach ($k in $envUpdates.Keys) {
        if (-not $handled[$k]) { $outLines.Add("$k=$($envUpdates[$k])") }
    }
    Set-Content -Path $dotEnvPath -Value $outLines -Encoding utf8NoBOM
}

$patch = @{ mcp = @{ servers = $serverPatches } }
$tmp = Join-Path ([IO.Path]::GetTempPath()) "openclaw-mcp-secrets-$PID.json"
$patch | ConvertTo-Json -Depth 10 | Set-Content -Encoding utf8NoBOM $tmp
try {
    $extra = @(); if ($DryRun) { $extra += '--dry-run' }
    openclaw config patch --file $tmp @extra | Out-Null
    if ($LASTEXITCODE) { throw 'openclaw config patch for remote MCP servers failed' }
} finally {
    Remove-Item $tmp -ErrorAction SilentlyContinue
}

if ($DryRun) {
    Write-Host "Dry run OK for: $($serverPatches.Keys -join ', ')"
    exit 0
}

# Optionally probe live servers and expose a concise read-only starter set in tools.toolSearch.exclude
# while keeping write tools (and bulk tools) deferred to protect the local prompt budget.
if ($Probe) {
    $writeVerbs = '(?:^|__)(create|add|record|write|update|edit|delete|remove|launch|run|start|stop|trigger|execute|post|put|patch|set|submit|cancel|close|archive|unarchive|assign|revoke|move|enable|disable|import|backfill|calibrate|calculate|refresh|reorder)_'
    $preferredReadOnly = @{
        networth = @('networth__get_net_worth', 'networth__list_accounts', 'networth__list_holdings', 'networth__list_transactions')
        velo     = @('velo__my_issues', 'velo__search_issues', 'velo__list_projects', 'velo__get_issue')
    }
    $readOnlyTools = [System.Collections.Generic.List[string]]::new()
    foreach ($name in $serverPatches.Keys) {
        $raw = openclaw mcp probe $name --json 2>$null | Out-String
        if ($LASTEXITCODE -ne 0 -or -not $raw.Trim()) {
            Write-Warning "probe failed for $name (server unreachable or auth error)"
            continue
        }
        try {
            $info = $raw | ConvertFrom-Json
            $discovered = [System.Collections.Generic.List[string]]::new()
            foreach ($t in @($info.tools)) {
                $tName = if ($t -is [string]) { $t } else { $t.name }
                if (-not $tName) { continue }
                if ($tName -notmatch "${name}__") { $tName = "${name}__$tName" }
                if ($tName -notmatch $writeVerbs) { $discovered.Add($tName) }
            }
            $preferred = @($preferredReadOnly[$name] | Where-Object { $_ -in $discovered })
            $chosen = if ($preferred.Count) { $preferred } else { @($discovered | Select-Object -First 4) }
            foreach ($c in $chosen) { $readOnlyTools.Add($c) }
        } catch {
            Write-Warning "could not parse probe output for $name"
        }
    }
    if ($readOnlyTools.Count) {
        $cfg = openclaw config get tools.toolSearch.exclude --json 2>$null | Out-String
        $existing = @()
        if ($LASTEXITCODE -eq 0 -and $cfg.Trim()) {
            try { $existing = @(($cfg | ConvertFrom-Json)) } catch {}
        }
        $merged = [System.Collections.Generic.List[object]]::new()
        $seen = @{}
        foreach ($e in $existing) {
            if ($e.source -eq 'mcp' -and $e.name -and ($e.name -match '^(networth|velo)__')) { continue }
            $key = "$($e.source):$($e.name)"
            if (-not $seen[$key]) { $seen[$key] = $true; $merged.Add($e) }
        }
        foreach ($rn in $readOnlyTools) {
            $key = "mcp:$rn"
            if (-not $seen[$key]) { $seen[$key] = $true; $merged.Add(@{ source = 'mcp'; name = $rn }) }
        }
        $tmpEx = Join-Path ([IO.Path]::GetTempPath()) "openclaw-mcp-exclude-$PID.json"
        @{ tools = @{ toolSearch = @{ exclude = @($merged) } } } | ConvertTo-Json -Depth 6 | Set-Content -Encoding utf8NoBOM $tmpEx
        try {
            openclaw config patch --file $tmpEx --replace-path tools.toolSearch.exclude | Out-Null
        } finally {
            Remove-Item $tmpEx -ErrorAction SilentlyContinue
        }
        Write-Host "Exposed read-only tools: $($readOnlyTools -join ', ')"
    }
}

openclaw config validate
Write-Host "Configured remote MCP servers ($($serverPatches.Keys -join ', ')). Run 'openclaw mcp probe <name>' or restart gateway if needed."
