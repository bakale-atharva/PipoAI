# Pipopiler configuration — single source of truth.
# Dot-source from other scripts:  . "$PSScriptRoot\config.ps1"

$Pipo = [ordered]@{
    # scripts live in Pipopiler\scripts\; data folders stay at the Pipopiler root
    Root          = Split-Path $PSScriptRoot
    ModelsDir     = Join-Path (Split-Path $PSScriptRoot) 'models'
    KvCacheDir    = Join-Path (Split-Path $PSScriptRoot) 'kvcache'
    LogsDir       = Join-Path (Split-Path $PSScriptRoot) 'logs'
    BinDir        = Join-Path (Split-Path $PSScriptRoot) 'bin'

    # Official llama.cpp CUDA 13.5 build (LM Studio's bundled exe can't run standalone).
    # Fetch: gh release download b12973 --repo ggml-org/llama.cpp -p 'llama-b12973-bin-win-cuda-13.5-x64.zip' -p 'cudart-llama-bin-win-cuda-13.5-x64.zip'
    LlamaBuild    = 'b12973'
    OfficialExe   = Join-Path (Split-Path $PSScriptRoot) 'bin\llama-b12973\llama-server.exe'
    # Experiment 5 (experiments/05-expert-preread): a copy of the official folder with our patched
    # ggml-cpu-icelake.dll, which pre-reads the experts the router picked in large pieces.
    # +46% generation on the hard model, identical output. Built by experiments/05-expert-preread/build.ps1.
    # Revert: ServerExe = OfficialExe and PreRead = $false, then restart (scripts\stop-all + start-all).
    ServerExe     = Join-Path (Split-Path $PSScriptRoot) 'bin\llama-b12973-preread\llama-server.exe'
    PreRead       = $true       # sets PIPO_PREREAD=1 for the servers start.ps1 launches
    # Phase C2 (.plans/BRAINVIEW.md): the same DLL writes each layer's picked experts to the shared
    # ring Local\PipoExpertTrace for the brain probe. Observation only. Revert: $false, then restart.
    Trace         = $true       # sets PIPO_TRACE=1 for the servers start.ps1 launches

    # Router (phase 7): one llama-server process; each model runs as a child process,
    # loaded when a request names it. --models-max 1 keeps only one model in VRAM/RAM.
    Host          = '127.0.0.1'
    Port          = 8080
    ModelsMax     = 1
    DefaultModel  = 'qwen3.5-4b'   # loaded at startup; OpenClaw's default ("fast")

    # Shared by every model (passed on the router command line; children inherit them).
    # Parallel is the default slot count per model; it's written into each model's preset
    # section (a model can override it with its own Parallel), not the command line, because
    # command-line flags beat preset values.
    Parallel      = 1
    GpuLayers     = 99          # all dense layers on GPU
    Threads       = 6           # phase 3: 6 beat 4 and 8 for generation
    BatchThreads  = 8           # prompt eval uses all 8 threads
    CacheRamMiB   = 1024        # host-RAM prompt cache; default 8192 MiB competes with expert pages
    # CPU weight repacking copies the experts out of the mmap into private memory that
    # Windows then pages to the pagefile -> no real file streaming. Keep it off.
    Repack        = $false

    # OpenClaw memory-search embeddings: a separate, CPU-only llama-server (~0.2 GB RAM, no VRAM)
    # instead of LM Studio (its GUI cost ~2.4 GB of RAM). Same nomic model file LM Studio downloaded.
    EmbedPort     = 8081
    EmbedAlias    = 'nomic-embed-text-v1.5'
    EmbedPath     = 'D:\.lmstudio\models\second-state\Nomic-embed-text-v1.5-Embedding-GGUF\nomic-embed-text-v1.5-Q8_0.gguf'
}

