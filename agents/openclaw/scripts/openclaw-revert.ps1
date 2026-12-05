# Switch OpenClaw back to LM Studio's qwen3.5-4b and undo the prompt trim.
# Then load the model in LM Studio:  lms load qwen3.5-4b
$ErrorActionPreference = 'Stop'
$dir = Join-Path (Split-Path $PSScriptRoot) 'config'   # agents\openclaw\config
openclaw config patch --file (Join-Path $dir 'revert.patch.json5')
if ($LASTEXITCODE) { throw 'revert patch failed' }
openclaw config validate
Write-Host 'Reverted to lmstudio/qwen3.5-4b. Run: lms load qwen3.5-4b'
