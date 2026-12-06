# Pipopiler

Pipopiler is PipoAI's inference engine. It runs mixture-of-experts LLMs that are far bigger than the laptop's memory: the hot parts stay in VRAM and RAM, and the rest streams from an NVMe SSD on demand. It serves three model tiers through one OpenAI-compatible endpoint at `http://127.0.0.1:8080/v1`, plus an embeddings endpoint at `:8081`.

Agents that use it live in [`../agents/`](../agents/); research experiments live in [`../experiments/`](../experiments/).

## How it works

1. **mmap, not load.** llama.cpp memory-maps the GGUF file, and Windows pages weights in from the SSD as they're touched. Cold pages get evicted. mlock stays **off**, so the OS can treat RAM as a cache.
2. **MoE means small reads.** A ~30B MoE model with ~3B active params reads about 1.5–2 GB of experts per token, not the whole ~17–19 GB file.
3. **Split placement.** Attention, shared layers and the KV cache sit on the GPU (`-ngl 99`). Expert tensors stay mmapped on the CPU side (`--n-cpu-moe 99`) and stream from the SSD.
4. **One router, one model at a time.** llama-server's router mode (`--models-preset`, `--models-max 1`) loads whichever model a request names and evicts the previous one, because only one fits.
5. **Persistent prompt cache.** Each model's KV cache for the agent's fixed prompt is saved to `kvcache/` and restored at boot, so new sessions skip recomputing it.

## Target hardware

| Part | Spec |
|---|---|
| CPU | Intel i5-11320H, 8 threads (4 cores with Hyper-Threading) |
| RAM | 8 GB (7.8 usable) |
| GPU | RTX 3050 Laptop, 4 GB VRAM (the Iris Xe iGPU is not used: its "shared memory" is the same system RAM) |
| Disk | Samsung NVMe (PCIe), model files on `D:` |

## Layout

```
Pipopiler/
  scripts/
    config.ps1             # single source of truth: paths, models/tiers, tuning values
    start.ps1 / stop.ps1   # embeddings server + model router (generates logs/router.ini)
    bench.ps1              # prompt/gen tok/s, disk reads, RAM/VRAM   [-Model fast|code|hard]
    tool-test.ps1          # tool-call smoke test per model
    warm-cache.ps1         # save/restore each model's prompt KV cache
    preload.ps1            # load the default model + restore its cache (runs when the gateway starts)
    download-model.ps1     # resumable download + SHA256 check
    pipopiler-service.ps1  # background service (keeps servers up, re-saves caches)
    install-autostart.ps1  # login item for the service
  bin/ models/ kvcache/ logs/      # git-ignored, machine-local
```

To start or stop the whole stack (engine + OpenClaw gateway), use `../scripts/start-all.ps1` and `../scripts/stop-all.ps1`.

## Model tiers (phase 7)

| Tier | Model | Placement | Context | Prompt tok/s | Gen tok/s | Load time |
|---|---|---|---|---|---|---|
| **fast** (default) | Qwen3.5-4B Q4_K_M | fully on GPU | 64k, KV q4_0 | ~1,750 | ~49 | ~8 s |
| **code** | Qwen3-Coder-30B-A3B UD-IQ3_XXS (12.0 GB, [experiment 6](../experiments/06-smaller-quants/README.md)) | experts from SSD, pre-read on | 32k, KV q4_0 | ~124 | ~1.8 | ~26 s |
| **hard** | Qwen3.6-35B-A3B UD-IQ3_XXS (12.3 GB, [experiment 6](../experiments/06-smaller-quants/README.md)) | experts from SSD, pre-read on ([experiment 5](../experiments/05-expert-preread/README.md)) | 64k, KV q4_0 (48k in [experiment 4](../experiments/04-ram-headroom/README.md); raised 2026-12-05 for Hermes, not re-benchmarked) | ~120 | 2.9–4.1 (measured at 48k) | ~30–60 s |

Measured 2026-12-04 with LM Studio closed, a 2k-token prompt and 64 generated tokens. All three pass the tool-call test (`tool-test.ps1`).

- **Rejected candidates.**
  - **Phi-4-mini (fast):** 0 of 6 tool calls. llama.cpp only has a generic tool format for Phi, and it answered in prose.
  - **gpt-oss-20b (hard):** read prompts ~2× faster, but generated only 0.9–1.1 tok/s.
