# Hermes's nightly learning pass: turn max's recent conversations into skills for max.
# Usage: pwsh -File learn-nightly.ps1 [-SkipExport] [-RunBudgetSec 7200] [-MaxTurns 40] [-NoPreload]
# Steps (the ones that must not depend on the model run here, outside it):
#   1. wait until Pipopiler's loaded model is idle (max isn't mid-reply)
#   2. export max's new transcripts (export-max-transcripts.ps1)
#   3. one Hermes run on the HARD tier (pipopiler-hard / qwen3.6-35b-a3b) with
#      config\learn-nightly.md + the digests, tools limited to skills + session search
#   4. diff Hermes's learned skills before/after, merge with the run's PROPOSALS block into
#      $HERMES_HOME\pipoai\proposals.json (status "pending" until you approve or reject)
#   5. move the digests it studied to inbox\done\<date>, write a report, then run
#      Pipopiler\scripts\preload.ps1 so max wakes up on the fast tier with a warm cache
#   6. (before preload) full rebuild of the brain's memory graph on the hard model
#      (apps\brain\agent\brain-build.ps1 -Tier hard -Full); -NoBrain skips it
param([switch]$SkipExport, [int]$RunBudgetSec = 7200, [int]$MaxTurns = 40, [switch]$NoPreload, [switch]$NoBrain)
$ErrorActionPreference = 'Stop'
if (-not $env:HERMES_HOME) { $env:HERMES_HOME = [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User') }
if (-not $env:HERMES_HOME) { throw 'HERMES_HOME is not set (expected C:\Users\nitin\.hermes)' }
$hermes   = Join-Path $env:HERMES_HOME 'bin\hermes.exe'
$repo     = Split-Path (Split-Path (Split-Path $PSScriptRoot))          # D:\PipoAI
$pipoS    = Join-Path $repo 'Pipopiler\scripts'
$root     = Join-Path $env:HERMES_HOME 'pipoai'
$inbox    = Join-Path $root 'inbox\openclaw'
$reports  = Join-Path $root 'reports'
$propFile = Join-Path $root 'proposals.json'
New-Item -ItemType Directory -Force $inbox, $reports | Out-Null
$stamp  = Get-Date -Format 'yyyyMMdd-HHmm'
$report = Join-Path $reports "$stamp.md"
function Write-Report($m) { $line = "{0:HH:mm:ss}  {1}" -f (Get-Date), $m; Write-Host $line; Add-Content $report $line }

# one run at a time
$lock = Join-Path $root 'learn.lock'
if ((Test-Path $lock) -and ((Get-Date) - (Get-Item $lock).LastWriteTime).TotalHours -lt 6) { Write-Host 'another learning run is active'; exit 0 }
Set-Content $lock $PID
$runBrain = $false
try {
    Write-Report "learning run $stamp"

    # 1. wait for an idle slot (two idle readings 30 s apart), up to 30 min
    $base = 'http://127.0.0.1:8080'
    $idle = 0; $deadline = (Get-Date).AddMinutes(30)
    while ($idle -lt 2 -and (Get-Date) -lt $deadline) {
        $m = ((Invoke-RestMethod "$base/models" -TimeoutSec 10).data | Where-Object { $_.status.value -eq 'loaded' } | Select-Object -First 1).id
        $busy = $false
        if ($m) { $busy = [bool](@(Invoke-RestMethod "$base/slots?model=$([uri]::EscapeDataString($m))" -TimeoutSec 10) | Where-Object is_processing) }   # any slot
        if ($busy) { $idle = 0 } else { $idle++ }
        if ($idle -lt 2) { Start-Sleep 30 }
    }
    if ($idle -lt 2) { Write-Report 'Pipopiler stayed busy for 30 min; skipping tonight'; return }
    $runBrain = -not $NoBrain   # the brain rebuild runs after learning, even on a night with nothing to learn

    # 2. export
    if (-not $SkipExport) { & pwsh -NoProfile -File (Join-Path $PSScriptRoot 'export-max-transcripts.ps1') 2>&1 | ForEach-Object { Write-Report "export: $_" } }
    $digests = @(Get-ChildItem $inbox -Filter *.md | Sort-Object Name)
    if (-not $digests) { Write-Report 'no new transcripts; nothing to learn' ; return }
    Write-Report "studying $($digests.Count) digest(s), $([int](($digests | Measure-Object Length -Sum).Sum / 1KB)) KB"

    # learned skills = every SKILL.md whose folder isn't a bundled skill
    $bundled = Get-Content (Join-Path $env:HERMES_HOME 'skills\.bundled_manifest') | ForEach-Object { ($_ -split ':', 2)[0].Trim() }
    function Get-LearnedSkills {
        $h = @{}
        Get-ChildItem (Join-Path $env:HERMES_HOME 'skills') -Recurse -Filter SKILL.md -EA 0 |
            Where-Object { $_.Directory.Name -notin $bundled -and $_.FullName -notmatch '\\\.archive\\' } |
            ForEach-Object { $h[$_.Directory.Name] = @{ hash = (Get-FileHash $_.FullName -Algorithm SHA256).Hash; path = $_.Directory.FullName } }
        $h
    }
    $before = Get-LearnedSkills

    # 3. the learning run
    $query = Join-Path $root "query-$stamp.md"
    $parts = @((Get-Content (Join-Path $repo 'agents\hermes\config\learn-nightly.md') -Raw), "`n=== TRANSCRIPTS ===`n")
    foreach ($d in $digests) { $parts += "`n---`n" + (Get-Content $d.FullName -Raw) }
    Set-Content $query ($parts -join '') -Encoding utf8
    $t0 = Get-Date
    $out = & $hermes chat --query-file $query -Q --oneshot --provider pipopiler-hard -m qwen3.6-35b-a3b `
        -t 'skills,session_search' --reasoning low --max-turns $MaxTurns --run-budget $RunBudgetSec 2>&1 | Out-String
    $code = $LASTEXITCODE
    Write-Report "hermes run: exit $code, $([int]((Get-Date) - $t0).TotalMinutes) min"
    Add-Content $report "`n## Hermes's reply`n`n$($out.Trim())`n"
    Remove-Item $query -EA 0

    # 4. proposals: what actually changed on disk, with the reasons Hermes gave
    $after = Get-LearnedSkills
    $reasons = @{}
    if ($out -match '(?s)PROPOSALS\s*(.*?)\s*END PROPOSALS') {
        foreach ($l in ($Matches[1] -split "`n")) {
            $f = $l -split '\|'; if ($f.Count -ge 3) { $reasons[$f[0].Trim().Trim('`')] = ($f[2..($f.Count - 1)] -join '|').Trim() }
        }
    }
    $props = [System.Collections.Generic.List[object]]::new()
    if (Test-Path $propFile) { (Get-Content $propFile -Raw | ConvertFrom-Json) | ForEach-Object { $props.Add($_) } }
    $changed = @($after.Keys | Where-Object { -not $before[$_] -or $before[$_].hash -ne $after[$_].hash })
    foreach ($n in $changed) {
        $props.RemoveAll([Predicate[object]] { param($p) $p.name -eq $n -and $p.status -eq 'pending' }) | Out-Null
        $props.Add([pscustomobject]@{
            name = $n; kind = $(if ($before[$n]) { 'updated' } else { 'new' })
            reason = $(if ($reasons[$n]) { $reasons[$n] } else { '(no reason given)' })
            path = $after[$n].path; hash = $after[$n].hash; proposedAt = (Get-Date -Format s); status = 'pending'
        })
    }
    ConvertTo-Json -InputObject @($props) -Depth 4 | Set-Content $propFile -Encoding utf8
    $unlisted = @($reasons.Keys | Where-Object { $_ -notin $changed -and $_ -ne 'none' })
    Write-Report "skills changed on disk: $(if ($changed) { $changed -join ', ' } else { 'none' })"
    if ($unlisted) { Write-Report "named in PROPOSALS but unchanged on disk (ignored): $($unlisted -join ', ')" }

    # 5. archive what was studied (only after a clean run, so a failed night is retried)
    if ($code -eq 0) {
        $done = Join-Path $inbox "done\$stamp"; New-Item -ItemType Directory -Force $done | Out-Null
        $digests | Move-Item -Destination $done
    }
} finally {
    # 6. full rebuild of the brain's memory graph on NVIDIA Nemotron via the local gateway
    #    (falls back to local -Tier hard if gateway/NVIDIA quota/key is unavailable).
    if ($runBrain) {
        $tb = Get-Date
        & pwsh -NoProfile -File (Join-Path $repo 'apps\brain\agent\brain-build.ps1') -Tier nemotron -FallbackTier hard -Full 2>&1 |
            Select-Object -Last 5 | ForEach-Object { Write-Report "brain: $_" }
        Write-Report "brain build: exit $LASTEXITCODE, $([int]((Get-Date) - $tb).TotalMinutes) min"
    }
    if (-not $NoPreload) {
        & pwsh -NoProfile -File (Join-Path $pipoS 'preload.ps1') 2>&1 | ForEach-Object { Write-Report "preload: $_" }
    }
    Remove-Item $lock -EA 0
}
