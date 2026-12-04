# Point OpenClaw at Pipopiler's llama-server and trim the fixed prompt.
# Usage: pwsh -File openclaw-apply.ps1 [-NoTrim] [-DryRun]
param([switch]$NoTrim, [switch]$DryRun)
$ErrorActionPreference = 'Stop'
$dir = Join-Path $PSScriptRoot 'openclaw'
$extra = @(); if ($DryRun) { $extra += '--dry-run' }

openclaw config patch --file (Join-Path $dir 'llamacpp.patch.json5') @extra
if ($LASTEXITCODE) { throw 'llamacpp patch failed' }
if (-not $NoTrim) {
    # replace (not merge) the list values so re-runs stay exact
    openclaw config patch --file (Join-Path $dir 'trim.patch.json5') `
        --replace-path tools.deny --replace-path agents.defaults.skills @extra
    if ($LASTEXITCODE) { throw 'trim patch failed' }
}
if (-not $DryRun) {
    openclaw config validate
    Write-Host 'Applied. Changes hot-reload; restart the gateway only if a turn still uses the old model.'
}