- **Qwen3-Coder uses standard attention,** so its KV cache grows with context. At 64k with KV q8_0 it spilled out of VRAM into shared RAM: 16 tok/s prompt, 0.48 tok/s generation. 32k with q4_0 fits (3.1 GB peak).
- **Hybrid-attention models (Qwen3.5, Qwen3.6)** keep a KV cache in only 1 of 4 layers. That's why 64k fits.

Fetch the server on a fresh machine:

```powershell
gh release download b12973 --repo ggml-org/llama.cpp -D bin\_dl -p 'llama-b12973-bin-win-cuda-13.5-x64.zip' -p 'cudart-llama-bin-win-cuda-13.5-x64.zip'
# extract both zips into bin\llama-b12973\ ; then experiments\05-expert-preread\build.ps1 makes bin\llama-b12973-preread\ (the default ServerExe) ; models: scripts\download-model.ps1 -Repo <hf repo> -File <gguf> -Sha256 <oid>
```

llama.cpp `b12973` (Windows CUDA 13.5 build) is used because it has `--n-cpu-moe`, `--slot-save-path` and router mode. LM Studio's bundled `llama-server.exe` won't run outside LM Studio.

## Embeddings server

A second, CPU-only llama-server on `:8081` serves `nomic-embed-text-v1.5` (Q8_0) for the agent's memory search. It uses ~0.35 GB of RAM and no VRAM (`--device none -ngl 0 -c 2048`). It replaced LM Studio, whose GUI alone cost ~2.4 GB of RAM.

## Tuning the SSD-streamed models (phase 3)

Measured with `bench.ps1` on Qwen3.6-35B-A3B, every expert memory-mapped from the SSD. The dense layers and KV cache already use 3.75 of the 4 GB VRAM, so there's no room for experts on the GPU.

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

**What the numbers show**
- **Streaming works.** The SSD reads 300–500 MB/s during inference while free RAM sits near zero.
- **Prompt reading is per-pass bound.** Every micro-batch makes one pass over all the experts, so a bigger batch means fewer passes: 4096 is 34% faster than 2048. A pass is limited by CPU matmul time more than by SSD reads (see [the prefetcher experiment](../experiments/01-prefetcher/README.md)). 8192 needs a compute buffer big enough to squeeze RAM until generation collapses.
- **Generation varies with free RAM.** It depends on how much of the hot expert set is still cached, so free RAM is the main lever.

**Memory settings that mattered**
- **`--no-repack` (big win).** By default llama.cpp repacks CPU expert weights into private memory (~1 GB+) that Windows then pages to the pagefile, so the SSD served both the GGUF and the pagefile. With `--no-repack` the experts are used straight from the mmap: prompt 29–34 → **36–57 tok/s**, generation 0.9 → **1.2–1.7 tok/s** (2k prompt). `--no-host` made no difference.
- **Context checkpoints.** Hybrid models can only roll back to a saved checkpoint, by default ≥ 8k tokens apart. `--checkpoint-min-step 512 --ctx-checkpoints 24` cut a new session's re-read of the shared system prompt from ~4k to ~400 tokens.
- **`--cache-ram 1024`** caps the host prompt cache, which defaults to 8 GB, more than this machine has.
- **`--cache-reuse 256`** works only for standard-attention models (Qwen3-Coder), not hybrid ones.

**Server notes**
- `start.ps1` launches servers detached through WMI. With `Start-Process -Redirect*`, the server inherits the caller's pipes and blocks it.
- In router mode, `/health` answers before any model is loaded, so `start.ps1` waits on `GET /models` instead. `/slots` needs the model name: `?model=` for GET, and in the JSON body for POST.

## Prompt-cache persistence and autostart (phase 5)

**`warm-cache.ps1 -Save / -Restore / -Info [-Model fast|code|hard]`** writes a model's slot-0 KV cache to `kvcache/openclaw-<model>.bin`, or reads it back. It skips models that aren't loaded.
- Saving takes ~2 s and restoring ~0.5 s. Sizes: ~0.4 GB (hard) to ~1.2 GB (fast, 23.6k tokens).
- The file also stores the hybrid models' context checkpoints. That's what lets a *new* session reuse the shared system-prompt part even though the saved slot ended with a different conversation.

