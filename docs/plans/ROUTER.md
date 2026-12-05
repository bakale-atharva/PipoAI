# Plan: three-tier local models plus smarter replies (Pipopiler, phase 7)

## Context
Phases 1–5 run one model, Qwen3.6-35B-A3B, streamed from the SSD at about 1.2–2.5 tok/s, so every reply takes about 2 minutes. You want three models:

| Tier | Model | File |
|---|---|---|
| **fast** (default) | Phi-4-mini-instruct | Q4_K_M, 2.49 GB. Fits fully on the 4 GB GPU |
| **hard** | gpt-oss-20b | MXFP4, 12.1 GB. MoE with ~3.6B active; experts stream from the SSD, and most of it stays in RAM |
| **code** | Qwen3-Coder-30B-A3B-Instruct | UD-Q4_K_XL, 17.7 GB. MoE, experts stream from the SSD |

Your decisions:
- **Default model:** "always fast". You switch manually with `/model hard` or `/model code`.
- **Qwen3.6-35B:** delete it after the new models pass testing.
- **Web search:** DuckDuckGo. No AI model leaves the laptop; only search queries do.

There's room for only one model at a time, because VRAM is 4 GB and RAM is 7.8 GB.

Facts this plan rests on, confirmed by research:
- llama-server b12973 has **router mode**: `--models-preset <ini>` with one INI section of flags per model, plus `--models-max 1`. It loads whichever model the request's `"model"` field names and evicts the last one.
- OpenClaw 2026.12.1 has:
  - `/model <alias>`, which works per session and from Telegram.
  - Per-model `params`: temperature, top_p, extra_body, chat_template_kwargs and thinking.
  - `/think low|medium|high`, which maps to `reasoning_effort` for a `reasoning: true` model. That's what gpt-oss uses.
  - A `duckduckgo` web-search provider.
  - Fallbacks only kick in on errors, and a `/model` pick has no fallback.
- Phi-4-mini tool calling runs only through llama.cpp's **Generic** fallback format, so it's a risk. It gets a gate test with a fallback option (see step 3).

