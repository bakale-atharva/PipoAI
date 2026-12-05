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
  scripts/
    config.ps1           # single source of truth for paths and tuning values
    download-model.ps1   # resumable download + SHA256 check        (phase 2)
    start.ps1 / stop.ps1 # router + embeddings servers              (phase 3, 7)
    bench.ps1            # prompt/gen tok/s, disk reads, RAM/VRAM     (phase 3)
    tool-test.ps1        # tool-call smoke test per model           (phase 7)
    openclaw-apply.ps1   # point OpenClaw at the server               (phase 4)
    openclaw-revert.ps1  # go back to LM Studio qwen3.5-4b            (phase 4)
    warm-cache.ps1       # save/restore prompt KV cache               (phase 5)
    pipopiler-service.ps1 / install-autostart.ps1                    (phase 5)
  openclaw/              # OpenClaw config patches
  prefetcher/            # expert prefetch experiment (no speed-up)
  bin/ models/ kvcache/ logs/    # git-ignored, machine-local
```

## Status

| Phase | Status |
|---|---|
| 1. Repo scaffold and publish | done |
| 2. Model download and runtime check | done (model SHA256 verified) |
| 3. Streaming server and tuning | done |
| 4. OpenClaw integration | done |
| 5. Prompt-cache persistence and autostart | done |
| 6. Knowledge graph (optional) | decide after phase 3–5 numbers |

## Model and runtime

| | Choice | Why |
|---|---|---|
| Model | [`ggml-org/Qwen3.6-35B-A3B-GGUF`](https://huggingface.co/ggml-org/Qwen3.6-35B-A3B-GGUF), `Q4_K_M`, 19.13 GB (default: faster replies). The alternative is [`unsloth` `UD-IQ4_XS`](https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF), 16.51 GB, for faster cold starts | 35B total / ~3B active MoE; tool calling; hybrid attention keeps the KV cache small at 64k context. |
| Server | llama.cpp `b12973`, Windows CUDA 13.5 build, in `bin/` | Has `--n-cpu-moe`, `--slot-save-path`, `--cache-reuse`. LM Studio's bundled `llama-server.exe` won't run outside LM Studio |

Set up a fresh machine with:

```powershell
pwsh -File scripts\download-model.ps1      # resumable; checks SHA256 against scripts\config.ps1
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
- **Prompt reading is per-pass bound.** Every micro-batch makes one pass over all the experts, so a bigger batch means fewer passes: 4096 is 34% faster than 2048. A pass is limited by CPU matmul time more than by SSD reads (see the prefetcher experiment below). 8192 needs a compute buffer big enough to squeeze RAM until generation collapses.
- **Generation runs at about 1.8–2.8 tok/s.** It varies with how much of the hot expert set happens to still be in RAM, so free RAM is the main lever.
- **Rough agent cost.** A full ~25k-token OpenClaw prompt takes about 6 minutes to read cold. Phase 5's saved prompt cache is what makes later sessions faster.
- **Quick sanity check.** A chat request replying "pong" took 55 s end to end, including the model's reasoning tokens.

**Server notes**
- `--cache-reuse` isn't supported for this hybrid-attention model, so it's left out. Plain prefix caching still applies.
- `start.ps1` launches the server detached through WMI. With `Start-Process -Redirect*`, the server inherits the caller's pipes and blocks it.

## OpenClaw integration (phase 4)

`openclaw-apply.ps1` applies the patches in `openclaw/`:

- **`llamacpp.patch.json5`** adds a `llamacpp` provider at `http://127.0.0.1:8080/v1` and makes `llamacpp/qwen3.6-35b-a3b` the default agent model, with a 1800 s timeout and lean mode. LM Studio stays on port 1234, but only for the memory-search embeddings (84 MB).
- **`trim.patch.json5`** shrinks the fixed prompt. It switches `tools.profile` from `full` to `coding`, denies tools and deferred tools that are unused or slow here, cuts the skills catalog to 5 entries, and turns off Skill Workshop, whose background reviews would trigger extra model runs.

### Measuring the prompt

1. Run `tools/dump-server.js` as a throwaway provider that captures one real request body.
2. Run `tools/prompt-tokens.js`, which counts each system-prompt section and each tool schema with llama-server's `/tokenize`.

| | System prompt | Tool schemas | Rendered prompt |
|---|---|---|---|
| Before trim (lean mode, `full` profile) | 7,385 | 4,916 (16 tools; `github_publish` alone 1,459) | ~14,300 |
| After trim | 5,586 | 2,258 (9 tools) | **8,870** |

### End-to-end OpenClaw turns

Measured with `openclaw agent`, with the gateway and LM Studio embeddings running.

| Model | Cold start after a server restart | Follow-up turn | Generation |
|---|---|---|---|
| **Q4_K_M (19.1 GB)** ✅ | 239 s (8,871 tok at 41 tok/s) | 121 s (284 new tok + 89 reply tok) | **1.9–2.2 tok/s** |
| UD-IQ4_XS (16.5 GB) | **158 s** (8,870 tok at 66 tok/s) | 177 s (284 new tok + 147 reply tok) | 1.4–1.6 tok/s |