**`pipopiler-service.ps1`** is the background service, started at login by `Startup\Pipopiler.cmd` (`install-autostart.ps1`; `-Remove` uninstalls it). On start it:
1. starts the embeddings server and the router (`start.ps1`), which loads the fast model;
2. restores the saved cache.

After that it checks every 5 minutes. It restarts whichever server died, and re-saves a loaded model's cache when its slot changed and is idle, at most once per hour per model. That cap limits SSD writes in the worst case. A single instance is enforced with a mutex, and the log is `logs/service.log`.

**Two slots on the fast model (2026-12-06).**
- Slot 0 is max's (OpenClaw sends `id_slot: 0`) and slot 1 is Hermes's (`id_slot: 1`), so neither wipes the other's prompt cache.
- Both share one 64k KV pool (`kv-unified`, `no-cache-idle-slots`), so max's budget is 44k.
- Cost: +114 MB VRAM, and prompt speed is unchanged.
- The saved cache file (`warm-cache.ps1`) is always slot 0. Hard and code stay at 1 slot.
- Slot counts are written per model into the preset (`np`), not on the router command line.

**VRAM demotion auto-reload (2026-12-06).** When another app takes VRAM, Windows (WDDM) moves part of the fast model's GPU memory to shared system RAM and never moves it back. Prompt reading then drops from ~1,750 to ~45 tok/s.
- **Healthy baseline:** ~3.6 GB dedicated and ~200–290 MB shared. Demoted: 396–590 MB shared (396 was already slow).
- **What the service does:** every 30 s it reads the fast model's shared GPU memory. If that's over 320 MB on two readings in a row while the model is idle, it:
  1. saves the prompt cache;
  2. unloads the model (`POST /models/unload`);
  3. runs `preload.ps1`, which reloads it and restores the cache.
- **Limits:** at most once per 10 min. Tune with `-DemoteSharedMB`, `-DemoteCheckSec` and `-DemoteBackoffMin`.
- **Tested:** it repaired a demotion (586 → 204 MB shared) about 40 s after detection. Look for `demoted` lines in `logs\service.log`.
- **Fixed 2026-12-06 (found by the first brain build):**
  - **The reload cut off a running request twice.** On a demoted model, one 512-token batch can take over 10 s, and `/slots` only answers between batches. The busy check timed out, and the timeout was read as "idle". Now `Test-PipoBusy -OnError $true` counts no answer as busy.
  - **A save could wipe max's cache.** If a client's request reloaded the model before `preload` could, the restore was skipped (preload got "model is already running"). The next save then wrote the empty slot over the 487 MB cache file. `warm-cache.ps1 -Save` now saves to a temp file and keeps the old one when 0 tokens were saved.

**Known gap (found 2026-12-05):** this llama-server build's `GET /slots` returns only `id`, `n_ctx`, `speculative` and `is_processing`, with no task id or cache size. So the "slot changed" check never fires, and the periodic re-save never runs. The saved cache files are only as new as the last manual `warm-cache.ps1 -Save`.

**Startup preload (2026-12-05).** `preload.ps1` makes the default (fast) model ready before OpenClaw's first message:
1. If another model is loaded, it waits until that model isn't mid-reply (up to 10 min), then loads the default model with `POST /models/load`.
2. It restores the default model's saved prompt cache.
3. If the default model is already loaded, it does nothing, so a live conversation's cache isn't overwritten.

Three things run it:
- the service, at start when the OpenClaw gateway is running;
- the service, whenever the gateway (re)starts: it checks the gateway's node processes every 15 s;
- `scripts/start-all.ps1`.

Measured: switching from the hard model to fast took 10 s to load plus 1.8 s to restore 23.6k cached tokens. The next fast message then reads only the new tokens.

**When the saved cache goes stale:** OpenClaw keeps date, time and session info out of the system prompt, so the saved prefix survives restarts and new days. It goes stale only when the system prompt itself changes (workspace files like `AGENTS.md`, `MEMORY.md`, `USER.md`, or tool and skill config). The next turn then pays one cold read, and the service re-saves within the hour.

| First OpenClaw turn after a server restart (hard tier) | Time |
|---|---|
| Cold (no saved cache) | 225 s (8,867 prompt tokens) |
| **With cache restored** | **84–105 s** (~400 prompt tokens) |
