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
    # Qwen3.6-35B-A3B: 35B total / ~3B active MoE, tool calling, hybrid attention (small KV cache)
    ModelRepo     = 'ggml-org/Qwen3.6-35B-A3B-GGUF'
    ModelFile     = 'Qwen3.6-35B-A3B-Q4_K_M.gguf'   # 19.13 GB
    ModelSha256   = 'f4ffe03c9139e6a905a5d346f77d9fabdd179367c3280dfd005d1e75ca5ed8c8'
    # Official llama.cpp CUDA 13.5 build (LM Studio's bundled exe can't run standalone).
    # Fetch: gh release download b12973 --repo ggml-org/llama.cpp -p 'llama-b12973-bin-win-cuda-13.5-x64.zip' -p 'cudart-llama-bin-win-cuda-13.5-x64.zip'
    LlamaBuild    = 'b12973'
    ServerExe     = Join-Path $PSScriptRoot 'bin\llama-b12973\llama-server.exe'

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
