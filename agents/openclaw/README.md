# OpenClaw agent "max"

[OpenClaw](https://docs.openclaw.ai) 2026.12.1 runs the agent `max`, reachable on Telegram (`@MaxMakesMoneyBot`) and Discord (`@Max`). New sessions default to `gateway/nemotron` (NVIDIA Nemotron 3.5 Lightning 30B via the local LiteLLM gateway on `127.0.0.1:4000`), while local Qwen tiers remain available via `/model fast|code|hard` on [Pipopiler](../../Pipopiler/README.md). OpenClaw's own state lives in `~\.openclaw` and is **never committed** (it holds the gateway token and channel secrets). This folder holds only the patches and scripts that configure it.

## Layout

```
agents/openclaw/
  config/
    llamacpp.patch.json5     # Pipopiler provider, model tiers, sampling, memory search, web search (MCP)
    trim.patch.json5         # smaller fixed prompt: tool profile, denied tools, skill list
    revert.patch.json5       # back to LM Studio qwen3.5-4b (pre-Pipopiler)
    ddg-lite-fallback.mjs    # patches the DuckDuckGo plugin to retry lite.duckduckgo.com (unused now)
  scripts/
    openclaw-apply.ps1       # applies config/*.patch.json5   [-NoTrim] [-DryRun]
    openclaw-revert.ps1      # applies revert.patch.json5
    openclaw-discord.ps1     # Discord channel from ../../.env.local   [-DryRun]
  tools/
    dump-server.js           # throwaway provider that captures one real request body
    prompt-tokens.js         # token cost per prompt section / tool schema via llama-server /tokenize
```

Changes hot-reload. Restart the gateway (`openclaw gateway restart`) for channel or plugin changes.

## Scheduled jobs

Use model `gateway/sched` (alias `sched`) for scheduled jobs that should run in parallel. It means
"local Qwen if it's free, otherwise a cloud model at once":
- `gateway/local_gate.py` sends the job to local Qwen on slot 1 only when that slot is free and the
  prompt is estimated at 12k tokens or fewer.
- Otherwise LiteLLM falls back to `sched-cloud` (Nemotron, then Groq or Gemini, then FreeLLM).
- Jobs on `gateway/*` models fall back to `llamacpp/qwen3.5-4b` if the gateway itself is down.

Manage jobs at `/brain/scheduled` on the Brain dashboard. From there you can:
- set priority by drag order
- pick each job's model
- turn jobs on and off, run them now, edit their schedule, create and delete them

Edits made while the laptop is off wait until it's back. The plan, with its known limits, is
[.plans/SCHEDULEDTASKS.md](../../.plans/SCHEDULEDTASKS.md).

The Model page (`/brain/model`) shows the gateway's live calls in its Cloud section: which model is
answering now, for whom, and the last few calls. `gateway/pipo_activity.py` writes them to
`~/.pipoai-brain/gateway/activity.jsonl` without prompts or replies, and the probe reads that file
while the page is open. Plan: [.plans/CLOUDVIEW.md](../../.plans/CLOUDVIEW.md).

For using gateway models from your phone or another laptop via Tailscale Funnel, see [gateway/REMOTE.md](../../gateway/REMOTE.md).

## Models (phase 7)

| Telegram/Discord command | Model | Typical reply |
|---|---|---|
| `/model nvidia` (default on `/new`) | NVIDIA Nemotron 3.5 Lightning 30B (via `127.0.0.1:4000`) | seconds |
| `/model lightning` | Same Nemotron 3.5 Lightning, thinking off (gateway group `nvidia-lightning`) | seconds (0.4 s raw "pong") |
| `/model bolt` | NVIDIA Nemotron 3.5 Bolt E4B, small and fast (`nvidia-bolt`, 28k budget until measured) | seconds |
| `/model freellm` | Your FreeLLM router, `auto` (`freellm`, 28k budget: its backends vary) | seconds |
| `/model fast` | Qwen3.5-4B, on GPU | seconds (16 s cold "pong", 6 s tool call) |
| `/model code` | Qwen3-Coder-30B-A3B, SSD-streamed | ~2 min |
| `/model hard` | Qwen3.6-35B-A3B, SSD-streamed, thinking | ~5 min (`/think low` ≈ 520 s on a short question) |

- **Sampling** follows each vendor's recommendation; llama.cpp's defaults are generic.
- **Switching models** costs one model load: ~8 s for fast, ~26–60 s for the big ones.
- **`modelPolicy.allow: ["gateway/*", "llamacpp/*"]`** keeps `/model` to the gateway models (NVIDIA and FreeLLM) plus the local tiers.
- **Lean mode** (`experimental.localModelLean`) runs deferred tools through `dispatch_action`, so that tool must **not** be denied.

## Grounding

- **Memory search:** `nomic-embed-text-v1.5` on Pipopiler's CPU embeddings server (`:8081`). After changing the embedding model, rebuild the index with the gateway stopped: `openclaw gateway stop --force`, then `openclaw memory status --index --agent max`, then `openclaw gateway start`.
- **Web search:** [Parallel's free MCP](https://github.com/parallel-web/search-mcp) (`search.parallel.ai`, no key; queries go to parallel.ai). `send_feedback` is hidden. DuckDuckGo is off, because it answers every request from Node with a bot challenge.
- **Docs and versions:** [Context7 MCP](https://mcp.context7.com/mcp) (no key), the fallback when web search fails.
- **Memory:** the `brain__recall` tool (local MCP server, `apps/brain/agent/recall_server.py`) searches all of max's memory in ~4 ms. It's always visible (`tools.toolSearch.exclude` in `trim.patch.json5`), costs +346 prompt tokens, and `AGENTS.md` says to check it first.
- **Gigs:** `tools/gigs_server.py` (local MCP server) gives max `gigs__find`, `gigs__details` and `gigs__save`. They work over job feeds and APIs that allow automated access: Freelancer RSS, HN, RemoteOK, WWR, Remotive, Jobicy and Himalayas. Each gig is one line, and saved gigs go to `D:\PipoAI\out\gigs\RESEARCH.md`. Upwork, Guru and Reddit block bots. Test: `python tools/gigs_server.py --find "react, next.js"`.
- **Parallel research:** `tools/research_server.py` (local MCP server) gives max `research__fanout(questions, depth)` (always visible). Runs up to 6 public questions concurrently (search -> optional page read -> gateway `free` summary). Privacy guard refuses emails, phone/account numbers, currency amounts, file paths, or names in `out/research-denylist.txt` and logs refusals. Test: `python tools/research_server.py --fanout "q1" "q2" "q3"`.
- **Web reader (`web`):** `tools/web/web_server.py` (own uv venv in `tools/web/.venv`) gives max `web__read(url, goal)` (always visible) and `web__do(task, start_url)` (deferred). A local rules + `nomic-embed-text-v1.5` (`:8081`) kNN classifier (`route_examples.jsonl`) chooses Firecrawl scrape vs `browser-use` (on the gateway `browser` group: Nemotron with thinking off first, other free models as fallback; the shuffled `free` pool timed out on browser-use's ~20 s request limit). Learned outcomes go to the git-ignored `route_learned.jsonl` (they hold max's real goals and tasks); `route_examples.jsonl` stays the hand-written seed. Goals and tasks pass the same privacy guard as `research__fanout`. Gate note: `browser-use` 1.0.9 removed `max_actions_per_step` and `page_extraction_llm` in favor of its Pydantic AI `AxHelpers` REPL, so `web_server.py` wraps `AxHelpers.state` to keep the top ~40 interactive elements by nomic similarity (falling back to built-in `max=3000` limits when `:8081` is offline). No stealth plugins: CAPTCHAs/challenges stop immediately and return `"blocked"`. Built-in `web_fetch` remains as a last resort.
- **Networth.os and Velo:** remote `streamable-http` MCP servers (`networth`, `velo`), configured from `.env.local` via `scripts/openclaw-mcp-secrets.ps1` (writes URLs and bearer tokens to `~\.openclaw\.env` and patches `openclaw.json`, never committed). Pass `-Probe` to expose read-only tools in `tools.toolSearch.exclude` while write tools (trades, cash flows, Velo runs) stay deferred; `AGENTS.md` requires confirming write actions with Atharva first.
- **Workspace rule** (in `~\.openclaw\workspace\AGENTS.md`): on `fast`, suggest `/model hard|code` for hard tasks. For versions and releases, use web search first, then Context7, and never invent versions or dates.

## Long conversations and long answers

Set up on 2026-12-07. Before this, max's compaction summaries ran on the SSD-streamed hard model and timed out, so old turns were dropped without a summary and long chats stalled.

- **Compaction** (`agents.defaults.compaction` in `llamacpp.patch.json5`):
  - The GPU `fast` model always writes the summary: `model`, `thinkingLevel: "off"`.
  - `keepRecentTokens: 12000`.
  - A memory flush saves lasting facts to `memory/YYYY-MM-DD.md` first.
  - `notifyUser` posts "Compacting…".
  - Test on 2026-12-07: `openclaw sessions compact <key>` took 66 s, 29,466 → 2,158 tokens.
- **Pruning:** `contextPruning: cache-ttl, 5m` trims, then clears, old tool results once the prompt cache is cold.
- **Daily reset:** `session.reset` daily at 04:00, after the 03:00 brain build. Yesterday stays reachable through `brain__recall`.
- **Long answers:**
  - The fast model's `maxTokens` is 8192. The hard model stays at 8192, because 56k + 8k fills its 64k window.
  - `AGENTS.md` ("Long Answers and Long Tasks") tells max to send long answers in parts with the `message` tool (`final: false`). Each part is a fresh model call, so the total length isn't capped.
- **Long-running tasks:** the same section says to use automations with `sessionTarget: "isolated"`. Each run starts fresh and appends to a workspace file.
- **Tools:** lean mode removes `message` and `automations`. `tools.alsoAllow` in `trim.patch.json5` brings them back.

## Channels

| Channel | Access |
|---|---|
| Telegram | DMs by pairing approval; groups by allowlist, @mention required |
| Discord | DMs only from `ATHARVA_DISCORD_ID`; only the `WORKSPACE_SERVER_ID` server, @mention required |

Discord is configured by `scripts/openclaw-discord.ps1` from `D:\PipoAI\.env.local`.
- The bot token goes into OpenClaw's secret store (`source: "store"`) and never into config.
- The IDs are written into OpenClaw's local config, not into this repo.
- The bot needs **Message Content Intent** enabled in the Discord Developer Portal.

## The fixed prompt

Every turn starts with the same system prompt and tool schemas. On SSD-streamed models each ~4k tokens of it costs ~1–2 min on a cold read, so `trim.patch.json5` shrinks it: `tools.profile` `coding` instead of `full`, unused and slow tools denied, the skills catalog cut to 5, and Skill Workshop off (its background reviews start extra model runs).

To measure it:
1. Run `tools/dump-server.js` as a throwaway provider and capture one real request.
2. Run `tools/prompt-tokens.js <capture>`.

| | System prompt | Tool schemas | Rendered prompt |
|---|---|---|---|
| Before trim (lean mode, `full` profile) | 7,385 | 4,916 (16 tools; `github_publish` alone 1,459) | ~14,300 |
| After trim (phase 4) | 5,586 | 2,258 (9 tools) | **8,870** |

## End-to-end turns (phase 4, hard tier)

| Model | Cold start after a server restart | Follow-up turn | Generation |
|---|---|---|---|
| **Q4_K_M (19.1 GB)** ✅ | 239 s (8,871 tok at 41 tok/s) | 121 s (284 new tok + 89 reply tok) | **1.9–2.2 tok/s** |
| UD-IQ4_XS (16.5 GB) | **158 s** (8,870 tok at 66 tok/s) | 177 s (284 new tok + 147 reply tok) | 1.4–1.6 tok/s |

- **New sessions reuse the cached prefix.** While the server stays up, a new session only processes ~400 tokens.
- **Even a small prompt costs a pass over the experts.** A few hundred new tokens still take ~60–70 s on the SSD-streamed tiers.

## Revert

Run `scripts/openclaw-revert.ps1`, then `lms load qwen3.5-4b`. This switches OpenClaw back to LM Studio's `qwen3.5-4b` and undoes the prompt trim.