# Per-model settings. The key is the model id OpenClaw requests (and the router section name).
#   NCpuMoe 99 = all MoE experts stay in the mmap and stream from the SSD; 0 = whole model on GPU.
#   Extra = additional llama-server flags for that model, as INI key = value.
$Pipo.Models = [ordered]@{
    # Fast tier. Phi-4-mini was planned but failed the gate (0/6 tool calls: llama.cpp only has a
    # "Generic" tool format for Phi, and it answered in prose). Qwen3.5-4B: 6/6, ~49 tok/s, ~1750 tok/s prompt.
    # Already on disk via LM Studio. Hybrid attention like Qwen3.6: no --cache-reuse, dense checkpoints instead.
    'qwen3.5-4b' = [ordered]@{
        Tier = 'fast'; Repo = 'lmstudio-community/Qwen3.5-4B-GGUF'; File = 'Qwen3.5-4B-Q4_K_M.gguf'
        Path = 'D:\.lmstudio\models\lmstudio-community\Qwen3.5-4B-GGUF\Qwen3.5-4B-Q4_K_M.gguf'
        Sha256 = ''
        # 64k with a q4_0 KV cache takes the same VRAM as 32k/q8 (only 1 in 4 layers keeps a KV cache).
        # OpenClaw's ~10k prompt + tool results overflowed a 32k window (21k budget) in testing.
        Ctx = 65536; NCpuMoe = 0; KvType = 'q4_0'; Batch = 2048; UBatch = 512
        # 2 slots (2026-12-06): slot 0 = max (OpenClaw sends id_slot 0), slot 1 = Hermes (id_slot 1),
        # so neither one's turn wipes the other's prompt cache. Both share ONE 64k KV pool
        # (kv-unified) - two separate 64k caches don't fit in 4 GB - so max's budget is ~44k
        # (llamacpp.patch.json5) to leave ~20k for Hermes. no-cache-idle-slots: don't evict an idle
        # slot to the 1 GB host cache when the other starts (max's ~1.1 GB cache wouldn't fit).
        Parallel = 2
        Extra = [ordered]@{ 'checkpoint-min-step' = 512; 'ctx-checkpoints' = 24
                            'kv-unified' = 'true'; 'no-cache-idle-slots' = 'true' }
    }
    'qwen3-coder-30b-a3b' = [ordered]@{
        # Experiment 6 (experiments/06-smaller-quants): UD-IQ3_XXS (12.0 GB) generated ~85% faster than
        # UD-Q4_K_XL (16.5 GB; 1.81 vs 0.98 tok/s) and read prompts ~27% faster, same 6/6 code questions
        # and 4/4 tool calls. Old file (deleted 2026-12-05; re-download to revert): same Repo,
        # File 'Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL.gguf', Sha256 '2841aa314d916434860cfb8990347528dcdfe5c350dbcb9d1461dbee88ff2533'.
        Tier = 'code'; Repo = 'unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF'; File = 'Qwen3-Coder-30B-A3B-Instruct-UD-IQ3_XXS.gguf'
        Sha256 = 'd6b85d2b6633c55be3751848acc74fab40d28d93b27dabacd96ceabe10962057'
        # Standard attention: the KV cache grows with context. 64k/q8 (~3 GB) spilled out of VRAM
        # into shared RAM: 16 tok/s prompt, 0.48 gen. 32k/q4 fits (3.1 GB peak): 87 / 1.3 tok/s.
        Ctx = 32768; NCpuMoe = 99; KvType = 'q4_0'; Batch = 4096; UBatch = 4096
        Extra = [ordered]@{ 'cache-reuse' = 256 }   # standard attention: prefix shifting works
    }
    # Hard tier (the phase 1-6 model). Phase 7 planned gpt-oss-20b here, but on this laptop it read
    # prompts ~2x faster (~105 tok/s) yet generated 2-3x slower (0.9-1.1 vs 1.8-3.4 tok/s), even at
    # 32k ctx or ub 2048 (SSD-bound, ~700 MB/s reads while generating). gpt-oss was removed.
    'qwen3.6-35b-a3b' = [ordered]@{
        # Experiment 6 (experiments/06-smaller-quants): UD-IQ3_XXS (12.3 GB) generated ~2x faster than
        # Q4_K_M (19.1 GB) and read prompts 2x faster, with the same 6/6 reasoning and 4/4 tool calls.
        # Old file (deleted 2026-12-05; re-download to revert): Repo 'ggml-org/Qwen3.6-35B-A3B-GGUF', File 'Qwen3.6-35B-A3B-Q4_K_M.gguf',
        # Sha256 'f4ffe03c9139e6a905a5d346f77d9fabdd179367c3280dfd005d1e75ca5ed8c8'.
        Tier = 'hard'; Repo = 'unsloth/Qwen3.6-35B-A3B-GGUF'; File = 'Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf'
        Sha256 = '9c964e657212fea1f24905dd7b0a89b82fd807d19fab0b41da14251b07b88fbe'
        # Experiment 4 (experiments/04-ram-headroom): a shorter context leaves experts more RAM.
        # 48k + q4_0 KV generated +17% vs 64k/q8 (more when RAM is tight) and keeps ~25k tokens
        # for conversation after OpenClaw's ~23k system prompt. 32k was faster (+23-60%) but too small.
        # 2026-12-05: raised to 64k + q4_0 KV so Hermes can use it (Hermes refuses windows under
        # 64k). Not re-benchmarked: experiment 4 measured 64k/q4_0 at +30% vs 64k/q8_0 on the old
        # Q4_K_M; expect generation a little below the 48k setting when RAM is tight.
        Ctx = 65536; NCpuMoe = 99; KvType = 'q4_0'; Batch = 4096; UBatch = 4096
        # hybrid recurrent layers: no --cache-reuse; dense checkpoints so new sessions reuse the prefix
        Extra = [ordered]@{ 'checkpoint-min-step' = 512; 'ctx-checkpoints' = 24 }
    }
}

foreach ($m in $Pipo.Models.Values) { if (-not $m.Path) { $m.Path = Join-Path $Pipo.ModelsDir $m.File } }
function Get-PipoModel([string]$Id) {
    if (-not $Id) { $Id = $Pipo.DefaultModel }
    # accept a tier name too (fast / hard / code / max)
    $hit = $Pipo.Models.Keys | ? { $_ -eq $Id -or $Pipo.Models[$_].Tier -eq $Id } | Select -First 1
    if (-not $hit) { throw "unknown model '$Id' (known: $($Pipo.Models.Keys -join ', '))" }
    $hit
}
# Saved prompt cache file per model (always slot 0 = max's conversation).
function Get-PipoSlotFile([string]$Id) { "openclaw-$Id.bin" }
# True when any slot of model $Id is mid-reply (the fast model has 2 slots: max and Hermes).
# -OnError: what to answer when /slots doesn't reply. llama-server answers /slots between batches,
# so on a demoted model (one 512-token batch can take >10 s) the call times out *because* it's busy.
# Callers that would interrupt a request (the demotion reload) pass $true; wait loops keep $false.
function Test-PipoBusy([string]$Id, [bool]$OnError = $false) {
    if (-not $Id) { return $false }
    try { [bool](@(Invoke-RestMethod "http://$($Pipo.Host):$($Pipo.Port)/slots?model=$([uri]::EscapeDataString($Id))" -TimeoutSec 10) | ? is_processing) }
    catch { $OnError }
}

# download-model.ps1 defaults to the default model.
$_d = $Pipo.Models[$Pipo.DefaultModel]
$Pipo.ModelRepo = $_d.Repo; $Pipo.ModelFile = $_d.File; $Pipo.ModelSha256 = $_d.Sha256; $Pipo.ModelPath = $_d.Path
