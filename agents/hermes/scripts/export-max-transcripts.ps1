# Export max's (OpenClaw) new conversations as short, readable transcripts for Hermes to
# learn from. Output: $HERMES_HOME\pipoai\inbox\openclaw\*.md  (machine-local, never committed)
# Usage: pwsh -File export-max-transcripts.ps1 [-Agent max] [-Days 3] [-MaxSessionChars 12000]
#                                              [-MaxTotalChars 60000] [-All] [-DryRun]
#  - Only events newer than the last export are written (state: pipoai\last-export.json).
#  - Sessions with no message from a real person (heartbeats, cron, empty) are skipped.
#  - Uses `openclaw sessions export-trajectory`, which redacts secrets and local paths.
#  - The caps keep one night's batch well inside the hard tier's context (48k tokens ~ 140k chars).
param(
    [string]$Agent = 'max',
    [int]$Days = 3,
    [int]$MaxSessionChars = 12000,
    [int]$MaxTotalChars = 60000,
    # Session keys to leave out. "explicit" sessions come from `openclaw agent --session-id`
    # (benchmarks and smoke tests in the Pipopiler experiments), not real use.
    # (and the long-context compaction test of 2026-12-07)
    [string]$ExcludeKey = ':explicit:|:diag-|:longctx-test',
    [switch]$All,      # ignore the saved state and re-export the whole window
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
if (-not $env:HERMES_HOME) { $env:HERMES_HOME = [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User') }
if (-not $env:HERMES_HOME) { throw 'HERMES_HOME is not set (expected C:\Users\nitin\.hermes)' }

$root  = Join-Path $env:HERMES_HOME 'pipoai'
$inbox = Join-Path $root 'inbox\openclaw'
$work  = Join-Path $root 'work'                     # export-trajectory writes under <work>\.openclaw\
$stateFile = Join-Path $root 'last-export.json'
New-Item -ItemType Directory -Force $inbox, $work | Out-Null

$state = @{}
if ((Test-Path $stateFile) -and -not $All) {
    (Get-Content $stateFile -Raw | ConvertFrom-Json -AsHashtable).GetEnumerator() | ForEach-Object { $state[$_.Key] = $_.Value }
}

function Limit-Text([string]$s, [int]$n) {
    if (-not $s) { return '' }
    $s = ($s -replace "`r", '').Trim()
    if ($s.Length -le $n) { return $s }
    $s.Substring(0, $n) + " …[+$($s.Length - $n) chars]"
}
function Get-Text($content) {       # message content is a string or a list of parts
    if ($content -is [string]) { return $content }
    (@($content) | Where-Object { $_.type -eq 'text' } | ForEach-Object { $_.text }) -join "`n"
}
function ConvertTo-SafeName([string]$s) { ($s -replace '[^A-Za-z0-9._-]+', '-').Trim('-') }

$cutoff = [DateTimeOffset]::UtcNow.AddDays(-$Days).ToUnixTimeMilliseconds()
$list = openclaw sessions --agent $Agent --json --limit all 2>$null | Out-String | ConvertFrom-Json
if (-not $list) { throw "openclaw sessions --agent $Agent returned nothing" }
$todo = @($list.sessions | Where-Object {
    $_.updatedAt -ge $cutoff -and (-not $ExcludeKey -or $_.key -notmatch $ExcludeKey) -and (-not $state[$_.sessionId] -or $_.updatedAt -gt $state[$_.sessionId].updatedAt)
} | Sort-Object updatedAt)

$written = 0; $totalChars = 0; $skipped = 0
foreach ($s in $todo) {
    if ($totalChars -ge $MaxTotalChars) { Write-Host "total cap reached; $($todo.Count - $written - $skipped) session(s) wait for the next run"; break }
    $lastSeq = if ($state[$s.sessionId]) { [int]$state[$s.sessionId].seq } else { 0 }
    $outName = ConvertTo-SafeName ("x-" + $s.sessionId)
    $exp = openclaw sessions export-trajectory --agent $Agent --session-key $s.key --workspace $work --output $outName --json 2>$null |
        Out-String | ConvertFrom-Json
    if (-not $exp.outputDir) { Write-Warning "export failed for $($s.key)"; continue }
    $events = Join-Path $exp.outputDir 'events.jsonl'

    $lines = [System.Collections.Generic.List[string]]::new(); $people = 0; $maxSeq = $lastSeq
    foreach ($l in [IO.File]::ReadLines($events)) {
        # cheap prefilter: only conversation events from the transcript itself
        if ($l -notmatch '"source":"transcript"' -or
            $l -notmatch '"type":"(user\.message|assistant\.message|tool\.call|tool\.result|session\.compaction)"') { continue }
        $e = $l | ConvertFrom-Json -Depth 30
        if ($e.seq -le $lastSeq) { continue }
        if ($e.seq -gt $maxSeq) { $maxSeq = $e.seq }
        $ts = ([datetime]$e.ts).ToLocalTime().ToString('MM-dd HH:mm')
        switch ($e.type) {
            'user.message' {
                $m = $e.data.message
                # direct chats mark a person as provenance.kind=external_user; Discord/Telegram
                # channel messages carry no provenance at all. Anything else is the system.
                if (-not $m.provenance.kind -or $m.provenance.kind -eq 'external_user') { $people++ }
                $lines.Add("**[$ts] User:** $(Limit-Text (Get-Text $m.content) 1500)")
            }
            'assistant.message' {
                $t = Get-Text $e.data.message.content          # thinking parts are dropped
                if ($t.Trim()) { $lines.Add("**[$ts] $Agent :** $(Limit-Text $t 1500)") }
            }
            'tool.call' {
                $args_ = $e.data.arguments | ConvertTo-Json -Depth 6 -Compress
                $lines.Add("→ tool ``$($e.data.name)`` $(Limit-Text $args_ 300)")
            }
            'tool.result' {
                $m = $e.data.message; $d = $m.details
                $flag = if ($m.isError -or ($d.exitCode -and $d.exitCode -ne 0)) { " **[FAILED exit=$($d.exitCode)]**" } else { '' }
                $lines.Add("← ``$($m.toolName)``$flag $(Limit-Text (Get-Text $m.content) 400)")
            }
            'session.compaction' { $lines.Add("_(earlier turns compacted: $(Limit-Text $e.data.summary 400))_") }
        }
    }
    Remove-Item $exp.outputDir -Recurse -Force -EA 0          # raw bundles are large (MBs); keep only the digest
    $state[$s.sessionId] = @{ seq = $maxSeq; updatedAt = $s.updatedAt; key = $s.key }

    if ($people -eq 0) { $skipped++; continue }               # heartbeat / cron / no human
    $body = $lines -join "`n`n"
    if ($body.Length -gt $MaxSessionChars) {                   # keep the most recent part
        $tail = $body.Substring($body.Length - $MaxSessionChars)
        $cut = $tail.IndexOf("`n`n"); if ($cut -ge 0) { $tail = $tail.Substring($cut + 2) }   # start on a whole entry
        $body = "_(older part of this session cut; $($body.Length - $tail.Length) chars)_`n`n" + $tail
    }
    $when = [DateTimeOffset]::FromUnixTimeMilliseconds($s.updatedAt).LocalDateTime
    $head = "# max session ``$($s.key)```n`n- updated: $($when.ToString('yyyy-MM-dd HH:mm'))`n- model: $($s.model)`n- new events since last export: from seq $($lastSeq + 1)`n"
    $file = Join-Path $inbox ("{0}-{1}.md" -f $when.ToString('yyyyMMdd-HHmm'), (ConvertTo-SafeName $s.key))
    if ($DryRun) { Write-Host "would write $file ($($body.Length) chars, $people message(s) from a person)" }
    else { Set-Content -Path $file -Value ($head + "`n" + $body) -Encoding utf8 }
    $written++; $totalChars += $body.Length
}

# keep the inbox to the window, so the nightly batch stays small
Get-ChildItem $inbox -Filter *.md | Where-Object LastWriteTime -lt (Get-Date).AddDays(-$Days) | ForEach-Object {
    if ($DryRun) { Write-Host "would prune $($_.Name)" } else { Remove-Item $_.FullName }
}
if (-not $DryRun) { $state | ConvertTo-Json -Depth 4 | Set-Content $stateFile -Encoding utf8 }
Write-Host "sessions checked: $($todo.Count); transcripts written: $written ($totalChars chars); skipped (no person): $skipped; inbox: $inbox"
