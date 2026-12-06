# Plan: PipoAI "Brain": a visible memory graph and a live map of the model in RAM and VRAM

## Context
The Hermes learning loop is done (`.plans/FEEDBACKLOOP.md`, steps 0–6). Next is step 4b, persistent memory. You want it **visible and sorted, like a brain you can look at**, built with **Graphify**. In the same app you want a **live map of the model's brain**, showing:
- which layers sit in VRAM, and whether any were pushed into shared RAM (the fast model);
- which MoE experts are in RAM (the SSD-streamed 30B and 35B models);
- experts lighting up as the model picks them.

Your decisions:
- **Every model call runs on our local Pipopiler models.** The graph is rebuilt in full by the hard model at 03:00, and updated by the fast model every 4 hours in the day.
- Graphify for memory.
- All four views.
- **A Next.js app on Vercel, fed by an agent on the laptop.**
- **max can query the memory graph as a tool.**

What already exists, from the exploration:
- `experiments/01-prefetcher/gguf_layout.py` gives tensor names and file offsets for a GGUF (no dependencies).
- `experiments/01-prefetcher/winmem.py` has `RemoteView(pid, file).resident(offsets)`. It uses `QueryWorkingSetEx` to tell whether a page is in RAM, and `probe_position.py` already prints a text version of the map.
- `experiments/05-expert-preread/preread.patch` hooks `ggml_compute_forward_mul_mat_id`. It already knows which experts were picked (`counts[e] > 0`) and the tensor name (`blk.N.ffn_*_exps`), but logs only totals. `build.ps1` rebuilds the DLL.
- `pipopiler-service.ps1` finds the per-model child process (`--alias <id>`) and reads the GPU shared/dedicated counters.
- **Memory sources:**
  - max: `~\.openclaw\workspace\{USER,IDENTITY,SOUL,AGENTS,DREAMS}.md`, `memory\*.md`, `memory\dreaming\{light,rem}\*.md`
  - Hermes: `~\.hermes\memories\{MEMORY,USER}.md` (empty so far) and learned skills `~\.hermes\skills\pipoai-max\*`
  - the transcript digests in `~\.hermes\pipoai\inbox\openclaw\done\*`
- **Graphify** (`uv tool install graphifyy`): writes `graphify-out/graph.json` (NetworkX node-link) with communities and "god nodes", has an `[openai]` extra for OpenAI-compatible endpoints, and an `[mcp]` extra that adds an MCP server.

