# Experiment 4: RAM headroom

**Status:** run 1 done on 2026-12-05. Giving experts a few hundred MB more RAM made the hard model generate **~1.6–1.8x faster**. Settings aren't changed yet; one follow-up A/B is planned (below).

**Question:** how much faster does the hard model generate when Windows has more free RAM to keep experts cached?

## Why
- The 19 GB model doesn't fit in 7.8 GB of RAM, so Windows keeps only some experts in memory and reads the rest from the SSD for every token (about 216 MB per token).
- During the profile, free RAM fell to 152 MB. Every MB taken by other apps means more expert reads from the SSD. Too little RAM shows up as disk load.
- From kimi-k3-in-c, "allocation beats capacity": what you keep in RAM matters more than how much RAM you have. The always-used parts (attention, shared expert, router) should stay resident; the rarely used experts can stream.

## Plan
1. **llama-server's own RAM (run 1, done):** shrink what llama-server keeps for itself, so more RAM is left for expert pages, and compare.
2. **Other apps (later, needs you at the laptop):** the same test with the browser and other big apps closed.
3. Check what's actually resident during generation, and whether the always-used parts get evicted.

## Results: run 1 (2026-12-05)
`ram-ab.ps1` started a temporary router with four versions of the hard model (Qwen3.6-35B-A3B) and ran them in rotation, 3 rounds each. Each run: load, a 2.7k-token prompt pass, then 96 generated tokens.

| Version | What changes | Generation tok/s | Prompt tok/s | SSD MB per token |
|---|---|---|---|---|
| `hard-base` | today's settings: context 65,536, KV q8_0, ubatch 4096 | 1.25 (1.19–1.32) | 54.1 (52–56) | 463 (428–493) |
| `hard-ub1024` | ubatch 1024 (smaller compute buffer) | **2.22** (2.21–2.23) | **24.6** (23.9–25.2) | 237 |
| `hard-c32k` | context 32,768 (half the KV cache) | **2.06** (2.01–2.09) | 54.7 (54.1–55.6) | 259 |
| `hard-lean` | all of the above, plus no RAM prompt cache and 8 checkpoints | 2.20 (2.16–2.26) | 24.1 (23.6–24.8) | 238 |

Numbers are the mean, with the range over 3 rounds in brackets. Free RAM was 0–26 MB in every run, and the pagefile was 11–13% used.

**What it means:**
- **RAM is the lever.** Every version that leaves experts a few hundred MB more RAM halves the SSD reads per token and generates 1.6–1.8x faster. Within each version the 3 rounds are tight (±0.1 tok/s), so the gaps are far above the noise floor.
- **A smaller ubatch costs half the prompt speed** (54 to 25 tok/s), because each prompt pass reads all the experts and a smaller batch means more passes (see [Pipopiler phase 3](../../Pipopiler/README.md)). It gains only a little generation speed over `c32k`, so it's not worth it.
- **`c32k` keeps full prompt speed** and gets most of the gain. Its catch: OpenClaw's system prompt alone is ~23k tokens, so a 32k context leaves only ~9k for the conversation.
- **Caveat:** `hard-base` ran at 1.25 tok/s here but 2.7–2.9 tok/s in the profile runs earlier the same day. The machine had less free RAM during this run. That fits the finding (the hard model sits on a RAM cliff, where a few hundred MB swing the speed a lot), but it means absolute numbers vary with what else is open.
- The script's "llama private MB" column isn't reliable: the counter doesn't capture llama-server's GPU-pinned host memory. It's left out above.

## Results: run 2 (2026-12-05)
Can the full 64k context keep the gain if the KV cache is stored as q4_0 instead? `ram-ab.ps1 -Set run2`, 3 rounds:

| Version | What changes | Generation tok/s | Prompt tok/s | SSD MB per token | vs base |
|---|---|---|---|---|---|
| `hard-base` | today's settings | 1.18 (1.11–1.25) | 54.4 | 478 | — |
| `hard-c32k` | context 32,768 | **1.89** (1.83–1.97) | 65.6 | 284 | **+60%** |
| `hard-q4kv` | context 65,536, KV q4_0 | 1.53 (1.46–1.64) | 59.6 | 360 | +30% |
| `hard-q4kv-nocache` | same, plus `cache-ram 0` | 1.46 (1.37–1.53) | 59.9 | 380 | +24% |

**What it means:**
- **Run 1 repeats:** base is again the slowest, and `c32k` again gives about +60%.
- **q4_0 KV at 64k gains only about half as much** (+30%), although on paper it saves about the same KV memory as `c32k`. So the context length must also size other buffers, not only the KV cache.
- **The RAM prompt cache isn't the problem:** removing it made no difference (within the noise).
- No version hurts prompt speed.
- **The trade-off:** `c32k` gives +60% but leaves only ~9k tokens for conversation after OpenClaw's ~23k-token system prompt. q4_0 at 64k keeps the context but gives only +30%.

## Run 3 (running)
Look for a middle ground: `hard-base`, `hard-c32k`, **`hard-c48k-q4kv`** (context 49,152, KV q4_0; ~25k tokens left for conversation) and **`hard-c32k-q4kv`** (the smallest of all, to see how far the gain goes). No settings change until you choose.

## Files
| File | Purpose |
|---|---|
| `ram-ab.ps1` | A/B of hard-model variants on a temporary router, always restoring the normal router afterwards. Per-run rows go to `Pipopiler/logs/ram-ab.csv`. |
