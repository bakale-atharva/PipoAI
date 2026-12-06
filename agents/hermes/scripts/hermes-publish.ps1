# Step 4: you approve a skill Hermes proposed, and this script hands it to max (OpenClaw).
# Usage:
#   pwsh -File hermes-publish.ps1 -List                     # proposals and their status
#   pwsh -File hermes-publish.ps1 -Skill <name> [-Force]    # approve + publish to max
#   pwsh -File hermes-publish.ps1 -Skill <name> -Reject     # say no; max never sees it
#   pwsh -File hermes-publish.ps1 -Skill <name> -Retire     # take a published skill back
#   add -DryRun to any of them to see what would happen
# Publishing copies $HERMES_HOME\skills\...\<name>\ to ~\.openclaw\workspace\skills\learned\<name>\,
# records it in skills\learned\published.json, and adds it to max's allowlist
# (agents.defaults.skills; openclaw-apply.ps1 keeps it there on every re-apply).
# -Force: needed when the skill changed on disk after it was proposed (an edit you reviewed);
# without it a changed skill is refused, so nothing unreviewed reaches max.
param([string]$Skill, [switch]$List, [switch]$Reject, [switch]$Retire, [switch]$Force, [switch]$DryRun)
$ErrorActionPreference = 'Stop'
if (-not $env:HERMES_HOME) { $env:HERMES_HOME = [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User') }
$repo = Split-Path (Split-Path (Split-Path $PSScriptRoot))          # D:\PipoAI
. (Join-Path $repo 'agents\openclaw\scripts\max-skills.ps1')
$propFile = Join-Path $env:HERMES_HOME 'pipoai\proposals.json'
$props = @(if (Test-Path $propFile) { Get-Content $propFile -Raw | ConvertFrom-Json })
function Save-Proposals { if (-not $DryRun) { ConvertTo-Json -InputObject @($props) -Depth 4 | Set-Content $propFile -Encoding utf8 } }
function Save-Published($list) {
    if ($DryRun) { return }
    New-Item -ItemType Directory -Force $MaxSkills.Learned | Out-Null
    ConvertTo-Json -InputObject @($list) -Depth 3 | Set-Content $MaxSkills.Published -Encoding utf8
}
function Set-Field($o, $k, $v) { $o | Add-Member -NotePropertyName $k -NotePropertyValue $v -Force }

if ($List -or -not $Skill) {
    $props | Sort-Object proposedAt | Format-Table name, kind, status, proposedAt, reason -AutoSize -Wrap
    "published to max: $(@(Get-PublishedSkills | ForEach-Object name) -join ', ')"
    return
}

$p = $props | Where-Object name -eq $Skill | Sort-Object proposedAt | Select-Object -Last 1
$published = @(Get-PublishedSkills)

if ($Retire) {
    if ($Skill -notin $published.name) { throw "$Skill is not published" }
    $dest = Join-Path $MaxSkills.Learned $Skill
    if (-not $DryRun) { Remove-Item $dest -Recurse -Force -EA 0 }
    Save-Published @($published | Where-Object name -ne $Skill)
    if ($p) { Set-Field $p 'status' 'retired'; Set-Field $p 'retiredAt' (Get-Date -Format s); Save-Proposals }
    $l = Set-MaxSkillAllowlist -DryRun:$DryRun
    "retired $Skill; max skills: $($l -join ', ')"; return
}

if (-not $p) { throw "no proposal named $Skill (see -List)" }
if ($Reject) {
    Set-Field $p 'status' 'rejected'; Set-Field $p 'decidedAt' (Get-Date -Format s); Save-Proposals
    "rejected $Skill (Hermes keeps its copy; max never sees it)"; return
}

# approve + publish
$src = $p.path
$md = Join-Path $src 'SKILL.md'
if (-not (Test-Path $md)) { throw "skill files missing: $md" }
$hash = (Get-FileHash $md -Algorithm SHA256).Hash
if ($hash -ne $p.hash -and -not $Force) {
    throw "$Skill changed since it was proposed. Review $md, then re-run with -Force to publish it as it is now."
}
$text = Get-Content $md -Raw
if ($text -match '(?i)(api[_-]?key|token|password|secret)\s*[:=]\s*\S{8,}') { throw "$Skill looks like it contains a secret; not publishing" }
$dest = Join-Path $MaxSkills.Learned $Skill
if (-not $DryRun) {
    New-Item -ItemType Directory -Force $MaxSkills.Learned | Out-Null
    if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
    Copy-Item $src $dest -Recurse
}
$entry = [pscustomobject]@{ name = $Skill; hash = $hash; publishedAt = (Get-Date -Format s); source = $src }
Save-Published (@($published | Where-Object name -ne $Skill) + $entry)
Set-Field $p 'status' 'published'; Set-Field $p 'decidedAt' (Get-Date -Format s); Set-Field $p 'publishedHash' $hash
Save-Proposals
$l = Set-MaxSkillAllowlist -DryRun:$DryRun
"$(if ($DryRun) { '[dry run] would publish' } else { 'published' }) $Skill -> $dest"
"max skills: $($l -join ', ')"
"note: max's fixed prompt changed, so its next fast-tier turn re-reads the prompt once (~10-15 s)."
