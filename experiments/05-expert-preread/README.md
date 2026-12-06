# Experiment 5: router-aware expert pre-read

**Status:** done on 2026-12-05. **Passed: +46% generation speed on the hard model, identical output.** It's now the default (see [Adoption](#adoption)).

Plan: [`docs/plans/EXPERTPRE-READ.md`](../../docs/plans/EXPERTPRE-READ.md) (approved 2026-12-05; origin: ROUTER.md step 7). The idea comes from kimi-k3-in-c.

## Why
Experiments 1–4 showed the hard model is limited by the SSD, not the CPU:
- While generating, the SSD is 100% busy and the CPU sits at ~43%.
- Windows loads experts on demand in ~38 KB page faults. This drive tops out at ~720 MB/s for reads that small, but gives 1.6–1.8 GB/s for reads of 1 MB or more ([experiment 2](../02-disk-health/README.md)).
- The [outside prefetcher](../01-prefetcher/README.md) couldn't see which experts the router picks, so it couldn't help generation.

## What the patch does
`preread.patch` adds 70 lines (plus ~110 for the [expert trace](#expert-trace-phase-c2-2026-12-06)) to `ggml/src/ggml-cpu/ggml-cpu.c` (llama.cpp b12973), in `ggml_compute_forward_mul_mat_id`:
- **When:** thread 0 has just grouped the rows by expert (`matrix_row_counts`).
- **What:** call `PrefetchVirtualMemory` on exactly the picked experts' weight blocks. Each block is contiguous: `src0->data + e*nb02`, `nb02` bytes, about 0.6 MB.
- **Big batches** (more than 64 experts in use): read the whole tensor as one range instead.
- **It's only a hint:** a failure is ignored and the maths is unchanged. Compute threads that touch a page still being read wait for that large read, instead of starting a new small one.
- **Switches:** `PIPO_PREREAD=1` turns it on (otherwise it's off). `PIPO_PREREAD_LOG=1` prints a counter to stderr every 1,000 calls.
- **Windows only** (`#ifdef _WIN32`).

**How it's shipped:** only the CPU backend file is rebuilt (`ggml-cpu-icelake.dll`, the variant this i5-11320H loads). It goes into a copy of the official server folder, `Pipopiler/bin/llama-b12973-preread/`. The official folder is never changed.

## Results (2026-12-05)
`preread-ab.ps1`: 3 rounds, arm order rotated, and a router restart before every run, so the hard model starts cold. Each run: a 2.7k-token prompt pass, then 96 tokens at temperature 0. Hard model: Qwen3.6-35B-A3B at 48k context with q4_0 KV.

| Arm | Generation tok/s (r1 / r2 / r3) | Mean | Prompt tok/s | SSD MB per token | Average read size | Output |
|---|---|---|---|---|---|---|
| `official` (official file) | 1.46 / 1.85 / 1.71 | 1.67 | 54.5 | 314 | 39 KB | same hash |
| `preread-off` (our build, switch off) | 1.53 / 1.83 / 1.80 | 1.72 | 53.7 | 319 | 37 KB | same hash |
| **`preread-on`** (our build, switch on) | **2.38 / 2.45 / 2.50** | **2.44** | 56.1 | 296 | **146 KB** | same hash |

Every run produced the same output (hash `9C5FB1358701`). The hook fired 12,000 times per 96-token run, as logged.

**Verdict, against your bar ("any clear gain, identical output, prompt speed no worse"):**
- **Clear gain: yes.** The slowest pre-read run (2.38) beats the fastest run without it (1.85). That's **+46% over the official file** and +42% over our own build with the switch off.
- **Identical output: yes,** byte for byte, in all 9 runs.
- **Prompt speed no worse: yes** (56.1 against 54.5 tok/s). As expected, the prompt pass barely uses the hook.
- **Our build matches the official one:** `preread-off` ≈ `official` in speed (1.72 against 1.67) and output. So the gain comes from the pre-read, not from build differences.
- **Why it works:** the average SSD read grew from ~38 KB to ~146 KB, so the same drive delivers more data per second. Reads are still well short of the 1 MB+ pieces that reach 1.6 GB/s, so there may be more to gain (for example, a version 2 that also guesses the next layer's experts).

## Adoption
Since 2026-12-05:
- **`Pipopiler/scripts/config.ps1`:** `ServerExe` now points to `bin\llama-b12973-preread\llama-server.exe`, and `PreRead = $true`. `OfficialExe` keeps the path to the official build.
- **`Pipopiler/scripts/start.ps1`:** sets `PIPO_PREREAD=1` inside the `cmd.exe /c` line it launches. WMI-started processes don't inherit the caller's environment, so this is where it has to go.
- **`Pipopiler/scripts/stop.ps1`:** stops any llama-server under `Pipopiler\bin` (official or `-preread`).
- **Checked:** the router, the fast model and the embeddings server all load the patched `ggml-cpu-icelake.dll`. The embeddings model is dense, so the hook never fires there.

**Revert:**
1. In `config.ps1`, set `ServerExe = OfficialExe` and `PreRead = $false`.
2. Run `scripts\stop-all.ps1`, then `scripts\start-all.ps1`.

## Expert trace (Phase C2, 2026-12-06)
The same patch also records which experts the router picks, for the brain view (`.plans/BRAINVIEW.md`).
- **Switch:** `PIPO_TRACE=1`, independent of `PIPO_PREREAD`. `config.ps1` has `Trace = $true`, and `start.ps1` sets it next to the pre-read switch.
- **What it writes:** one entry per layer per step, to a shared-memory ring named `Local\PipoExpertTrace`. Only the gate tensor (or the fused gate_up one) is recorded, so gate, up and down aren't recorded three times.
  - Header, 64 B: magic `PXT1`, version, 4096 slots, entry size, `write_idx`, QPC frequency.
  - Entry, 96 B: `seq`, QPC time, pid, layer, `n_expert`, routed rows, and a 512-bit picked-expert bitmap.
- **How it writes:**
  - Slots are claimed with `InterlockedIncrement64`.
  - `seq` (slot + 1) is written last, behind a memory barrier, so readers skip entries that are half-written or overwritten, and several model processes can share the ring.
- **Observation only:** the maths is unchanged, and a failure just leaves the trace off.
- **Check (hard model, 12 tokens):** each generated token gave 40 entries (L0–L39) with exactly 8 experts picked. One token crossed all 40 layers in 130–210 ms. The prompt pass shows up as one batch step.
- **Speed A/B (2026-12-06):** `preread-ab.ps1 -Only preread-on,preread-on+trace`, 3 rounds, cold starts, same method as above.

  | Arm | Generation tok/s (r1 / r2 / r3) | Mean | Prompt tok/s | SSD MB per token | Average read size | Output |
  |---|---|---|---|---|---|---|
  | `preread-on` | 5.79 / 6.06 / 4.28 | 5.38 | 77.9 | 81 | 49 KB | same hash |
  | `preread-on+trace` | 6.14 / 6.70 / 4.63 | 5.82 | 85.7 | 83 | 52 KB | same hash |

  All 6 runs gave the same output (hash `81D11958A4A7`). **Verdict: passes.** The trace costs nothing measurable: its mean is within the round-to-round spread, and output is identical.
  Both arms ran about 2× faster than the 2026-12-05 table above. Seen, not explained: likely RAM/standby-cache state on the day, since the two arms ran under the same conditions.
- **Revert:** set `Trace = $false` in `config.ps1`, then run `stop.ps1` and `start.ps1`.

## Rebuilding for a newer llama.cpp
1. Run `pwsh -File build.ps1 -Tag bNNNNN`. It clones that tag into `work/` (git-ignored), applies `preread.patch`, builds `ggml-cpu-icelake` with the official release's switches, and copies the official `bin\llama-bNNNNN` folder to `bin\llama-bNNNNN-preread` with the new DLL.
2. If the patch no longer applies, re-apply the two hunks by hand in `ggml_compute_forward_mul_mat_id`, then regenerate it with `git diff > preread.patch`.
3. Re-run `preread-ab.ps1` before switching over.

**Build notes:**
- It needs VS 2026 Build Tools with the C++ workload and clang (22.1.3 here).
- `GGML_OPENMP_FETCH` would download the whole LLVM installer and needs 7-Zip. `build.ps1` instead seeds VS's own libomp (same LLVM major version as the release's 22.1.8), so only OpenMP's LICENSE.TXT is fetched (pinned by its hash).

## Files
| File | Purpose |
|---|---|
| `preread.patch` | the change, as a diff against llama.cpp b12973 |
| `build.ps1` | builds the patched CPU file and sets up the `-preread` server folder |
| `preread-ab.ps1` | 3-arm A/B (official / off / on) with cold starts and output hashes; rows go to `Pipopiler/logs/preread-ab.csv` |
| `work/` | llama.cpp source and build tree (git-ignored) |
