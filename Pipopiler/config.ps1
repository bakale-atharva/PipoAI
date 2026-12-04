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
    # Default: Q4_K_M (19.13 GB): faster replies (1.9-2.2 tok/s); cold OpenClaw prompt ~4.0 min.
    ModelRepo     = 'ggml-org/Qwen3.6-35B-A3B-GGUF'
    ModelFile     = 'Qwen3.6-35B-A3B-Q4_K_M.gguf'
    ModelSha256   = 'f4ffe03c9139e6a905a5d346f77d9fabdd179367c3280dfd005d1e75ca5ed8c8'
    # Alternative (2.6 min cold start, ~25% slower replies): start.ps1 -ModelFile Qwen3.6-35B-A3B-UD-IQ4_XS.gguf
    #   repo unsloth/Qwen3.6-35B-A3B-GGUF, sha256 649d7508507b84638732c4f52c24c8b15843c6dca2f3ff793ae07c14a67ebbb3
    # Official llama.cpp CUDA 13.5 build (LM Studio's bundled exe can't run standalone).
    # Fetch: gh release download b12973 --repo ggml-org/llama.cpp -p 'llama-b12973-bin-win-cuda-13.5-x64.zip' -p 'cudart-llama-bin-win-cuda-13.5-x64.zip'
    LlamaBuild    = 'b12973'
    ServerExe     = Join-Path $PSScriptRoot 'bin\llama-b12973\llama-server.exe'

    # Server
    ModelAlias    = 'qwen3.6-35b-a3b'   # model id OpenClaw will request
    Host          = '127.0.0.1'
    Port          = 8080
    CtxSize       = 65536
    Parallel      = 1
    BatchSize     = 4096        # tuned: 4096 = +34% prompt speed vs 2048; 8192 starves RAM
    UBatchSize    = 4096
    KvCacheType   = 'q8_0'      # drop to q4_0 if VRAM is short
    GpuLayers     = 99          # all dense layers on GPU
    # Hybrid (recurrent) layers can only rewind to saved checkpoints. Default spacing is
    # >= 8192 tokens, so a new session sharing ~8.7k tokens could reuse only ~4.8k.
    CheckpointMinStep = 512
    CtxCheckpoints    = 24
    CacheRamMiB       = 1024    # host-RAM prompt cache; default 8192 MiB competes with expert pages
    # CPU weight repacking copies the experts out of the mmap into ~7 GB of private memory,
    # which Windows then pages to the pagefile -> no real file streaming. Keep it off.
    Repack            = $false
    NoHost            = $false  # --no-host tested: no effect on speed or memory

    # Phase 3 tuning
    NCpuMoe       = 99          # tuned: all experts on CPU/mmap; dense+KV already use 3.75 of 4 GB VRAM
    Threads       = 6           # tuned: 6 beat 4 and 8 for generation
    BatchThreads  = 8           # prompt eval uses all 8 threads

    # Phase 5
    SlotFile      = 'openclaw-prefix.bin'
    EmbeddingModel = 'text-embedding-nomic-embed-text-v1.5'   # LM Studio, for OpenClaw memory search
}

$Pipo.ModelPath = if ($Pipo.ModelFile) { Join-Path $Pipo.ModelsDir $Pipo.ModelFile } else { '' }
