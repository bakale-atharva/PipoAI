# Plan: free APIs around local max (research fan-out, web stack, Nemotron brain, Networth.os + Velo MCP)

## Context
max runs only on local models (Pipopiler: one model at a time on 8 GB RAM / 4 GB VRAM), so research is slow and serial, web reading is limited to `web_fetch` + Parallel search, and the brain graph takes hours on the hard tier. You decided:

- **Stay free; local where possible.** max's own thinking (chat, orchestration, deep research) stays on local Qwen.
- **Privacy rule (answer A):** only **public** research sub-queries go to free LLM APIs. Memory, Networth.os data and conversations never do.
- **One exception:** the brain's memory graph is built by **NVIDIA's hosted Nemotron** (redacted vault notes leave the laptop, by your choice).
- **Free APIs:** all you can get — OpenRouter (free models), Groq, Gemini free tier, NVIDIA build.nvidia.com — pooled with failover.
- **Web:** hosted Firecrawl free tier first; browser-use when scraping fails; browser-use is driven by the free API.
- **Classifier (both):** decides scrape vs browse, and trims each page's elements before browser-use's model sees them.
- **MCP:** Networth.os and Velo are remote HTTP MCP endpoints.

The README's "no cloud models" rule becomes: *local by default; public research and the brain build may use free APIs.*

