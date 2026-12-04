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
| 2. Model download and runtime check | done (model SHA256 verified) |
| 3. Streaming server and tuning | done |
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

Measured 2026-12-04 with `bench.ps1`. All runs keep every expert on the CPU side, memory-mapped from the SSD (`--n-cpu-moe 99`). The dense layers and KV cache already use 3.75 of the 4 GB VRAM, so there's no room to put experts on the GPU.

| Config | Prompt tokens | Prompt tok/s | Gen tok/s | Avg SSD read MB/s | Min free RAM MB | Peak VRAM MB |
|---|---|---|---|---|---|---|
| t=4, ub=2048, KV q8_0 | 2,684 | 41.6 | 2.25 | 454 | 31 | 3,777 |
| **t=6**, ub=2048, KV q8_0 | 2,684 | 42.4 | **2.78** | 512 | 15 | 3,803 |
| t=8, ub=2048, KV q8_0 | 2,684 | 39.1 | 2.48 | 476 | 135 | 3,801 |
| t=4, ub=2048, KV q4_0 | 2,684 | 38.8 | 1.97 | 406 | 12 | 3,481 |
| t=6, ub=2048, KV q8_0 | 11,022 | 53.0 | 2.58 | 419 | 43 | 3,806 |
| **t=6, ub=4096, KV q8_0** ✅ | 11,022 | **71.0** | 1.84 | 331 | 5 | 3,808 |
| t=6, ub=4096, KV q4_0 | 11,022 | 70.4 | 2.31 | 313 | 41 | 3,803 |
| t=6, ub=8192, KV q8_0 | 11,022 | 51.4 | 0.75 | 270 | 4 | 3,852 |

**Chosen:** `-t 6 -tb 8 -ub 4096 -b 4096 -ctk/-ctv q8_0 --n-cpu-moe 99`, 64k context.

**What the numbers show**
- **Streaming works.** The SSD reads 300–500 MB/s during inference while free RAM sits near zero. Windows pages experts in and out of the 19 GB file as they're needed.
- **Prompt reading is SSD-bound.** Every micro-batch re-reads all the experts, so a bigger batch means fewer passes over the file: 4096 is 34% faster than 2048. 8192 needs a compute buffer big enough to squeeze RAM until generation collapses.
- **Generation runs at about 1.8–2.8 tok/s.** It varies with how much of the hot expert set happens to still be in RAM, so free RAM is the main lever.
- **Rough agent cost.** A full ~25k-token OpenClaw prompt takes about 6 minutes to read cold. Phase 5's saved prompt cache is what makes later sessions faster.
- **Quick sanity check.** A chat request replying "pong" took 55 s end to end, including the model's reasoning tokens.

**Server notes**
- `--cache-reuse` isn't supported for this hybrid-attention model, so it's left out. Plain prefix caching still applies.
- `start.ps1` launches the server detached through WMI. With `Start-Process -Redirect*`, the server inherits the caller's pipes and blocks it.

## Revert

Run `openclaw-revert.ps1` (phase 4). It switches OpenClaw back to `lmstudio/qwen3.5-4b`.
