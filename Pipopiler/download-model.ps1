# Resumable model download + SHA256 verification.
# Usage:  pwsh -File download-model.ps1 [-VerifyOnly]
#         pwsh -File download-model.ps1 -Repo <hf repo> -File <gguf> -Sha256 <oid>   (download another model)
param([switch]$VerifyOnly, [string]$Repo = '', [string]$File = '', [string]$Sha256 = '')
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"
if ($Repo) { $Pipo.ModelRepo = $Repo }
if ($File) { $Pipo.ModelFile = $File; $Pipo.ModelPath = Join-Path $Pipo.ModelsDir $File }
if ($Sha256) { $Pipo.ModelSha256 = $Sha256 }

if (-not $Pipo.ModelRepo -or -not $Pipo.ModelFile) { throw 'Set ModelRepo and ModelFile in config.ps1' }
New-Item -ItemType Directory -Force $Pipo.ModelsDir | Out-Null
$dest = $Pipo.ModelPath
$url  = "https://huggingface.co/$($Pipo.ModelRepo)/resolve/main/$($Pipo.ModelFile)"

if (-not $VerifyOnly) {
    for ($try = 1; $try -le 20; $try++) {
        Write-Host "[$(Get-Date -f HH:mm:ss)] download attempt $try -> $dest"
        # -C - resumes a partial file; --retry handles transient network errors
        & curl.exe -L --fail -C - --retry 5 --retry-delay 10 --speed-limit 1024 --speed-time 120 -o $dest $url
        if ($LASTEXITCODE -eq 0) { break }
        Write-Host "curl exit $LASTEXITCODE, retrying in 15 s"
        Start-Sleep 15
    }
    if ($LASTEXITCODE -ne 0) { throw "download failed after retries (curl exit $LASTEXITCODE)" }
}

if (-not $Pipo.ModelSha256) { Write-Host 'No ModelSha256 set; skipping verification'; exit 0 }
Write-Host "[$(Get-Date -f HH:mm:ss)] hashing $dest ..."
$hash = (Get-FileHash -Algorithm SHA256 $dest).Hash.ToLower()
if ($hash -ne $Pipo.ModelSha256.ToLower()) {
    Write-Host "SHA256 MISMATCH: got $hash, expected $($Pipo.ModelSha256)"
    exit 2
}
Write-Host "SHA256 OK ($hash)  size $([math]::Round((Get-Item $dest).Length/1GB,2)) GB"