Q4_K_M is the default because replies are what you wait for in every turn. The cold start only happens after a server restart, and phase 5's saved cache covers that.

- **New sessions reuse the cached prefix.** The system prompt is identical across sessions, so while the server stays up, a new session only processes ~400 tokens (~1.5 min total). A full cold read happens only after a server restart; phase 5 persists the cache to cover that.
- **Even a small prompt costs a pass over the experts.** A few hundred new tokens still take ~60–70 s, because each batch has to touch the experts on the SSD.
- **Batch 4608 made no difference** for the cold start, and 5120 hurt generation, so 4096 stays.

## Prompt-cache persistence and autostart (phase 5)

**`warm-cache.ps1 -Save / -Restore / -Info`** writes slot 0's KV cache to `kvcache/openclaw-prefix.bin`, or reads it back, using llama-server's `/slots/0?action=save|restore`.
- For this model the file is 406 MB.
- Saving takes ~2 s and restoring ~0.5 s.
- The file also stores the hybrid model's 4 context checkpoints. That's what lets a *new* session reuse the shared system-prompt part even though the saved slot ended with a different conversation.

**`pipopiler-service.ps1`** is the background service, started at login by `Startup\Pipopiler.cmd` (`install-autostart.ps1`; `-Remove` uninstalls it). On start it:
1. starts LM Studio's headless server and the embedding model;
2. starts `llama-server`;
3. restores the saved cache.

After that it checks every 5 minutes. It restarts the server if it died, and re-saves the cache when the slot changed and is idle, at most once per hour. That cap limits SSD writes to ≤ ~10 GB/day in the worst case. A single instance is enforced with a mutex, and the log is `logs/service.log`.

**When the saved cache goes stale:** OpenClaw keeps date, time and session info out of the system prompt (they go in the per-turn user message), so the saved prefix survives restarts and new days. It goes stale only when the system prompt itself changes: edits to workspace files like `MEMORY.md` / `USER.md`, or tool and skill config changes. The next turn then pays one cold read, and the service re-saves within the hour.

| First OpenClaw turn after a server restart | Time |
|---|---|
| Cold (no saved cache) | 225 s (8,867 prompt tokens) |
| **With cache restored** | **84–105 s** (~400 prompt tokens) |

## Memory tuning and the prefetcher experiment

**Context checkpoints.** The hybrid model can't reuse an arbitrary prefix. It can only roll back to a saved checkpoint, and by default those are ≥ 8k tokens apart, so a new session re-read ~4k tokens of shared system prompt. `--checkpoint-min-step 512 --ctx-checkpoints 24` cut that to ~400 tokens. `--cache-ram 1024` caps the host prompt cache, which defaults to 8 GB, more than this machine has.

**`--no-repack` (big win).** By default llama.cpp repacks the CPU expert weights into an optimized layout. That copies them into private memory (~1 GB+ here) that Windows then pages out to the pagefile, so the SSD served both the GGUF and the pagefile. With `--no-repack` the experts are used straight from the mmap:

| | Prompt tok/s (2k prompt) | Gen tok/s |
|---|---|---|
| repack (default) | 29–34 | 0.9 |
| **`--no-repack`** | **36–57** | **1.2–1.7** |

`--no-host` made no difference. The remaining ~6 GB of private memory is mostly GPU/driver commit.

**SSD prefetcher (`prefetcher/`, experimental, not enabled).**
- **What it does:**
  - Finds where llama-server has the GGUF mapped and polls its working set with `QueryWorkingSetEx` to see which expert layer it's on. During a prompt pass this "frontier" is clearly visible, moving ~1 layer every 1.5–2 s.
  - Calls `PrefetchVirtualMemory` on the next layer(s) through its own mapping of the same file, so the pages are shared with llama-server.
- **What it found:** it tracks the frontier and issues the prefetches correctly (`--debug` logs each one). But A/B runs (`ab_test.ps1`) showed **no speed-up**: ~35–39 prompt tok/s with depth 0, 1 or 2.
- **Why it can't help:** one 432 MiB layer per ~1.7 s is ~250 MB/s, a fraction of the SSD's measured 1.2–1.4 GB/s. The prompt pass is CPU-compute-bound, so hiding read latency gains nothing. Generation is the other phase, and there it touches only 8 of 256 experts per layer, chosen by the router at run time, so whole-layer prefetching would only waste RAM.
- **Tools:**
  - `gguf_layout.py` (GGUF tensor map)
  - `probe_speed.py` (fault vs prefetch throughput)
  - `probe_position.py` (live layer-residency bar)
  - `prefetcher.py`
  - `ab_test.ps1`

## Revert

Run `openclaw-revert.ps1`, then `lms load qwen3.5-4b`. This switches OpenClaw back to `lmstudio/qwen3.5-4b` and undoes the prompt trim.
