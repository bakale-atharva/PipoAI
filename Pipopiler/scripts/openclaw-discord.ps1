# Configure agent max's Discord channel from D:\PipoAI\.env.local (git-ignored).
# Needs in .env.local:
#   MAX_DISCORD_TOKEN    bot token (copied into OpenClaw's secret store; never written to config)
#   ATHARVA_DISCORD_ID   the only Discord user allowed to DM the bot
#   WORKSPACE_SERVER_ID  the only Discord server the bot answers in (@mention required)
# Usage: pwsh -File openclaw-discord.ps1 [-DryRun]     Re-run after editing .env.local.
param([switch]$DryRun)
$ErrorActionPreference = 'Stop'
$envFile = Join-Path (Split-Path (Split-Path $PSScriptRoot)) '.env.local'
if (-not (Test-Path $envFile)) { throw "missing $envFile" }

$vars = @{}
foreach ($line in Get-Content $envFile) {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') { $vars[$Matches[1]] = $Matches[2].Trim('"', "'") }
}
foreach ($k in 'MAX_DISCORD_TOKEN', 'ATHARVA_DISCORD_ID', 'WORKSPACE_SERVER_ID') { if (-not $vars[$k]) { throw "$k is not set in $envFile" } }
foreach ($k in 'ATHARVA_DISCORD_ID', 'WORKSPACE_SERVER_ID') { if ($vars[$k] -notmatch '^\d{15,22}$') { throw "$k should be a numeric Discord ID" } }

# Token -> secret store (write-only there). Only the token line is piped in.
if (-not $DryRun) {
    "MAX_DISCORD_TOKEN=$($vars.MAX_DISCORD_TOKEN)" | openclaw secrets store import --kind secret --yes | Out-Null
    if ($LASTEXITCODE) { throw 'secret store import failed' }
}

$patch = @{
    plugins  = @{ entries = @{ discord = @{ enabled = $true } } }   # explicit trust for the external plugin
    channels = @{ discord = @{
        enabled     = $true
        token       = @{ source = 'store'; provider = 'default'; id = 'MAX_DISCORD_TOKEN' }
        dmPolicy    = 'allowlist'
        allowFrom   = @($vars.ATHARVA_DISCORD_ID)
        groupPolicy = 'allowlist'
        guilds      = @{ $vars.WORKSPACE_SERVER_ID = @{ requireMention = $true } }
    } }
}
$tmp = Join-Path $env:TEMP 'openclaw-discord.patch.json'
$patch | ConvertTo-Json -Depth 10 | Set-Content -Encoding utf8 $tmp
try {
    $extra = @(); if ($DryRun) { $extra += '--dry-run' }
    openclaw config patch --file $tmp --replace-path channels.discord.allowFrom --replace-path channels.discord.guilds @extra
    if ($LASTEXITCODE) { throw 'discord patch failed' }
} finally { Remove-Item $tmp -ErrorAction SilentlyContinue }
if (-not $DryRun) { Write-Host 'Applied. Restart the gateway (openclaw gateway restart) so the Discord runtime starts.' }