## Part 0 — Keys and the free-API gateway (foundation)
- `.env.example` adds: `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `FIRECRAWL_API_KEY`, `NETWORTH_MCP_URL`, `NETWORTH_MCP_TOKEN`, `VELO_MCP_URL`, `VELO_MCP_TOKEN`. You fill `.env.local`.
- New `gateway/` folder: **LiteLLM proxy** on `127.0.0.1:4000/v1` (loopback only, one local master key).
  - `gateway/litellm.config.yaml` (no secrets; reads `os.environ/...`). Model groups:
    - `free` — every free chat model whose key is set; `simple-shuffle` routing, per-deployment `rpm` caps, cooldown + retry on 429/5xx, fallback to the next provider.
    - `free-small` — fastest small models (Groq first), for summaries and element picking.
    - `nemotron` — NVIDIA API only; exact model id picked at build time from NVIDIA's `/v1/models` (a Nemotron 3.x/3.5 instruct model).
  - Logging of prompt bodies **off**.
  - `gateway/gateway.ps1` start/stop (detached, pid file, `/health` poll — same pattern as `Pipopiler/scripts/start.ps1`), keys loaded via `scripts/env.ps1` `Read-PipoEnv`. Hooked into `scripts/start-all.ps1` / `stop-all.ps1`. Skips providers with no key.
- The free models are **not** added to OpenClaw's model list or `modelPolicy.allow`, so max's chat can never run on them.

## Part 1 — Parallel research tool (`research` MCP server)
Local MCP server `agents/openclaw/tools/research_server.py` (same style as `gigs_server.py`, stdio, uv python):
- `research__fanout(questions: list[str], depth: "quick"|"read")` — up to ~6 public questions at once, run concurrently:
  search (Parallel MCP API / Firecrawl search) → read top pages (Part 2's reader) → summarize each with `free` via the gateway → return one compact block per question with sources. max (local Qwen) does the planning and final synthesis.
- **Privacy guard (answer A):** tool description says public web questions only; a filter refuses questions containing emails, phone/account-like numbers, currency amounts, file paths, or names from a small denylist file (`out/research-denylist.txt`, git-ignored). Refusals are logged.
- Register in `agents/openclaw/config/llamacpp.patch.json5` (`mcp.servers.research`); keep `research__fanout` always visible in `trim.patch.json5` (`toolSearch.exclude`).
- Workspace `AGENTS.md`: "for research with several sub-questions, call `research__fanout` once; never put memory, finances or conversation details in it."

## Part 2 — Web reader: Firecrawl → browser-use, with the classifier (`web` MCP server)
New `agents/openclaw/tools/web/` (own uv venv: `firecrawl-py`, `browser-use`, Playwright Chromium):
- `web__read(url, goal)` and `web__do(task, start_url)`.
- **Router classifier (scrape vs browse), local and free:** rules first (file types, known static domains, task verbs like "click/log in/fill" → browse), then a kNN over labeled examples embedded with **nomic-embed on Pipopiler's `:8081`** (already running, CPU, no GPU slot). Seed ~50 examples in `web/route_examples.jsonl`; every fallback outcome is appended so it learns.
- **Scrape path:** Firecrawl `scrape` (markdown, main content only). "Failed" = HTTP error, empty/near-empty markdown, login wall, or out of credits → browser-use.
- **Browse path:** browser-use `Agent` with `llm` = gateway `free`, `page_extraction_llm` = `free-small`, low `max_actions_per_step`, step and time limits.
- **Element filter:** before each step, rank the page's interactive elements by nomic similarity to the goal and pass only the top ~40. *Gate:* confirm in browser-use's current docs (Context7) which hook allows this (custom DOM/state processing or tools); if none, fall back to its built-in attribute/viewport limits and record that.
- **No bot-detection evasion** (same rule as the DuckDuckGo decision): no stealth plugins; on a CAPTCHA/challenge it stops and reports "blocked".
- Firecrawl credits: track usage via its API; at low credits route straight to browser-use.
- Register in `llamacpp.patch.json5`; `web__read` always visible. Built-in `web_fetch` stays as a last resort.

## Part 3 — Brain graph on NVIDIA Nemotron
- `apps/brain/agent/slot_proxy.py`: add `--upstream gateway` mode → forwards to `127.0.0.1:4000` with model group `nemotron` (still loopback, still logs every call; no `id_slot`/thinking edits in this mode). Default stays Pipopiler.
- `apps/brain/agent/brain-build.ps1`: `-Tier nemotron`. Graphify still only sees the loopback proxy and the local key, so the existing "refuse non-loopback" and "clear cloud keys" guards stay unchanged. Larger chunk size (NVIDIA context is big); a concurrency/rpm cap from the gateway.
- `build_vault.py`'s secret redaction runs as today before anything leaves.
- Schedules: `install-brain-task.ps1` 4-hourly updates and `agents/hermes/scripts/learn-nightly.ps1` step 6 use `-Tier nemotron`; if the gateway or quota fails, **fall back** to `-Tier fast` / `-Tier hard` and note it in the report.

## Part 4 — Networth.os and Velo MCP servers
- `llamacpp.patch.json5` `mcp.servers`: `networth` and `velo`, `transport: "streamable-http"`, URL + bearer header from `.env.local` (via OpenClaw's secret store/env substitution — confirm the supported syntax in OpenClaw docs; if only literal values work, a small `scripts/openclaw-mcp-secrets.ps1` writes them into `~\.openclaw` like `openclaw-discord.ps1` does, never into the repo).
- Start with read-only tools visible; write tools (e.g. recording trades/cash flows, launching Velo runs) stay deferred and `AGENTS.md` says to confirm with you before using them.
- Hermes gets the same two servers in `agents/hermes/config/config.patch.yaml` only if you want it later (not in this plan).

## Order
Part 4 (small, independent) → Part 0 → Part 1 → Part 2 → Part 3. Each part is committed separately with its README updates (`README.md` table + privacy rule, `agents/openclaw/README.md` Grounding, `apps/brain/README.md`).

## Files
- New: `gateway/litellm.config.yaml`, `gateway/gateway.ps1`, `agents/openclaw/tools/research_server.py`, `agents/openclaw/tools/web/{web_server.py,route_examples.jsonl,pyproject.toml}`
- Changed: `.env.example`, `scripts/start-all.ps1`, `scripts/stop-all.ps1`, `agents/openclaw/config/llamacpp.patch.json5`, `agents/openclaw/config/trim.patch.json5`, `apps/brain/agent/slot_proxy.py`, `apps/brain/agent/brain-build.ps1`, `apps/brain/agent/install-brain-task.ps1`, `agents/hermes/scripts/learn-nightly.ps1`, workspace `AGENTS.md`, READMEs
- Reused: `scripts/env.ps1` (`Read-PipoEnv`), `agents/openclaw/scripts/openclaw-apply.ps1`, `apps/brain/agent/mcp_bench.py` (prompt cost + latency of new MCP tools), `agents/openclaw/tools/prompt-tokens.js`

## Verification
- **Gateway:** `GET 127.0.0.1:4000/v1/models` lists `free`, `free-small`, `nemotron`; a burst of 20 requests survives a forced 429 on one provider (fails over); not reachable from another machine.
- **Research:** `python research_server.py --fanout "q1" "q2" "q3"` returns 3 sourced answers faster than serial; a question with an email/amount is refused. Through max on Telegram: one research question triggers one `research__fanout` call (check gateway log: only public text).
- **Web:** classifier picks scrape for a docs page and browse for "fill the search box on X"; a page Firecrawl returns empty falls back to browser-use; a CAPTCHA page returns "blocked". Time per browser-use step with vs without the element filter.
- **Brain:** `brain-build.ps1 -Tier nemotron` builds a graph; proxy log shows calls only to `127.0.0.1:4000`; with `NVIDIA_API_KEY` unset it falls back to local and says so; `recall_server.py --ask` still answers.
- **MCP:** `mcp_bench.py` on networth/velo; max answers "what's my net worth?" from Networth.os; a write action asks you first.
- **Prompt size:** `prompt-tokens.js` before/after; keep the added always-visible schemas under ~600 tokens.