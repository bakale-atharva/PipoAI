# A/B benchmark: llama-server prompt pass with and without the prefetcher.
# Usage: pwsh -File ab_test.ps1 [-Depths 0,1,2,0] [-PromptTokens 2000]
param([int[]]$Depths = @(0, 1, 2, 0), [int]$PromptTokens = 2000, [int]$GenTokens = 32)
$P = Join-Path (Split-Path (Split-Path $PSScriptRoot)) 'Pipopiler\scripts'   # experiments\01-prefetcher -> PipoAI root
. "$P\config.ps1"
$base = "http://$($Pipo.Host):$($Pipo.Port)"
foreach ($d in $Depths) {
    while ((Invoke-RestMethod "$base/slots")[0].is_processing) { Start-Sleep 5 }   # don't collide with real chats
    $pf = $null
    if ($d -gt 0) {
        $pf = Start-Process python -ArgumentList '-I', "$PSScriptRoot\prefetcher.py", '--model', $Pipo.ModelPath,
              '--pid-file', "$($Pipo.LogsDir)\server.pid", '--depth', $d, '--log', "$($Pipo.LogsDir)\prefetcher-ab.log" `
              -WindowStyle Hidden -PassThru
        Start-Sleep 3
    }
    $r = pwsh -NoProfile -File "$P\bench.ps1" -PromptTokens $PromptTokens -GenTokens $GenTokens -Label "prefetch depth=$d" 2>&1
    $r | Select-String 'Label|PromptTokS|GenTokS|AvgDisk|PeakDisk' | % Line
    if ($pf) { Stop-Process -Id $pf.Id -Force -EA 0 }
    ''
}