## Main purpose (your note, 2026-12-06)
**The brain is first a memory system for max.** max's context is small (the fast model gives max ~44k, after a ~9k fixed prompt), so max must **fetch context only when it needs it**, and the fetch must be **fast**. Being able to see the brain comes second. What that means for the build:
- **No model call when max looks something up.** Graphify answers with a walk over `graph.json` (`query`, `explain`, `section`), so a lookup costs milliseconds of CPU, not a model call. The model only runs when the graph is built (03:00 and every 4 h).
- **Small answers.** The `brain` tool returns at most ~1–1.5k tokens per call (Graphify's `--budget`), with the source file and section, so max can pull the exact text (`section`) when the summary isn't enough.
- **Targets (Phase B checks):** a lookup returns in **under 1 s** on the laptop, the tool's definition adds **≤ ~400 tokens** to max's prompt, and max's own memory files stay where they are, so nothing max relies on today breaks.

## Architecture
```
LAPTOP (never exposes a port)                                VERCEL (Next.js app, Clerk login)
 pipo-probe (python, ~40 MB) ── 1 Hz while you watch ──▶ Pusher channel ──▶ /brain/model  (live grid)
   reads GGUF layout + QueryWorkingSetEx + expert-trace ring
   + GPU counters + /models,/slots,/metrics
 brain-build (nightly, after learn-nightly) ─ graph.json ─▶ Vercel Blob (private) ─▶ /brain/memory (graph)
   vault (redacted md) → graphify extract (local LLM, slot 1) → graph.json
 max ── MCP "brain" tool (graphify MCP, stdio) ── queries the same graph.json locally
```

## Phase 0: Save the plan
- First, save this plan to `D:\PipoAI\.plans\SOPHISTICATEDMEMORY.md`, as you asked. Each phase's "Done" notes go there as we go, the way `FEEDBACKLOOP.md` worked. Step 4b in `FEEDBACKLOOP.md` gets a pointer to it.
- **Done 2026-12-06.**

## Phase A: Memory graph with Graphify (local build)
1. **Vault:** a new `apps/brain/agent/build_vault.py` copies the memory sources above into `~\.pipoai-brain\vault\{max,hermes,skills,conversations}\`.
   - It strips anything that looks like a secret, reusing the regex from `hermes-publish.ps1`.
   - Each file gets a short frontmatter: source, agent, date.
   - The vault is machine-local and never committed.
2. **Local models only. No cloud LLM, ever.**
   - Graphify runs with `--backend openai` and `OPENAI_BASE_URL` pointed at a local **slot-pinning proxy**: `apps/brain/agent/slot_proxy.py`, stdlib only, on `127.0.0.1:8082`. The proxy adds `id_slot: 1` and forwards to Pipopiler on `:8080`. On the fast model that's Hermes's slot, so max's cache is never touched. The hard model has one slot, so it uses that one.
   - `brain-build.ps1` locks the backend: it sets `GRAPHIFY_BACKEND=openai`, clears every cloud key variable (`GEMINI_*`, `ANTHROPIC_*`, `MOONSHOT_*`, `DEEPSEEK_*`, `AZURE_*`, `AWS_*`), sets `OPENAI_API_KEY=pipopiler-local`, and refuses to run if the base URL isn't `127.0.0.1`.
   - **Check before building:** that Graphify's openai backend honours `OPENAI_BASE_URL` and a custom model name (Context7 or its source). If it doesn't, point the `ollama` backend at a small local shim.
3. **Two schedules (your choice):**
   - **03:00, full rebuild on the hard model** (Qwen3.6-35B). `learn-nightly.ps1` runs `brain-build.ps1 -Full -Tier hard` after the learning pass and before `preload`, with the time recorded in the report.
     - Expect ~30–90+ min at ~3 tok/s, depending on how big the vault is.
     - The nightly task's time limit goes from 3 h to 6 h. `brain-build` has its own budget, and if it runs out it keeps the previous graph.
   - **Every 4 hours in the day, incremental update on the fast model** (Qwen3.5-4B, slot 1): a new Scheduled Task, "PipoAI brain-update", at 07:00, 11:00, 15:00, 19:00 and 23:00.
     - Graphify's manifest means only files that changed since the last run are re-extracted, so it takes minutes.
     - It skips the run if the hard or code model is loaded, so it never swaps max's model out from under you.
     - It doesn't need to wait for max to be idle, because it runs on its own slot.
   - Both upload the new `graph.json` when they finish (Phase D). Communities become the brain's "regions", and they're labelled.

**Done 2026-12-06:**
- **Installed** `graphifyy[openai,mcp]` with uv. An older `graphify.exe` in `D:\Programs\Python\Scripts` shadows it on PATH (it exits 1 silently), so the scripts call uv's copy by path.
- **Graphify's openai backend works with local models** (checked in its source): `OPENAI_BASE_URL` and `OPENAI_MODEL` are honoured, and the package makes no network calls of its own. One catch: with no backend set, naming communities falls back to the `claude` CLI. `GRAPHIFY_BACKEND=openai` stops that, and `brain-build.ps1` always sets it.
- **Files:** `apps/brain/agent/{build_vault.py, slot_proxy.py, brain-build.ps1, install-brain-task.ps1}`, `apps/brain/README.md`.
- **Vault:** 15 files, ~60 KB: max core 5, dreaming 6, skills 2, conversations 2. Hermes's `MEMORY.md` and `USER.md` are still empty. The `.dreams/session-corpus/*.txt` files are left out (raw session text; the digests cover conversations).
  - **Redaction test:** 6 of 6 planted secrets caught (key=value, Bearer, `sk-`, `ghp_`, a Discord token shape).
  - A first, looser rule also hit "password protected"; it was narrowed.
- **First full build (fast model):** 34 min.
  - **Result:** 88 nodes, 74 edges, 18 communities, from 23 calls, all to `127.0.0.1:8080` on slot 1. Slot 0 was never touched.
  - **Why it was slow:**
    - the fast model was demoted (550 MB shared) for the first ~12 min;
    - two auto-reloads cut requests off (Pipopiler bug, fixed, see below);
    - the 4,096-token output cap made Graphify split chunks down to single files. The cap is now 8,192.
- **Incremental run:** re-extracted only the 2 files that had failed and kept 13. 12 min, giving **113 nodes, 88 edges, 28 named communities** ("Search Skills", "Product Roadmap", "Dreaming Sessions", …).
  - A run with nothing new takes **24 s**.
  - `DREAMS.md` (max's prose dream diary) yields no nodes. Graphify retries it each run for ~2 s; harmless.
  - The fast model still fills the 8k output on `AGENTS.md`, so Graphify slices it. Expect cleaner, fewer regions from the hard model at 03:00.
- **Fake cloud key test:** with fake OpenAI, Anthropic and Gemini keys, and `OPENAI_BASE_URL=https://api.openai.com/v1` in the environment, every call still went to `127.0.0.1:8080` (proxy log).
- **Lookup speed (CLI):** `graphify query` takes ~2.4 s per call and returns ~1k tokens with source files. Most of that is likely Python start-up. Phase B measures the long-running server against the <1 s target.
- **Schedules:**
  - **03:00:** `learn-nightly.ps1` step 6 runs `brain-build.ps1 -Tier hard -Full` before `preload`, even on nights with nothing to learn. The task limit went from 3 h to 6 h (re-registered).
  - **Daytime:** "PipoAI brain-update" is registered for 07:00, 11:00, 15:00, 19:00 and 23:00. It skips while the hard or code model is loaded, and a lock prevents overlapping runs.
- **Pipopiler fixes found on the way** (details in `Pipopiler/README.md`):
  - the demotion reload counted a `/slots` timeout as idle, and cut requests off twice;
  - an empty slot 0 could be saved over max's 487 MB cache file.
  - Both are fixed, and the service was restarted.
  - **One-time cost:** max's saved cache was lost once. max's next message cold-reads ~9k tokens (~5 s), and the cache rebuilds from there.
- **Not verified yet:**
  - the unattended 03:00 hard-model rebuild, and how long it takes;
  - the save path of the `warm-cache` guard when slot 0 is full (only the empty case was tested).

## Phase B: max queries its brain
- Install `graphifyy[mcp]` and register its MCP server in `agents/openclaw/config/llamacpp.patch.json5`, under `mcp.servers.brain` (stdio, `graphify-out/graph.json`, read-only). **Check first** that OpenClaw supports stdio MCP; otherwise run it as streamable-http on `127.0.0.1`.
- Add a line to max's `AGENTS.md`: "for what you know about Atharva, the setup or past work, ask `brain` first."
- Hermes gets the same server, so the learning pass can see the graph.
- Measure how many tokens this adds to max's prompt. If it's over ~400, filter the tool list.
- Measure lookup speed: time 10 typical questions through the MCP server. Target under 1 s each, with answers capped at ~1–1.5k tokens. If Graphify's MCP server is slow to start or too chatty, use a small stdio wrapper around `graphify query/explain/section` with the graph kept in memory.

**Done 2026-12-06:**
- **Stale Graphify removed.** graphifyy 0.8.40 was uninstalled from `D:\Programs\Python` with pip; the other 166 packages there were left alone. `graphify` on PATH is now uv's 0.9 copy.
- **Graphify's own MCP server was too chatty, so max doesn't use it.**
  - It's fast: 4 ms per lookup after a 1.5 s start.
  - But `query_graph` answers with node labels and links only ("NODE Pipopiler", "A --cites--> B"), about 2.4k tokens of mostly noise. max still invented hardware details after reading it.
  - It also has 13 tools, half of them for code repos.
- **Replaced by `apps/brain/agent/recall_server.py`** (stdio, mcp 2.x `MCPServer`, run with Graphify's venv Python). It has one tool: `recall(question, token_budget=1000)`.
  - **How it ranks:** BM25 over the vault's sections, re-ranked by the graph (matched nodes, their files, their 1-hop neighbours).
  - **What it returns:** the notes' **text** with file, section and date, a line of related graph nodes, and "if it's not here, say you don't know".
  - **Upkeep:** it reloads when `graph.json` or a vault file changes, and logs every call to `~\.pipoai-brain\recall.log`.
  - `mcp_bench.py` measures any MCP server over stdio.
- **Speed (target < 1 s):** 10 typical questions answered in a **median of 4 ms** (first call 246 ms, while loading), at 500–1,100 tokens each. The server starts in 1.2 s, once per gateway.
- **max's prompt (target ≤ ~400 tokens):**
  - Fixed prompt (a "pong" turn): 9,966 before, 10,312 after, so **+346**. That covers the tool description (105) and the `AGENTS.md` note.
  - First attempt: as a deferred tool the brain cost only +135, but the 4B model never found it. `tool_search` ranked "graph" tools low for "what's my setup?". So `trim.patch.json5` now keeps `brain__recall` directly visible: `tools.toolSearch.exclude`, in the default `tools` mode.
- **Wiring:**
  - `llamacpp.patch.json5` gets `mcp.servers.brain` (stdio, `toolFilter.include: ["recall"]`).
  - max's `AGENTS.md` Memory section: "check it FIRST … answer only from what it returns".
  - Hermes gets the same server in `config.patch.yaml`, with resources and prompts off, and a "Shared memory" line in `soul.pipoai.md`.
- **Live tests (max, fast model, fresh sessions):**
  - **"What did we do together on December 5?"** max called `brain__recall` and answered in **9 s** from the conversation notes: the $80k/month December 2027 target, the paywall, Android. Correct.
  - **"What do you know about my laptop setup?"** max called `brain__recall` first (24 s), and invented no RAM or CPU this time. It misread some details: code tier as Qwen3.6, fast as "~2 min replies".
  - **Hermes:** when told to use the tool, it called `mcp__brain__recall` (60 ms) and answered correctly. Unprompted, the 4B model didn't call it and said "not set". Hermes's job is learning, so this was left as is.
- **What the memory lacks:** hardware facts (8 GB RAM, i5, RTX 3050 4 GB) appear in no memory file, and the model tiers appear only in passing in `AGENTS.md`. Better answers need these facts in max's `USER.md` or `MEMORY.md`, or Hermes's `USER.md`. That's content, not tooling: the brain picks them up on its next update.
- **Not inventing facts (your request, 2026-12-06):**
  - **In `recall`:**
    - When no returned note contains a word of the question, the answer starts with "NOT IN MEMORY: none of these notes mention ram, cpu … answer 'I don't know'; do not guess". Vague words like "setup" and "max" are never flagged.
    - Notes scoring under 35% of the best match are left out; loosely related notes were what the 4B model stretched into wrong answers.
    - Every answer ends with "Use only facts written in these notes".
  - **A rule for both agents:** "Never invent facts … say 'I don't know' and offer to check". For max it's under Red Lines in its `AGENTS.md`; for Hermes it's in `soul.pipoai.md`.
  - **Tested on max, fresh sessions:**
    - "What's my favourite food?" → "I don't know your favourite food — it's not in my memory. Want me to find out?" (13 s).
    - "December 2027 target?" → $80k/month with the month-by-month plan (11 s). Every figure was checked against the December 5 Discord notes.
    - "How much RAM and which GPU?" → 8 GB and RTX 3050 4 GB, both correct (61 s). It looked them up on the system instead of guessing.
- **Not verified yet:**
  - the recall server's behaviour across a gateway restart, and a Discord turn using it;
  - recall quality after the hard-model rebuild at 03:00.

## Phase C: Live model brain map (laptop agent)
> **2026-12-06:** Phase C2 (trace ring and live helper activity) and the new 3D Jarvis-style `/brain/model` are planned in [`BRAINVIEW.md`](BRAINVIEW.md). That plan replaces the C2 notes below wherever they differ.

1. **`apps/brain/agent/pipo_probe.py`**, built from `gguf_layout.py`, `winmem.py` and the child-pid lookup:
   - Extends the GGUF reader to parse tensor dimensions and type, to get `n_expert` and the bytes per expert (`nb02`), so each expert gets its own byte range. The layout is cached per model.
   - **Big models:** once a second, samples 2 pages per expert per gate/up/down tensor with one `QueryWorkingSetEx` call. That gives a grid of layers × experts showing the fraction in RAM.
   - **Fast model** (dense, all on GPU): a layer stack from the GGUF, plus the process's dedicated and shared GPU memory (from the demotion check), with a "demoted" overlay.
   - Also: system RAM, VRAM, SSD read rate, `/models`, `/slots` (busy per slot) and `/metrics` (tok/s; the router has `--metrics` but nothing reads it yet).
   - **Limit:** pages cached in RAM but outside the process's working set (the standby list) don't show up. That's labelled as such in the UI.
2. **Live expert activity:** extend `preread.patch`:
   - On each `mul_mat_id` call, write `{layer, tensor, picked-expert bitmap, timestamp}` into a named shared-memory ring buffer, `Local\PipoExpertTrace`, 4 MB.
   - Enabled by `PIPO_TRACE=1`, which `start.ps1` sets alongside `PIPO_PREREAD`.
   - Rebuild with `build.ps1`, then A/B check that generation speed is unchanged (`preread-ab.ps1`).
   - The probe reads the ring and turns it into "heat" that fades over a few seconds.
   - The fast model is dense, so it has no expert activity.
3. **Push only while someone is watching:**
   - Once a second the probe publishes a compact frame (a bitmap plus heat bytes, base64, about 10 KB) to a private **Pusher** channel. It does this only when the channel has subscribers, which it checks every 10 s.
   - Otherwise it publishes nothing, so laptop and network cost stay near zero.
   - It runs as a hidden background process, started by `start-all.ps1` and stopped by `stop-all.ps1`.
   - Keys come from `.env.local` via `Read-PipoEnv`.

### Phase C1 done (2026-12-06): the probe, without the trace
- **`apps/brain/agent/gguf_map.py`:**
  - The GGUF reader now gives each tensor's shape and type, `n_expert`, and the bytes per expert. The expert is the slowest dimension, so expert e is the contiguous run `offset + e × size/n_expert`.
  - Layouts are cached in `~\.pipoai-brain\probe\layout-*.json`; a model is parsed in ~0.5 s.
  - **hard** (qwen35moe): 40 layers × 256 experts (8 used per token), 10.35 of 12.29 GiB in experts.
  - **code** (qwen3moe): 48 layers × 128 experts, 11.03 of 11.96 GiB.
  - **fast** (qwen35): 32 dense layers, 2.51 GiB.
- **`apps/brain/agent/pipo_probe.py`** (stdlib + ctypes, no installs):
  - **Finding the model:** finds the llama-server child by `--alias` via `NtQueryInformationProcess`, so there's no WMI call each tick, and reads the model path from its own `--model` flag.
  - **MoE models:** 2 pages per expert per gate/up/down tensor, asked in one `QueryWorkingSetEx` call. That's 61,440 pages on the hard model and 36,864 on code. Each cell is 0–15 (the fraction resident).
  - **Grid encoding:** 4 bits per cell, then zlib, then base64.
  - **Dense model:** layer sizes, plus the process's dedicated and shared GPU memory from PDH. `demoted` is set when shared > 320 MB, the service's threshold.
  - **Every frame:** RAM, standby cache, VRAM, SSD read MB/s, the slots (busy, prompt or gen phase), live gen tok/s, and the server's average speeds.
  - **Live tok/s** comes from each busy slot's `n_decoded`. `/metrics` totals only grow when a reply ends, which gave a false 95 tok/s in the first test.
  - **Pusher:** publishes to `private-pipo-model`, event `frame`, only while the channel is occupied (checked every 10 s). The HTTP API is signed with HMAC-SHA256, and the signature was checked against Pusher's documented example. Nothing listens on a port. It is single-instance (mutex `Local\PipoProbe`) and logs to `~\.pipoai-brain\probe\probe.log`.
  - **Local tests:** `--print N` shows a text map and `--json` prints one frame; neither uses Pusher.
- **`apps/brain/agent/pipo-probe.ps1`:**
  - Reads the four `PUSHER_*` keys with `Read-PipoEnv` and hands them to a hidden Python process through its environment; values are never printed.
  - Passes model → tier from `config.ps1`. `-Stop` stops it.
  - Without keys it says "skipped" and starts nothing.
  - `start-all.ps1` and `stop-all.ps1` call it. `.env.example` lists the keys.
- **Verified:**
  - **Grid vs reference:** with the hard model loaded and a prompt running, the probe's per-layer residency matched `probe_position.py` sampled at the same instants. Over 50 s the mean per-layer difference was 0.041 on a 0–1 scale (worst second 0.051), and both showed the same gap in layers 6–13.
  - **Expert MB vs working set:** the probe's "experts in RAM" estimate (~1,000 MB) tracked llama-server's working set (~1,020 MB).
  - **Live speed:** 4–5.5 tok/s while the server timed that reply at 4.54 tok/s.
  - **Frames:** 0.9 KB for fast, 1.6–2.6 KB for hard, well under Pusher's 10 KB limit. Sampling takes ~1 ms on fast and 17–85 ms on hard (the high end while the SSD streams).
  - **Probe cost:** CPU 0.1–0.4% of the machine (limit 3%) and 10–42 MB of RAM (limit 60 MB). The low RAM figures are Windows trimming its working set when RAM is full.
  - **Fast model now:** 3,732 MB on the GPU and 166 MB shared (healthy).
  - **Gate:** with a stand-in Pusher, 10 frames went out in the 10 s the channel was occupied and none after. A second copy exits at once. The launcher skips without keys, and `-Stop` stops it.
- **Not verified:** a real Pusher round trip, because the `PUSHER_*` keys aren't in `.env.local` yet. That gets tested with Phase D, when the page subscribes.
- **Finding:** during generation the hard model keeps only ~1 GB of its 10.6 GB of experts in its working set and streams ~550–700 MB/s from the SSD, with only ~300–800 MB of standby cache. That's the 8 GB RAM limit at work, and the map will make it visible.

## Phase D: Next.js app on Vercel (`apps/brain/web`)
> **2026-12-06:** the model page fix (it missed short replies) and the new 3D `/brain/memory` with live recall are planned in [`MEMORYVIEW.md`](MEMORYVIEW.md), which also covers `upload.py`. That plan replaces the memory-page notes below wherever they differ.

- **Stack:** current Next.js (App Router, TypeScript; check the version with Context7 first), Clerk login restricted to your account only (you already use Clerk), Pusher (private channel, authorized by an API route that checks Clerk), and Vercel Blob (private) for `graph.json`. Read the dataviz skill before building any chart.
- **Pages:**
  - `/brain/model`: a canvas grid of layers × experts.
    - Colours: dim = in RAM, bright = active now, fading = recent.
    - Shows the model name and tier, tok/s, the two slots' status, RAM/VRAM/SSD gauges, and a "laptop offline" banner if no frame arrives for 15 s.
    - For the fast model: a VRAM layer stack with the demotion overlay.
  - `/brain/memory`: the Graphify graph drawn with **sigma.js + graphology** (WebGL, handles thousands of nodes).
    - Coloured by community (brain regions); node size by degree, so god nodes stand out.
    - Filters: max, Hermes, skills, conversations, and a date range.
    - Click a node to see its label, source file, links and Graphify's confidence.
    - A search box.
  - `/`: an overview with both views as thumbnails, plus what was learned last night (from the report, uploaded with the graph).
- **Upload:** after `brain-build`, `apps/brain/agent/upload.py` sends `graph.json` and a summary to Vercel Blob through an authenticated API route, `/api/ingest`, with an HMAC secret from `.env.local`.
- **Deploy:** `vercel deploy` from the laptop. You log in to the Vercel CLI yourself. Environment variables: Clerk, Pusher, Blob, `INGEST_SECRET`.

## Accounts and keys you'll set up (key names checked, never values)
- Vercel: CLI login and a project.
- Clerk: an app, and the user it allows.
- Pusher Channels: an app (free tier).
- New lines in `.env.local`: `BRAIN_INGEST_SECRET`, `PUSHER_APP_ID`, `PUSHER_KEY`, `PUSHER_SECRET`, `PUSHER_CLUSTER`, `BRAIN_URL`. The Vercel-side copies are set with `vercel env add`.
- **Privacy note:** memory content (the graph) will be stored in Vercel Blob, which is private and behind Clerk. The redaction step strips secrets first. Nothing from the laptop is reachable from outside; the laptop only pushes out.

## Order and checkpoints (you approve before each phase)
0 (save the plan) → A (memory graph, local) → B (max's brain tool) → C1 (probe without the trace) → D (app with model + memory pages) → C2 (trace patch + live heat).

## Critical files
- **New:** `apps/brain/agent/{build_vault.py, slot_proxy.py, pipo_probe.py, upload.py, brain-build.ps1}`, `apps/brain/web/**`, `apps/brain/README.md`
- **Edit:**
  - `experiments/05-expert-preread/preread.patch` (trace ring) and `build.ps1`
  - `Pipopiler/scripts/start.ps1` (`PIPO_TRACE`)
  - `scripts/start-all.ps1` and `stop-all.ps1` (probe)
  - `agents/hermes/scripts/learn-nightly.ps1` (brain-build step)
  - `agents/openclaw/config/llamacpp.patch.json5` (brain MCP)
  - `.env.example`, root `README.md`, `.plans/FEEDBACKLOOP.md` (4b)
- **Reuse:**
  - `experiments/01-prefetcher/{gguf_layout.py, winmem.py, probe_position.py}`
  - `scripts/env.ps1` (`Read-PipoEnv`)
  - the child-pid lookup and GPU counters in `pipopiler-service.ps1`
  - `Pipopiler/scripts/config.ps1` (`Test-PipoBusy`, model paths)

## Verification
1. **A:**
   - The vault holds the expected files, and a secret planted in a test file is redacted.
   - `graphify extract` finishes on the local model. The server log shows `selected slot by id (1)`, and max's slot 0 cache survives (same test as step 5b).
   - `graph.json` has communities. Record the time it took.
   - With a fake cloud key set in the environment, `brain-build` still talks only to `127.0.0.1` (check the proxy log).
   - A forced daytime run on the fast model re-extracts only the changed files.
2. **B:** ask max "what do you know about my setup?". It calls the `brain` tool and answers from the graph. Record max's prompt size before and after.
3. **C1:**
   - Load the hard model and run a prompt. The probe's residency grid matches `probe_position.py`'s bars, layer by layer.
   - Probe RAM stays under 60 MB and CPU under 3%.
4. **C2:**
   - The trace ring fills during generation.
   - Generation speed in `preread-ab.ps1` is within noise of the build without the trace.
5. **D:**
   - Logged out, every page and API route is denied.
   - Logged in, the memory graph renders.
   - The live grid updates about once a second while generating, and shows "offline" 15 s after `stop-all`.
   - With no viewer, the probe publishes no frames (check the Pusher dashboard).

## Out of scope
- The Windows `.exe` monitor
- Mausbot
- Pages cached in the standby list (needs `NtQuerySystemInformation`; later, if the gap matters)
- Honcho (skipped)
