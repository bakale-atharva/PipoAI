# Plan: Hermes Agent joins the PipoAI team (agents/hermes)

> **Superseded (2026-12-05).** Hermes's role changed to "learning engine for max". The current plan
> and its done notes are in [.plans/FEEDBACKLOOP.md](../../.plans/FEEDBACKLOOP.md); how it runs is in
> [agents/hermes/README.md](../../agents/hermes/README.md). This file stays as the record of the
> install (MSIX redirect, `HERMES_HOME`) and the VRAM-demotion diagnosis.

## Context
`agents/hermes/README.md` says "planned, not started". Next step: get Nous Research's Hermes Agent running next to `max` (OpenClaw), using only Pipopiler's local models, within the 8 GB RAM / 4 GB VRAM budget, and reachable on Discord through its own bot.

Your decisions:
- **Install:** native Windows (no WSL; it isn't installed and its VM would eat RAM).
- **Model:** the **fast** tier only (Qwen3.5-4B, router id `qwen3.5-4b`, 64k ctx). Hermes refuses anything under 64k context, and hard (48k) and code (32k) are below that. They stay OpenClaw-only for now.
- **Channel:** a **new Discord bot**, with the same access rules as max: DMs only from you, only the workspace server, @mention required.
- **Sharing Pipopiler:** keep one slot (`Parallel = 1`). Requests from the two agents queue, and add a Hermes prompt-cache file.

Facts this rests on (Context7, Hermes docs):
- Native installer: `iex (irm https://hermes-agent.nousresearch.com/install.ps1)`. State goes in `~\.hermes` (`config.yaml`, `.env`).
- Local endpoint: `model.provider: custom` (or `llamacpp`), `base_url: http://127.0.0.1:8080/v1`, `model.default: qwen3.5-4b`, `context_length: 65536`.
- Discord: `DISCORD_BOT_TOKEN` and `DISCORD_ALLOWED_USERS` go in `~\.hermes\.env`; `discord.require_mention: true` goes in config. `hermes gateway install` registers a logon Scheduled Task.
- Toolsets can be disabled (`hermes tools disable <toolset>`), which shrinks the fixed prompt the way `trim.patch.json5` does for max.

## Step 0: Write the plan into the repo
Copy this plan to `docs/plans/HERMES.md` (convention: plans live in `docs/plans/`).

## Step 1: Install (native)
- Run the official installer. Note what it pulls in (Python, Node, ripgrep, FFmpeg) and the disk it uses.
- Record the RAM cost of an idle `hermes` and of the gateway. The OpenClaw gateway plus Pipopiler already run, so free RAM is the lever for SSD-streamed speed.
- `~\.hermes` is never committed, same rule as `~\.openclaw`.
- **Done 2026-12-05:** v0.23.6 (pinned `a6d60eda`), with `-NonInteractive -SkipBrowser -SkipComputerUse`, into `C:\Users\nitin\.hermes` (~3 GB). The installer's default home is `%LOCALAPPDATA%\hermes`, but when it's run from the Claude desktop app (an MSIX package), writes there get redirected into the app's private `Packages\Claude_…\LocalCache`, out of sight of normal shells and the login task. So it was reinstalled with `HERMES_HOME=C:\Users\nitin\.hermes`, which is now a **user environment variable**. Without it, `hermes` falls back to `%LOCALAPPDATA%\hermes`.

## Step 2: Wire Hermes to Pipopiler (repo-side, re-runnable)
New files, following the `agents/openclaw` layout:
```
agents/hermes/
  config/config.patch.yaml    # model/provider/base_url/context_length, toolsets, discord.require_mention, MCP servers
  scripts/hermes-apply.ps1    # merges config.patch.yaml into ~\.hermes\config.yaml  [-DryRun]
  scripts/hermes-discord.ps1  # writes Discord vars from .env.local into ~\.hermes\.env  [-DryRun]
  README.md                   # replaces the "planned" stub
```
- **Model:** custom provider at `127.0.0.1:8080/v1`, `qwen3.5-4b`, `context_length: 65536`, and Qwen3.5's recommended sampling (copy the values from `agents/openclaw/config/llamacpp.patch.json5`).
- **Grounding, same as max:** Parallel search MCP (`search.parallel.ai`, no key) and Context7 MCP (`mcp.context7.com/mcp`, no key) as `mcp_servers`. No hosted model keys anywhere.
- **Trim:** disable toolsets this laptop can't afford or doesn't need: browser (Chromium RAM), image generation, TTS/voice, and any toolset that needs a cloud key. Keep terminal, file, memory, web-via-MCP and cron.
- Read secrets with `scripts/env.ps1` (`Read-PipoEnv`) and never print them.
- **Done 2026-12-05:**
  - **The patch format changed.** PowerShell has no YAML parser, so `config.patch.yaml` holds flat dotted keys, which `hermes-apply.ps1` feeds to `hermes config set`. That keeps Hermes's commented config intact. `pipoai.*` keys are handled by the script: toolsets per platform, a skills keep-list, and `curator pause`.
  - **What changed in Hermes's config:**
    - Named provider `pipopiler` with sampling in `extra_body`, set as the model provider.
    - `auth.adopt_external_logins: false`, so Hermes won't borrow the Claude Code or Codex logins.
    - Title generation and background review off; compression and curator use the main model.
  - **What's left on:** 10 tools on the CLI (terminal, file, memory, session search, skills, todo, clarify, cron, parallel-search, context7) and 5 of 44 skills.
  - **First pong:** answered correctly (`pong`) in **229 s**. Hermes processes peaked at **543 MB** RAM, and free RAM bottomed at 619 MB. The fast model read 7,436 prompt tokens in 194 s, which is **~38 tok/s, against ~1,750 measured**. VRAM was 3,669 / 4,096 MiB, shared with the Claude app, VS Code, Terminal and WebView, so the fast tier probably spilled out of VRAM into shared RAM. That's a Pipopiler problem, not a Hermes one; to be checked before step 3's numbers mean anything.
- **Root cause, found 2026-12-05:**
  - **What happens.** When another process takes VRAM, Windows (WDDM) demotes part of the fast model's GPU memory to shared system RAM, and **it never moves back**.
  - **The cost.** Prompt reading drops from 1,750 to ~45 tok/s and generation from ~40 to ~24 tok/s. Only a reload brings it back (~8 s, plus 1.7 s to restore the cache).
  - **Reproduced** with a throwaway llama-server on `-ngl 99`:

    | State | Fast model memory | Prompt tok/s |
    |---|---|---|
    | Healthy | 3,545 MB dedicated, 292 MB shared | 1,767 |
    | Throwaway server running | 2,912 MB dedicated, 548 MB shared | 45 |
    | After it exited | 3,360 MB dedicated, 484 MB shared | still 46 |

  - **Ruled out.** Restoring the saved 1.16 GB prompt cache doesn't cause it (1,750 tok/s after a restore).
  - **This affects max too.** It's not specific to Hermes.

## Step 3: Measure the fixed prompt
- Point Hermes at `agents/openclaw/tools/dump-server.js` once, capture a real request, and run `tools/prompt-tokens.js` on it (the same method as max's trim).
- Target: no bigger than max's ~8.9k tokens. If it's bigger, trim toolsets or skills more and measure again.
- Smoke test from the CLI: `hermes` → "Reply with just: pong", then one tool call (read a file) and one web search. Record the times.

## Step 4: Prompt cache when the slot is shared
- `Pipopiler/scripts/warm-cache.ps1` already takes `-File`. Save Hermes's warmed prefix as `kvcache/hermes-qwen3.5-4b.bin`.
- **Check first:** does llama-server's host prompt cache (`--cache-ram 1024`) already keep both agents' prefixes? Test it: a max turn, then a Hermes turn, then a max turn, reading `n_prompt_tokens_cache` with `warm-cache.ps1 -Info`.
  - If it does, the Hermes file is only for boot, and swaps cost nothing.
  - If it doesn't, each swap costs one fast-tier cold read (~8k tokens at ~1,750 tok/s ≈ 5 s). Accept that and write it down. Don't build a swap daemon.
- Boot order stays: `preload.ps1` restores the OpenClaw cache. Restore the Hermes file only if the host cache test shows both can coexist.
- Add a `$Pipo` helper if needed so slot-file names aren't hard-coded to `openclaw-` (`Pipopiler/scripts/config.ps1:103` `Get-PipoSlotFile`).

## Step 5: Discord bot
- **You:** create a new application or bot in the Discord Developer Portal, enable **Message Content Intent**, and invite it to the workspace server. You save the Hermes variables to `D:\PipoAI\.env.local` yourself. I never read or print their values, and scripts load them only through `Read-PipoEnv`.
- **Variable names:** `.env.example` gets the names only (`HERMES_DISCORD_TOKEN=`). Before writing `hermes-discord.ps1`, check which names you used in `.env.local` by listing the keys, never the values. Reuse `ATHARVA_DISCORD_ID` (→ `DISCORD_ALLOWED_USERS`) and `WORKSPACE_SERVER_ID`.
- Run `hermes-discord.ps1`, then `hermes gateway start`. Test: a DM from you gets an answer, a DM from anyone else is ignored, and in the server only an @mention gets an answer.
- If Hermes can't restrict to one guild, note that the allowed-users gate covers it.

## Step 6: Stack integration
- `scripts/start-all.ps1`: add `hermes gateway start` after the OpenClaw gateway. `scripts/stop-all.ps1`: add `hermes gateway stop`.
- Autostart: `hermes gateway install` (logon Scheduled Task, one UAC prompt, which you approve).
- Update the root `README.md` (map and components table: hermes → running) and `agents/hermes/README.md` (layout, model, channels, measured numbers, revert steps).

## Critical files
- New: `agents/hermes/{config/config.patch.yaml, scripts/hermes-apply.ps1, scripts/hermes-discord.ps1, README.md}`, `docs/plans/HERMES.md`
- Edit: `.env.example`, `scripts/start-all.ps1`, `scripts/stop-all.ps1`, `README.md`, possibly `Pipopiler/scripts/config.ps1` (slot-file helper)
- Reuse: `scripts/env.ps1` (`Read-PipoEnv`), `Pipopiler/scripts/warm-cache.ps1 -File`, `agents/openclaw/tools/{dump-server.js,prompt-tokens.js}`, the patterns in `agents/openclaw/scripts/openclaw-{apply,discord}.ps1`

## Verification
1. `hermes` CLI starts without the 64k refusal and its startup line shows "Context limit: 65536".
2. Pong, tool call and web search all work on fast. Times recorded.
3. Fixed prompt is ≤ ~9k tokens (prompt-tokens.js).
4. Shared slot: a max reply, then a Hermes reply, then a max reply all succeed, and cache reuse is recorded.
5. Discord access rules pass (you / stranger / mention).
6. `stop-all.ps1` then `start-all.ps1` brings up Pipopiler and both gateways. After a re-login, both bots answer.
7. Free RAM with everything idle is recorded, and max's fast-tier reply time hasn't regressed.

## Out of scope
- hard/code tiers for Hermes (needs 64k on those tiers: a separate experiment-4-style RAM test)
- WSL, Hermes dashboard, Telegram, Mausbot
