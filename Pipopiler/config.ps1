# Pipopiler configuration — single source of truth.
# Dot-source from other scripts:  . "$PSScriptRoot\config.ps1"

$Pipo = [ordered]@{
    Root          = $PSScriptRoot
    ModelsDir     = Join-Path $PSScriptRoot 'models'
    KvCacheDir    = Join-Path $PSScriptRoot 'kvcache'
    LogsDir       = Join-Path $PSScriptRoot 'logs'
    BinDir        = Join-Path $PSScriptRoot 'bin'

    # Official llama.cpp CUDA 13.5 build (LM Studio's bundled exe can't run standalone).
    # Fetch: gh release download b12973 --repo ggml-org/llama.cpp -p 'llama-b12973-bin-win-cuda-13.5-x64.zip' -p 'cudart-llama-bin-win-cuda-13.5-x64.zip'
    LlamaBuild    = 'b12973'
    ServerExe     = Join-Path $PSScriptRoot 'bin\llama-b12973\llama-server.exe'

    # Router (phase 7): one llama-server process; each model runs as a child process,
    # loaded when a request names it. --models-max 1 keeps only one model in VRAM/RAM.
    Host          = '127.0.0.1'
    Port          = 8080
    ModelsMax     = 1
    DefaultModel  = 'phi-4-mini'   # loaded at startup; OpenClaw's default ("fast")

    # Shared by every model (passed on the router command line; children inherit them).
    Parallel      = 1
    GpuLayers     = 99          # all dense layers on GPU
    Threads       = 6           # phase 3: 6 beat 4 and 8 for generation
    BatchThreads  = 8           # prompt eval uses all 8 threads
    CacheRamMiB   = 1024        # host-RAM prompt cache; default 8192 MiB competes with expert pages
    # CPU weight repacking copies the experts out of the mmap into private memory that
    # Windows then pages to the pagefile -> no real file streaming. Keep it off.
    Repack        = $false

    # Phase 5
    EmbeddingModel = 'text-embedding-nomic-embed-text-v1.5'   # LM Studio, for OpenClaw memory search
}

# Per-model settings. The key is the model id OpenClaw requests (and the router section name).
#   NCpuMoe 99 = all MoE experts stay in the mmap and stream from the SSD; 0 = whole model on GPU.
#   Extra = additional llama-server flags for that model, as INI key = value.
$Pipo.Models = [ordered]@{
    'phi-4-mini' = [ordered]@{
        Tier = 'fast'; Repo = 'unsloth/Phi-4-mini-instruct-GGUF'; File = 'Phi-4-mini-instruct-Q4_K_M.gguf'
        Sha256 = '88c00229914083cd112853aab84ed51b87bdf6b9ce42f532d8c85c7c63b1730a'
        Ctx = 24576; NCpuMoe = 0; KvType = 'q8_0'; Batch = 2048; UBatch = 1024
        Extra = [ordered]@{ 'cache-reuse' = 256 }
    }
    'gpt-oss-20b' = [ordered]@{
        Tier = 'hard'; Repo = 'ggml-org/gpt-oss-20b-GGUF'; File = 'gpt-oss-20b-MXFP4.gguf'
        Sha256 = '27cd6c432c7672cb812a92f611cf3ba7bbc35928262bb1e1253ff4ee6ae35901'
        Ctx = 65536; NCpuMoe = 99; KvType = 'q8_0'; Batch = 4096; UBatch = 4096
        # sliding-window attention: rewind only to checkpoints, so keep them dense
        Extra = [ordered]@{ 'checkpoint-min-step' = 512; 'ctx-checkpoints' = 24 }
    }
    'qwen3-coder-30b-a3b' = [ordered]@{
        Tier = 'code'; Repo = 'unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF'; File = 'Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL.gguf'
        Sha256 = '2841aa314d916434860cfb8990347528dcdfe5c350dbcb9d1461dbee88ff2533'
        Ctx = 65536; NCpuMoe = 99; KvType = 'q8_0'; Batch = 4096; UBatch = 4096
        Extra = [ordered]@{ 'cache-reuse' = 256 }   # standard attention: prefix shifting works
    }
    # Phase 1-6 model. Kept until the new tiers pass testing, then deleted.
    'qwen3.6-35b-a3b' = [ordered]@{
        Tier = 'max'; Repo = 'ggml-org/Qwen3.6-35B-A3B-GGUF'; File = 'Qwen3.6-35B-A3B-Q4_K_M.gguf'
        Sha256 = 'f4ffe03c9139e6a905a5d346f77d9fabdd179367c3280dfd005d1e75ca5ed8c8'
        Ctx = 65536; NCpuMoe = 99; KvType = 'q8_0'; Batch = 4096; UBatch = 4096
        # hybrid recurrent layers: no --cache-reuse; dense checkpoints so new sessions reuse the prefix
        Extra = [ordered]@{ 'checkpoint-min-step' = 512; 'ctx-checkpoints' = 24 }
    }
}

foreach ($m in $Pipo.Models.Values) { $m.Path = Join-Path $Pipo.ModelsDir $m.File }
function Get-PipoModel([string]$Id) {
    if (-not $Id) { $Id = $Pipo.DefaultModel }
    # accept a tier name too (fast / hard / code / max)
    $hit = $Pipo.Models.Keys | ? { $_ -eq $Id -or $Pipo.Models[$_].Tier -eq $Id } | Select -First 1
    if (-not $hit) { throw "unknown model '$Id' (known: $($Pipo.Models.Keys -join ', '))" }
    $hit
}
# Saved prompt cache file per model.
function Get-PipoSlotFile([string]$Id) { "openclaw-$Id.bin" }

# download-model.ps1 defaults to the default model.
$_d = $Pipo.Models[$Pipo.DefaultModel]
$Pipo.ModelRepo = $_d.Repo; $Pipo.ModelFile = $_d.File; $Pipo.ModelSha256 = $_d.Sha256; $Pipo.ModelPath = $_d.Path
