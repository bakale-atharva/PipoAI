# Pipopiler configuration — single source of truth.
# Dot-source from other scripts:  . "$PSScriptRoot\config.ps1"
# Values marked TBD are filled in by phases 2 and 3.

$Pipo = [ordered]@{
    Root          = $PSScriptRoot
    ModelsDir     = Join-Path $PSScriptRoot 'models'
    KvCacheDir    = Join-Path $PSScriptRoot 'kvcache'
    LogsDir       = Join-Path $PSScriptRoot 'logs'
    BinDir        = Join-Path $PSScriptRoot 'bin'

    # Phase 2
    ModelRepo     = ''          # TBD: Hugging Face repo, e.g. <org>/<model>-GGUF
    ModelFile     = ''          # TBD: GGUF file name inside ModelsDir
    ModelSha256   = ''          # TBD: LFS oid from the HF API
    ServerExe     = ''          # TBD: llama-server.exe (LM Studio bundled or bin\)

    # Server
    Host          = '127.0.0.1'
    Port          = 8080
    CtxSize       = 65536
    Parallel      = 1
    BatchSize     = 2048
    UBatchSize    = 2048
    KvCacheType   = 'q8_0'      # drop to q4_0 if VRAM is short
    GpuLayers     = 99          # all dense layers on GPU

    # Phase 3 tuning
    NCpuMoe       = 99          # TBD: experts kept on CPU/mmap; lowered while VRAM < ~3.6 GB
    Threads       = 4           # TBD: generation threads, benchmark 4 / 6 / 8
    BatchThreads  = 8           # prompt eval uses all 8 threads

    # Phase 5
    SlotFile      = 'openclaw-prefix.bin'
}

$Pipo.ModelPath = if ($Pipo.ModelFile) { Join-Path $Pipo.ModelsDir $Pipo.ModelFile } else { '' }
