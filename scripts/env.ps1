# Shared loader for D:\PipoAI\.env.local (git-ignored; all keys and variables live there).
# Dot-source it, then call Read-PipoEnv:
#   . (Join-Path <path-to-PipoAI> 'scripts\env.ps1')
#   $vars = Read-PipoEnv            # hashtable NAME -> value
#   $vars = Read-PipoEnv -Require MAX_DISCORD_TOKEN, WORKSPACE_SERVER_ID
# Values are never printed. Lines: NAME=value, optional quotes, # comments ignored.
$PipoRoot = Split-Path $PSScriptRoot
$PipoEnvFile = Join-Path $PipoRoot '.env.local'

function Read-PipoEnv([string[]]$Require = @()) {
    if (-not (Test-Path $PipoEnvFile)) { throw "missing $PipoEnvFile (copy .env.example and fill it in)" }
    $vars = @{}
    foreach ($line in Get-Content $PipoEnvFile) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') { $vars[$Matches[1]] = $Matches[2].Trim('"', "'") }
    }
    $missing = $Require | Where-Object { -not $vars[$_] }
    if ($missing) { throw "not set in ${PipoEnvFile}: $($missing -join ', ')" }
    $vars
}
