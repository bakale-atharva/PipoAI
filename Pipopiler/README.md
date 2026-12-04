# Pipopiler

Pipopiler runs a ~30B mixture-of-experts LLM on a laptop that has far less memory than the model needs. It keeps the hot parts in VRAM and RAM and streams the rest from an NVMe SSD on demand.

## How it works

1. **mmap, not load.** llama.cpp memory-maps the GGUF file, and Windows pages weights in from the SSD as they're touched. Cold pages get evicted. mlock stays **off**, so the OS can treat RAM as a cache.
2. **MoE means small reads.** A ~30B MoE model with ~3B active params reads about 1.5–2 GB of experts per token, not the whole ~17 GB file.
3. **Split placement.** Attention, shared layers and the KV cache sit on the GPU (`-ngl 99`). Expert tensors stay mmapped on the CPU side (`--n-cpu-moe N`) and stream from the SSD.
4. **Persistent prompt cache.** The KV cache for OpenClaw's ~25k-token fixed prompt is saved to `kvcache/` (`--slot-save-path`) and restored at boot, so new sessions skip recomputing it.

## Target hardware

| Part | Spec |
|---|---|
| CPU | Intel i5-11320H, 8 threads (4 cores with Hyper-Threading) |
| RAM | 8 GB |
| GPU | RTX 3050 Laptop, 4 GB VRAM |
| Disk | Samsung NVMe (PCIe), model files on `D:` |

## Layout

```
Pipopiler/
  config.ps1           # single source of truth for paths and tuning values
  download-model.ps1   # resumable download + SHA256 check        (phase 2)
  start.ps1 / stop.ps1 # llama-server with the streaming flags     (phase 3)
  bench.ps1            # prompt/gen tok/s, disk reads, RAM/VRAM     (phase 3)
  openclaw-apply.ps1   # point OpenClaw at the server               (phase 4)
  openclaw-revert.ps1  # go back to LM Studio qwen3.5-4b            (phase 4)
  warm-cache.ps1       # save/restore prompt KV cache               (phase 5)
  install-autostart.ps1                                             (phase 5)
  bin/ models/ kvcache/ logs/    # git-ignored, machine-local
```

## Status

| Phase | Status |
|---|---|
| 1. Repo scaffold and publish | done |
| 2. Model download and runtime check | runtime ready; model downloading |
| 3. Streaming server and tuning | todo |
| 4. OpenClaw integration | todo |
| 5. Prompt-cache persistence and autostart | todo |
| 6. Knowledge graph (optional) | decide after phase 3–5 numbers |

## Model and runtime

| | Choice | Why |
|---|---|---|
| Model | [`ggml-org/Qwen3.6-35B-A3B-GGUF`](https://huggingface.co/ggml-org/Qwen3.6-35B-A3B-GGUF), `Q4_K_M`, 19.13 GB | 35B total / ~3B active MoE; tool calling; hybrid attention keeps the KV cache small at 64k context |
| Server | llama.cpp `b12973`, Windows CUDA 13.5 build, in `bin/` | Has `--n-cpu-moe`, `--slot-save-path`, `--cache-reuse`. LM Studio's bundled `llama-server.exe` won't run outside LM Studio |

Set up a fresh machine with:

```powershell
pwsh -File download-model.ps1      # resumable; checks SHA256 against config.ps1
gh release download b12973 --repo ggml-org/llama.cpp -D bin\_dl -p 'llama-b12973-bin-win-cuda-13.5-x64.zip' -p 'cudart-llama-bin-win-cuda-13.5-x64.zip'
# extract both zips into bin\llama-b12973\
```

## Benchmarks

TBD (phase 3). Expected: generation at about 1–4 tok/s; the first prompt of a fresh session takes a few minutes.

## Revert

Run `openclaw-revert.ps1` (phase 4). It switches OpenClaw back to `lmstudio/qwen3.5-4b`.
