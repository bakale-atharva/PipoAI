# Experiment 4: RAM headroom

**Status:** runs 1–3 done on 2026-12-05. A shorter context made the hard model generate **17–60% faster**: the tighter RAM is, the bigger the gain. The direction held in every round. The hard model now runs with **48k context + q4_0 KV** (see Decision).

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

## Results: run 3 (2026-12-05)
Looking for a middle ground. `ram-ab.ps1 -Set run3`, generation tok/s per round:

| Version | Round 1 | Round 2 | Round 3 | Mean | vs base, same round |
|---|---|---|---|---|---|
| `hard-base` | 2.66 | 2.27 | 1.91 | 2.28 | — |
| `hard-c32k` | **3.37** | **2.61** | **2.45** | **2.81** | +15% to +28% (avg +23%) |
| `hard-c48k-q4kv` (context 49,152, KV q4_0) | 3.26 | 2.49 | 2.24 | 2.66 | +10% to +23% (avg +17%) |
| `hard-c32k-q4kv` | 3.00 | 2.59 | 2.16 | 2.58 | +13% to +14% (avg +13%) |

Prompt speed: 57–68 tok/s for every version. SSD MB per token: base 235, the others 193–202.

**What it means:**
- **The order matches runs 1–2:** 32k is fastest and today's settings are slowest, in every round.
- **The gains are smaller this time**, because the laptop had more free RAM: base started at 2.66 tok/s, against 1.2 in runs 1–2, and the pagefile was fuller (15–25% against 12%), so Windows had pushed other apps out. **The tighter RAM is, the more these settings help.**
- **Speeds slid down across the run** for every version as free RAM shrank, so compare within a round, not across rounds.
- **q4_0 KV doesn't add speed on top of 32k** (it's slightly slower), so q8_0 stays the better KV type at 32k.
- **How it works isn't settled:** with all layers on the GPU, the KV cache probably sits in VRAM, so the RAM saving likely comes from host-side buffers that grow with the context. The measured effect is what counts here.

## Summary of runs 1–3: the choice
| Option | Speed gain over today | Room for conversation (after the ~23k-token system prompt) |
|---|---|---|
| Keep today's settings (64k context, KV q8_0) | — | ~41k tokens |
| 64k context, KV q4_0 | +30% (run 2) | ~41k tokens |
| 48k context, KV q4_0 | +17% (run 3) | ~25k tokens |
| 32k context, KV q8_0 | +23% to +60% (all three runs) | ~9k tokens |

## Decision (2026-12-05): 48k + q4_0 KV
You chose **48k context with a q4_0 KV cache**, and it's now live:
- `Pipopiler/scripts/config.ps1`: the hard model uses `Ctx = 49152`, `KvType = 'q4_0'`.
- `agents/openclaw/config/llamacpp.patch.json5`: `contextWindow 49152`, `contextTokens 40000` (it leaves room for the 8,192-token reply limit), applied with `openclaw-apply.ps1`.

**Checked after the switch:** the router restarted with the new preset. A direct quality check on the hard model answered a two-part reasoning question correctly ($0.05; 17:35) at 1.67 tok/s, and made a correct tool call (`get_weather {"city":"Pune"}`). Not yet checked: a full OpenClaw conversation on `/model hard`.

## Files
| File | Purpose |
|---|---|
| `ram-ab.ps1` | A/B of hard-model variants on a temporary router, always restoring the normal router afterwards. Per-run rows go to `Pipopiler/logs/ram-ab.csv`. |

## Update (2026-12-05): hard tier raised to 64k
Hermes Agent refuses models with less than 64k context, and its nightly learning job runs on the hard tier. So the hard tier now uses **64k + q4_0 KV** (`config.ps1` `Ctx = 65536`; OpenClaw `contextWindow 65536`, `contextTokens 56000`).
- **Not re-benchmarked**, at your call. Generation will probably be a little slower than at 48k when RAM is tight (run 2 measured 64k/q4_0 at +30% over 64k/q8_0 on the old Q4_K_M; run 3 measured 48k/q4_0 at +17%). Today's model is the smaller UD-IQ3_XXS (experiment 6).
- **Checked:** the router serves `n_ctx` 65536, the hard model loads in 9 s, and VRAM peaks at 3.76 GB.
