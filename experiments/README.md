# Experiments

Research on making Pipopiler's SSD-streamed models (code and hard) faster. Nothing here is part of the running system until an experiment shows a measured gain and gets moved into `Pipopiler/`.

We work through them **in order, one at a time**. Each folder's README records the question, what was run, the numbers and the verdict.

## Why: the SSD is the bottleneck, not the CPU

Profile of the hard model (Qwen3.6-35B-A3B) on 2026-12-05, from `profile-run.ps1`:

| | Prompt pass (2,678 tokens) | Generation (96 tokens) |
|---|---|---|
| Speed | 54.8 tok/s | 2.9 tok/s |
| SSD busy | 92% | **100%** |
| SSD reads | 462 MB/s | 627 MB/s (~38 KB per read) |
| SSD read queue | 6.7 | **20.6** |
| CPU, whole machine / llama-server | 26% / 7% | 43% / 21% |
| GPU | 38% | 4% |
| Lowest free RAM | 270 MB | 152 MB |

The CPU is mostly waiting. Each generated token reads about 216 MB of experts from the SSD, in small pieces, because the 19 GB model doesn't fit in 7.8 GB of RAM. More threads or app-level caching won't help; fewer, larger or fewer-bytes reads will.

## The experiments

| # | Experiment | Question | Status |
|---|---|---|---|
| 1 | [Outside prefetcher](01-prefetcher/README.md) | Can a separate process read the next layer's experts ahead of time? | done: no gain |
| 2 | [Disk health and raw speed](02-disk-health/README.md) | Is the drive itself healthy, and what can it deliver for small vs large reads? | done: healthy, firmware current, but hot (77–80 °C under load) |
| 3 | [Disk competitors](03-disk-competitors/README.md) | What else reads or writes the SSD during generation (pagefile, Windows Search, Defender, OneDrive)? | done: memory pressure is the competitor; pausing Windows Search gave no gain |
| 4 | [RAM headroom](04-ram-headroom/README.md) | How much faster is generation with more free RAM (apps closed, pagefile quiet)? | runs 1–3 done: a shorter context gives +17% to +60% (more when RAM is tighter); hard model switched to 48k + q4_0 KV |
| 5 | [Router-aware expert pre-read](05-expert-preread/README.md) | Inside llama.cpp, read the experts the router picked in a few large reads instead of thousands of ~38 KB page faults. | **done: +46% generation, identical output; now the default** |
| 6 | [Smaller quantizations](06-smaller-quants/README.md) | Do smaller code/hard quants (fewer bytes per token) keep enough quality to be worth it? | **done: UD-IQ3_XXS for both. Hard ~2x faster (gen and prompt), code +85% gen / +27% prompt, same quality; now the default** |
| 7 | [LittleBit sub-1-bit models](07-littlebit/README.md) | Can a 0.55-bit LittleBit model (e.g. a 27B in ~2 GB, all in VRAM) run through a patched llama.cpp and beat the fast or hard model? | **closed: won't use.** Patch is safe, but no usable checkpoint exists (8B worse than a normal 1.7B; 27B broken) |

### 3. Disk competitors
- Sample per-process disk reads and writes during a generation run (the same idea as Resource Monitor's Disk tab).
- Suspects: the **pagefile, which is on the same SSD** (`D:\pagefile.sys`, 3.3 GB in use, 8 GB peak), Windows Search indexing, Defender scanning, OneDrive sync and browser caches.
- Any fix that changes a security setting, such as a Defender exclusion for `Pipopiler\models`, is yours to make.

### 4. RAM headroom
- Too little RAM shows up as disk load: every MB Windows can't spare is an expert read again from the SSD.
- Repeat the profile with the browser and other big apps closed, and compare tokens/s and SSD reads per token.
- From kimi-k3-in-c: "allocation beats capacity". Check what actually sits in RAM during generation and whether the always-used parts (attention, shared expert, router) stay resident.

### 5. Router-aware expert pre-read
- Experiment 2 sets the ceiling: random 32 KB reads top out at ~720 MB/s on this drive, but 1 MB reads reach ~1.6 GB/s. Larger reads could raise the I/O limit by up to ~2.5x. That's an upper bound, not a prediction.
- Needs a custom llama.cpp build. Details in its README.
- The prompt pass was SSD-busy too (92%), which contradicts experiment 1's conclusion that it's CPU-bound. That was measured with the older settings (batch 2048); re-check it here.

### 6. Smaller quantizations
- Fewer bytes per token means fewer reads. Q3 versions of the code and hard models would read roughly 20% less.
- Needs a quality check on real tasks, not just speed.

### 7. LittleBit sub-1-bit models
- Samsung's LittleBit stores weights at 0.1–0.55 bits. A 27B model at 0.55 bits is ~2 GB, small enough to stay in VRAM and skip the SSD entirely.
- Closed 2026-12-05: the community patch is safe, but every published checkpoint is either untrained or worse than a normal small model. Not used.

## Rules for every experiment (from kimi-k3-in-c)
- **Measure the noise floor first.** Run the baseline at least 3 times and report the spread. A gain smaller than the spread isn't a gain.
- **Same work in A and B:** same prompt, same number of output tokens, temperature 0.
- **One change at a time**, and only on an idle machine: no downloads or other benchmarks running.
- **Write the result down** in the experiment's README, including "no gain".

## Shared tools
| File | Purpose |
|---|---|
| `profile-run.ps1` | Profile one model (`-Model hard\|code\|fast`): prompt pass + 96 tokens, sampling CPU, page faults, SSD, GPU and RAM every second. Per-second CSV goes to `Pipopiler/logs/`. |
