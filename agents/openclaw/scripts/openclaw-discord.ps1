# Configure agent max's Discord channel from D:\PipoAI\.env.local (git-ignored).
# Needs in .env.local:
#   MAX_DISCORD_TOKEN    bot token (copied into OpenClaw's secret store; never written to config)
#   ATHARVA_DISCORD_ID   the only Discord user allowed to DM the bot
#   WORKSPACE_SERVER_ID  the only Discord server the bot answers in (@mention required)
# Optional:
#   MAX_DISCORD_CHANNEL_ID  max's own channel(s), comma-separated. When set, max answers only there
#                           (a guild channel map is an allowlist), so it stays out of Hermes's channel.
# Usage: pwsh -File openclaw-discord.ps1 [-DryRun]     Re-run after editing .env.local.
param([switch]$DryRun)
$ErrorActionPreference = 'Stop'
# agents\openclaw\scripts -> PipoAI root
. (Join-Path (Split-Path (Split-Path (Split-Path $PSScriptRoot))) 'scripts\env.ps1')
$vars = Read-PipoEnv -Require MAX_DISCORD_TOKEN, ATHARVA_DISCORD_ID, WORKSPACE_SERVER_ID
foreach ($k in 'ATHARVA_DISCORD_ID', 'WORKSPACE_SERVER_ID') { if ($vars[$k] -notmatch '^\d{15,22}$') { throw "$k should be a numeric Discord ID" } }
$guild = @{ requireMention = $true }
$maxChannels = @("$($vars['MAX_DISCORD_CHANNEL_ID'])" -split '[,\s]+' | Where-Object { $_ })
if ($maxChannels) {
    $map = @{}
    foreach ($c in $maxChannels) {
        if ($c -notmatch '^\d{15,22}$') { throw 'MAX_DISCORD_CHANNEL_ID should be numeric Discord channel ID(s)' }
        $map[$c] = @{ enabled = $true; requireMention = $true }
    }
    $guild.channels = $map   # any channel not listed is denied
}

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
        guilds      = @{ $vars.WORKSPACE_SERVER_ID = $guild }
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
