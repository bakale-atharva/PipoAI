# Step 5: connect Hermes to its own Discord bot (separate from max's).
# Usage: pwsh -File hermes-discord.ps1 [-Check]
# Reads from D:\PipoAI\.env.local (via scripts\env.ps1; values are never printed):
#   HERMES_DISCORD_TOKEN   Hermes's bot token (Developer Portal; Message Content Intent ON)
#   ATHARVA_DISCORD_ID     your Discord user ID: the ONLY account the bot answers
#   WORKSPACE_SERVER_ID    optional: the server Hermes joins (it answers there only on @mention)
# Writes DISCORD_BOT_TOKEN and DISCORD_ALLOWED_USERS into $HERMES_HOME\.env (machine-local,
# never committed). Hermes ignores everyone not on DISCORD_ALLOWED_USERS, which is also what
# makes publishing skills from Discord yours alone.
# -Check: only report which keys are present (names, never values).
param([switch]$Check)
$ErrorActionPreference = 'Stop'
if (-not $env:HERMES_HOME) { $env:HERMES_HOME = [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User') }
$repo = Split-Path (Split-Path (Split-Path $PSScriptRoot))          # D:\PipoAI
. (Join-Path $repo 'scripts\env.ps1')
$hEnv = Join-Path $env:HERMES_HOME '.env'

if ($Check) {
    $v = Read-PipoEnv
    foreach ($k in 'HERMES_DISCORD_TOKEN', 'ATHARVA_DISCORD_ID', 'WORKSPACE_SERVER_ID') { "{0,-22} {1}" -f $k, $(if ($v[$k]) { 'set' } else { 'missing' }) }
    $have = @(if (Test-Path $hEnv) { Get-Content $hEnv | ForEach-Object { if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\S') { $Matches[1] } } })
    foreach ($k in 'DISCORD_BOT_TOKEN', 'DISCORD_ALLOWED_USERS') { "{0,-22} {1} in Hermes .env" -f $k, $(if ($k -in $have) { 'set' } else { 'missing' }) }
    return
}

$v = Read-PipoEnv -Require HERMES_DISCORD_TOKEN, ATHARVA_DISCORD_ID
if ($v.HERMES_DISCORD_TOKEN -eq $v.MAX_DISCORD_TOKEN) { throw 'HERMES_DISCORD_TOKEN is the same as MAX_DISCORD_TOKEN; Hermes needs its own bot' }
if ($v.ATHARVA_DISCORD_ID -notmatch '^\d{15,21}$') { throw 'ATHARVA_DISCORD_ID should be a numeric Discord user ID' }
$set = [ordered]@{ DISCORD_BOT_TOKEN = $v.HERMES_DISCORD_TOKEN; DISCORD_ALLOWED_USERS = $v.ATHARVA_DISCORD_ID }

# replace existing lines in place, append missing ones; keep everything else as it is
$lines = [System.Collections.Generic.List[string]]::new()
if (Test-Path $hEnv) { Get-Content $hEnv | ForEach-Object { $lines.Add($_) } }
foreach ($k in $set.Keys) {
    $i = $lines.FindIndex([Predicate[string]] { param($l) $l -match "^\s*$k\s*=" })
    if ($i -ge 0) { $lines[$i] = "$k=$($set[$k])" } else { $lines.Add("$k=$($set[$k])") }
}
Set-Content $hEnv $lines -Encoding utf8
'Hermes Discord: DISCORD_BOT_TOKEN and DISCORD_ALLOWED_USERS written to Hermes .env (values not shown)'
'Next: restart Hermes''s gateway (hermes gateway stop; hermes gateway start) and DM the bot.'