## Step 1: Download (background, resumable, SHA256-checked)
`download-model.ps1 -Repo -File -Sha256` already exists. Run the downloads one after another into `models\`; they need 32.3 GB of the 131 GB free.

| Model | Repo | File | SHA256 |
|---|---|---|---|
| gpt-oss-20b | `ggml-org/gpt-oss-20b-GGUF` | `gpt-oss-20b-MXFP4.gguf` | `27cd6c43…35901` |
| Qwen3-Coder | `unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF` | `Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL.gguf` | `2841aa314d916434860cfb8990347528dcdfe5c350dbcb9d1461dbee88ff2533` |
| Phi-4-mini | `unsloth/Phi-4-mini-instruct-GGUF` | `Phi-4-mini-instruct-Q4_K_M.gguf` | `88c00229914083cd112853aab84ed51b87bdf6b9ce42f532d8c85c7c63b1730a` |

The full gpt-oss hash is `27cd6c432c7672cb812a92f611cf3ba7bbc35928262bb1e1253ff4ee6ae35901`.

Don't run benchmarks while a download is running; it skews the numbers.

## Step 2: Router mode in Pipopiler
- **`config.ps1`:** replace the single-model keys with a `$Pipo.Models` table, one entry per alias (`fast`, `hard`, `code`, plus `max` = Qwen3.6 until it's deleted). Each entry holds:
  - file and sha;
  - ctx;
  - `NCpuMoe`: 99 for the MoE models, 0 for Phi;
  - KV type, ubatch, threads;
  - sampling defaults.

  Shared keys stay global: host, port, `--no-repack`, checkpoints, `--cache-ram`, `--jinja`, metrics, slot-save-path. Add `DefaultModel = 'fast'`.
- **`start.ps1`:** generate `logs\router.ini` from `$Pipo.Models`. Each `[alias]` section gets `model = <abs path>`, `n-cpu-moe`, `c`, `ub`, `ctk`/`ctv` and so on, with `load-on-startup = true` only for the default. Launch `llama-server --models-preset logs\router.ini --models-max 1` plus the global flags, with no `-m`. Keep the WMI detached launch, the pid file and the `/health` poll.
- **Starting points to tune in step 3:**
  - **fast:** `-ngl 99`, no MoE offload, ctx 24k with KV q8_0, ub 1024. If VRAM goes above 3.8 GB, drop to 16k or q4_0. `nvidia-smi` decides.
  - **hard (gpt-oss):** `--n-cpu-moe 99`, ctx 65536, ub 4096. gpt-oss uses sliding-window attention, so keep `--ctx-checkpoints` / `--checkpoint-min-step 512` and check prefix reuse.
  - **code:** same flags as Qwen3.6 today. It's standard attention, so `--cache-reuse 256` works again.
- **`bench.ps1` and `warm-cache.ps1`:** add `-Model <alias>`. It goes into the request body's `"model"` field and into the `?model=` query on GET endpoints and `/slots`. Use per-model slot files (`openclaw-<alias>.bin`). First check that the router proxies `/slots` save and restore for a named model. If it doesn't, persist the cache only for the default model.
- **`pipopiler-service.ps1`:**
  - Health check against the router.
  - At login, restore the cache only for the default (fast) model, which loads at startup.
  - The hourly re-save applies to whichever model is loaded and idle.
- **`stop.ps1`:** no change, since killing the router also kills its child processes.

## Step 3: Benchmark and gate each model
For each alias:
- `bench.ps1 -Model <alias>` with a 2k-token prompt and 64 generated tokens, recording prompt tok/s, generation tok/s, VRAM and free RAM.
- A tool-call smoke test: POST to `/v1/chat/completions` with one dummy tool. It must return a valid `tool_calls` entry.
- Time a model switch: from fast to hard, and from hard back to fast.

**Gates**
- **Phi-4-mini must pass the tool-call test several times in a row.** If it doesn't, use Qwen3.5-4B Q4_K_M instead. Its GGUF is already in LM Studio's models folder, so no download is needed: point the `fast` preset at that file. I'll report which one passed.
- **gpt-oss-20b should generate at least as fast as Qwen3.6** (~1.5 tok/s). Record the result either way.

### Step 3 results (2026-12-04, LM Studio closed, 2k-token prompt, 64 generated tokens)
| Model | Tool calls | Prompt tok/s | Gen tok/s | Switch-in time | Decision |
|---|---|---|---|---|---|
| Phi-4-mini Q4_K_M | **0/6** (prose, no calls) | 54 | 6 (VRAM spill at 24k ctx) | — | ❌ dropped, file deleted |
| **Qwen3.5-4B Q4_K_M** (LM Studio's file) | 6/6 | ~1,750 | **~49** | ~8 s | ✅ **fast**, default |
| gpt-oss-20b MXFP4 | 3/3 | 102–128 | 0.85–1.1 | ~50 s | ❌ dropped (SSD-bound gen), file deleted |
| Qwen3-Coder-30B UD-Q4_K_XL, 64k q8 | 3/3 | 16 | 0.48 | ~26 s | KV spilled out of VRAM |
| **Qwen3-Coder-30B, 32k q4_0** | 3/3 | 87–89 | **1.3** | ~26 s | ✅ **code** |
| **Qwen3.6-35B Q4_K_M** | ✅ (phase 4) | 42–53 | **1.8–3.4** | — | ✅ **hard** (kept; the plan to delete it was reversed) |

- **Lessons:**
  - LM Studio's GUI used ~2.4 GB of RAM. Closing it took gpt-oss generation from 0.7 to 1.1 tok/s.
  - For a standard-attention model on a 4 GB card, the KV cache must fit next to the dense weights, or Windows spills it to shared memory, which is 5× slower.
- **Final tiers:**

  | Tier | Model |
  |---|---|
  | fast | `qwen3.5-4b` |
  | code | `qwen3-coder-30b-a3b` |
  | hard | `qwen3.6-35b-a3b` |

## Step 4: OpenClaw wiring
Update `openclaw/llamacpp.patch.json5`; `openclaw-apply.ps1` applies it.

- **Provider `llamacpp` lists three models**, each id matching a router section: `phi-4-mini`, `gpt-oss-20b`, `qwen3-coder-30b-a3b`. Keep `max` only until it's deleted.
  - Each gets its real `contextWindow`/`contextTokens` and a `maxTokens`.
  - `reasoning: true` only for gpt-oss, with `compat.supportedReasoningEfforts ["low","medium","high"]` and the tool-schema profile `llamacpp`.
- **`agents.defaults.models`:**
  - Aliases `fast`, `hard` and `code`.
  - Per-model `params` with each vendor's recommended sampling:

    | Model | temperature | Other sampling |
    |---|---|---|
    | gpt-oss | 1.0 | top_p 1.0 |
    | Qwen3-Coder | 0.7 | top_p 0.8, top_k 20, repetition_penalty 1.05 (via `extra_body`) |
    | Phi | 0.7 | — |

  - Wrong sampling settings measurably make small models dumber.
  - gpt-oss gets `params.thinking: "medium"`.
- **Defaults:**
  - `agents.defaults.model = "llamacpp/phi-4-mini"`.
  - `agents.defaults.modelPolicy.allow = ["llamacpp/*"]`, so the Telegram picker only shows local models.
- **Web search:**
  - Set `tools.web.search = { enabled: true, provider: "duckduckgo", maxResults: 5 }`.
  - Make sure `web_search` and `web_fetch` are allowed under the `coding` profile and aren't in `tools.deny`.
  - Measure the prompt-size increase with `tools/prompt-tokens.js`.
- **Gateway:** `openclaw config patch --dry-run`, then apply and restart the gateway.
- **Revert:** update `openclaw/revert.patch.json5` to match.

### Step 4 results (2026-12-04, done, commit beea77d)
| Test | Result |
|---|---|
| fast "pong" (cold) | 16-17 s |
| fast tool call (workspace) | 6 s |
| code: PowerShell one-liner | 116 s, correct |
| hard: bat-and-ball | 300 s, correct (5 cents) |
| memory_search | works on the :8081 CPU embeddings server (nomic, ~0.35 GB RAM); index rebuilt; memory folder still empty |
| web_search (DuckDuckGo) | **blocked**: DDG answers every request from Node (OpenClaw) with a bot challenge, on both html. and lite. endpoints; .NET requests pass. Not worked around (that would be evading bot detection). Lite fallback patch kept (`openclaw/ddg-lite-fallback.mjs`). Needs a provider decision: SearXNG (local), Parallel free MCP, or none. |

## Step 5: Smarter replies (beyond the right model)
Status (2026-12-04): in progress.
- Done: sampling per model (step 4); `AGENTS.md` hint (escalate with `/model hard|code`, never invent versions/dates when search fails); fast warm cache re-saved (23.6k tokens, 1.16 GB).
- Found: the fast 4B model still answered "latest llama.cpp release" from memory (made up "v1.1.1") without calling `web_search`. The hint alone doesn't fix that; it needs working search plus maybe a stronger rule.
- Left: check `/think low|medium|high` on hard (each ~5 min); save warm caches for code and hard (the service does it when idle).
1. **Per-model sampling defaults**, from step 4.
2. **Reasoning on demand.**
   - gpt-oss defaults to medium.
   - `/think high` gives the hardest questions more thinking; `/think low` gives quicker hard replies.
   - Phi isn't a reasoning model, so leave thinking off for it.
3. **Grounding.** DuckDuckGo plus `web_fetch` handle facts, news and docs, so small models look things up instead of hallucinating. Memory search with local embeddings stays on.
4. **Self-escalation hint.** Add one line to the agent's workspace `AGENTS.md`: on the fast model, when a task needs multi-step reasoning or real code, tell the user to send `/model hard` or `/model code` instead of guessing. This changes the system prompt once, so the saved cache gets re-saved.
5. **`/think ultra`** adds plan-and-verify passes. Use it on demand only, never as the default, because it multiplies time on the SSD-streamed models.
6. **Optional experiments, not done now:**
   - Speculative decoding for gpt-oss with the 0.9 GB EAGLE3 draft model. It's faster but not smarter, and VRAM is tight.
   - Knowledge graph (phase 6).

## Step 7 (later, plan first): router-aware expert pre-read
This idea comes from kimi-k3-in-c. Its engine knows which experts the router picked for each token and reads exactly those, in parallel, from disk. llama.cpp waits for Windows to page them in on demand, in small chunks. Our external prefetcher (`experiments/01-prefetcher/`) couldn't see the router's choices, which is probably why it gave no gain.

**Idea:** patch llama.cpp so that, once top-k routing finishes for a layer, it issues `PrefetchVirtualMemory` (high queue depth) for exactly those experts' slices. Optionally, also guess the next layer's experts from the current hidden state.

**Before building anything, think through and plan:**
- **Cost:**
  - It needs a custom llama.cpp build: Visual Studio Build Tools plus the CUDA toolkit, installed on D: because C: has only 4 GB free.
  - It means maintaining a patch on top of upstream.
- **Measure first:** how much of reply time is spent waiting on page faults? Use bench numbers with Windows performance counters (disk queue length, hard faults/sec). If generation isn't I/O-bound, stop.
- **Fair A/B:** repeat runs, report the noise floor, and check that output tokens are identical, as kimi-k3-in-c does.
- **Expected gain:** a guessed 10–30% on reply speed, not yet measured.

Status: **done (2026-12-05)** as experiment 5: +46% generation on the hard model, identical output, now the default. See `docs/plans/EXPERTPRE-READ.md` and `experiments/05-expert-preread/README.md`.

## Step 6: Cleanup and docs
- After steps 3–4 pass, permanently delete `models\Qwen3.6-35B-A3B-Q4_K_M.gguf` (19.1 GB), as you decided, and remove the `max` entries.
- **README:**
  - A new "Phase 7: model tiers" section with the benchmark table, switching times and the gate results.
  - A Telegram cheat sheet: `/model fast|hard|code`, `/think low|medium|high`, `/new`.
  - Update the status table.
- Commit and push. `openclaw.json` itself is never committed.

## Files
- `Pipopiler/config.ps1`
- `start.ps1`
- `bench.ps1`
- `warm-cache.ps1`
- `pipopiler-service.ps1`
- `README.md`
- `Pipopiler/openclaw/llamacpp.patch.json5`
- `trim.patch.json5` (web tools)
- `revert.patch.json5`
- the workspace `AGENTS.md` (one line)

`download-model.ps1` and `openclaw-apply.ps1` are reused unchanged.

## Verification
- **Downloads:** SHA256 matches for all three files.
- **Router:** `GET /models` lists `fast`, `hard` and `code`. Only one is loaded at a time; `nvidia-smi` shows VRAM ≤ ~3.9 GB for each.
- **Benchmarks:** `bench.ps1` table filled in for each model. Tool-call smoke test passes for each model.
- **OpenClaw end to end:**
  - `openclaw agent --session-id t7 -m "Reply with just: pong"` runs on fast; time recorded.
  - `--model llamacpp/gpt-oss-20b` with a tool question passes.
  - A coding question on `code` passes.
  - A web question ("latest llama.cpp release?") calls `web_search`.
- **Telegram (your step):** `/new`, then `/model hard`, `/think high`, `/model fast`.
- **Revert:** a dry run of `openclaw-revert.ps1` works.
