# Tool-calling smoke test through the router: does the model emit a valid OpenAI tool call?
# Usage: pwsh -File tool-test.ps1 [-Model fast|hard|code|<id>] [-Runs 5]
# Three prompts are cycled: one needs get_weather, one needs read_file, one needs both
# (first call only checked). A run passes when the first tool call names the right tool
# and its arguments parse as JSON with the required field.
param([string]$Model = '', [int]$Runs = 5)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"
$id = Get-PipoModel $Model
$base = "http://$($Pipo.Host):$($Pipo.Port)"

$tools = @(
    @{ type = 'function'; function = @{ name = 'get_weather'; description = 'Current weather for a city'
        parameters = @{ type = 'object'; properties = @{ city = @{ type = 'string'; description = 'City name' } }; required = @('city') } } },
    @{ type = 'function'; function = @{ name = 'read_file'; description = 'Read a text file from the workspace'
        parameters = @{ type = 'object'; properties = @{ path = @{ type = 'string'; description = 'Relative file path' } }; required = @('path') } } }
)
$cases = @(
    @{ q = 'What is the weather in Pune right now?'; tool = 'get_weather'; field = 'city' },
    @{ q = 'Show me what is inside notes/todo.md'; tool = 'read_file'; field = 'path' },
    @{ q = 'Is it raining in Tokyo? Use the tool.'; tool = 'get_weather'; field = 'city' }
)

$pass = 0
for ($i = 0; $i -lt $Runs; $i++) {
    $c = $cases[$i % $cases.Count]
    $body = @{ model = $id; max_tokens = 1024; tools = $tools; reasoning_effort = 'low'
        messages = @(@{ role = 'system'; content = 'You are a helpful assistant. Use the provided tools when they are needed.' },
                     @{ role = 'user'; content = $c.q }) } | ConvertTo-Json -Depth 12
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $ok = $false; $detail = ''
    try {
        $r = Invoke-RestMethod "$base/v1/chat/completions" -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 1800
        $tc = $r.choices[0].message.tool_calls
        if ($tc) {
            $f = $tc[0].function
            $a = $f.arguments | ConvertFrom-Json
            $ok = ($f.name -eq $c.tool) -and $a.($c.field)
            $detail = "$($f.name)($($f.arguments))"
        } else { $detail = 'no tool call: ' + (($r.choices[0].message.content -replace '\s+', ' ') -replace '^(.{80}).*', '$1...') }
    } catch { $detail = "error: $($_.ErrorDetails.Message) $_" }
    if ($ok) { $pass++ }
    "{0} run {1}: {2}  {3,5:N1}s  {4}" -f $id, ($i + 1), $(if ($ok) { 'PASS' } else { 'FAIL' }), $sw.Elapsed.TotalSeconds, $detail
}
"$id tool calls: $pass/$Runs passed"
