# Shared by openclaw-apply.ps1 and agents\hermes\scripts\hermes-publish.ps1 (dot-source it).
# max's skill allowlist = the core list in config\trim.patch.json5 + every skill Hermes has
# published into the workspace (skills\learned\published.json).
$MaxSkills = @{
    TrimPatch = Join-Path (Split-Path $PSScriptRoot) 'config\trim.patch.json5'
    Learned   = Join-Path $env:USERPROFILE '.openclaw\workspace\skills\learned'
}
$MaxSkills.Published = Join-Path $MaxSkills.Learned 'published.json'

function Get-PublishedSkills {
    if (-not (Test-Path $MaxSkills.Published)) { return @() }
    @(Get-Content $MaxSkills.Published -Raw | ConvertFrom-Json)
}
function Get-MaxSkillAllowlist {
    $m = [regex]::Match((Get-Content $MaxSkills.TrimPatch -Raw), '(?m)^\s*skills:\s*\[([^\]]*)\]')
    if (-not $m.Success) { throw "no 'skills: [...]' line in $($MaxSkills.TrimPatch)" }
    $core = @([regex]::Matches($m.Groups[1].Value, '"([^"]+)"') | ForEach-Object { $_.Groups[1].Value })
    @($core + @(Get-PublishedSkills | ForEach-Object name) | Select-Object -Unique)
}
# Replace agents.defaults.skills with the full allowlist (core + published).
function Set-MaxSkillAllowlist([switch]$DryRun) {
    $list = Get-MaxSkillAllowlist
    $tmp = Join-Path ([IO.Path]::GetTempPath()) "max-skills-$PID.json"
    @{ agents = @{ defaults = @{ skills = $list } } } | ConvertTo-Json -Depth 4 | Set-Content $tmp -Encoding utf8
    $extra = @(); if ($DryRun) { $extra += '--dry-run' }
    openclaw config patch --file $tmp --replace-path agents.defaults.skills @extra | Out-Null
    $code = $LASTEXITCODE; Remove-Item $tmp -EA 0
    if ($code) { throw 'skills allowlist patch failed' }
    $list
}
