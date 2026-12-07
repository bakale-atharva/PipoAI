# Point OpenClaw at Pipopiler's llama-server and trim the fixed prompt.
# Usage: pwsh -File openclaw-apply.ps1 [-NoTrim] [-DryRun]
param([switch]$NoTrim, [switch]$DryRun)
$ErrorActionPreference = 'Stop'
$dir = Join-Path (Split-Path $PSScriptRoot) 'config'   # agents\openclaw\config
$extra = @(); if ($DryRun) { $extra += '--dry-run' }

# DuckDuckGo web_search provider ships as an official plugin (key-free).
if (-not $DryRun -and -not ((openclaw plugins list 2>$null) -match 'duckduckgo')) {
    # pinned: newer builds need plugin API >= 2026.12.2 (this OpenClaw is 2026.12.1)
    openclaw plugins install @openclaw/duckduckgo-plugin@2026.12.1
    if ($LASTEXITCODE) { throw 'duckduckgo plugin install failed' }
}
# html.duckduckgo.com often answers with a bot check; retry on lite.duckduckgo.com (idempotent).
if (-not $DryRun) { node (Join-Path $dir 'ddg-lite-fallback.mjs'); if ($LASTEXITCODE) { Write-Warning 'ddg lite patch failed (plugin layout changed?)' } }
# replace (not merge) the provider's model list so retired models disappear
openclaw config patch --file (Join-Path $dir 'llamacpp.patch.json5') `
    --replace-path models.providers.llamacpp.models --replace-path memory.search.remote @extra
if ($LASTEXITCODE) { throw 'llamacpp patch failed' }
if (-not $NoTrim) {
    # replace (not merge) the list values so re-runs stay exact
    openclaw config patch --file (Join-Path $dir 'trim.patch.json5') `
        --replace-path tools.deny --replace-path tools.alsoAllow --replace-path tools.toolSearch.exclude --replace-path agents.defaults.skills @extra
    if ($LASTEXITCODE) { throw 'trim patch failed' }
    # the trim list replaced the allowlist; add back the skills Hermes published (step 4)
    . (Join-Path $PSScriptRoot 'max-skills.ps1')
    if (Get-PublishedSkills) { $l = Set-MaxSkillAllowlist -DryRun:$DryRun; Write-Host "max skills: $($l -join ', ')" }
}
if (-not $DryRun) {
    openclaw config validate
    Write-Host 'Applied. Changes hot-reload; restart the gateway only if a turn still uses the old model.'
}
