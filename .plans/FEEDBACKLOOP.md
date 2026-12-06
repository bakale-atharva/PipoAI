# Plan: Hermes as PipoAI's learning engine (makes max stronger the more you use it)

## Context
Roles in the agent team:
- **max (OpenClaw)** does the work. (Mausbot, once planned as the always-on part, was dropped on 2026-12-06.)
- **Hermes** exists only to **learn**. It turns what happens in use into skills, gets better over time, and hands those skills to max. The more you use max (and Hermes), the stronger max gets.

What was done so far, and what changes:
- Hermes v0.23.6 is installed in `C:\Users\nitin\.hermes` (`HERMES_HOME` user env var).
- `agents/hermes/{config/config.patch.yaml, scripts/hermes-apply.ps1}` wire it to Pipopiler's fast tier.
- **Wrong for this purpose:** step 2 turned off the learning loop (skill-creation nudges, background review, the curator), copying max's "no extra model runs" trim. This plan turns it back on, but moves the heavy learning to a **nightly hard-tier batch**.
- **Found while debugging the 229 s pong:** the fast tier gets stuck at ~45 tok/s once any other app takes VRAM, until it's reloaded. That slows max too, so it's fixed first.

Your decisions:
- **Learns from both:** max's transcripts, and you teaching Hermes directly.
- **Learner model:** Qwen3.6-35B (hard tier), in a **nightly batch** while you're idle. Hermes's chat stays on the fast tier (it needs 64k context).
- **Publishing:** **you approve each skill** before it reaches max.
- **Discord:** Hermes gets its own bot, for teaching and approvals.

Facts this rests on (Context7):
- **OpenClaw:**
  - `openclaw transcripts list --json` and `openclaw transcripts path <s> --transcript` expose max's sessions; the store is `~\.openclaw\agents\max\agent\openclaw-agent.sqlite`.
  - Skills load from `<workspace>/skills` (grouped subfolders allowed, e.g. `skills/learned/<name>/SKILL.md`). They're filtered by `agents.defaults.skills`, which `trim.patch.json5` sets to 5 names and `openclaw-apply.ps1` *replaces* on every run.
- **Hermes:**
  - Skills are SKILL.md, the same format as OpenClaw's. Agent-created and `/learn`-taught skills are tracked as learned.
  - Cron jobs can be pinned to a provider and model (`hermes cron edit <id> --provider --model`) and deliver to a platform.
  - The curator and background review take an auxiliary model.
- **Not to use:** `hermes import-agent openclaw` / `claw cleanup` migrate *away* from OpenClaw, and cleanup renames `~\.openclaw`.

## Step 0: Save the plan, then fix the stuck fast tier (prerequisite, helps max too)
- First, save this plan to `D:\PipoAI\.plans\FEEDBACKLOOP.md`, as you asked. `docs/plans/HERMES.md` stays as the record of the install and the debugging so far.
- In `Pipopiler/scripts/pipopiler-service.ps1`, inside its existing 15 s loop:
  - Read the fast llama-server's `\GPU Process Memory(pid_N*)\Shared Usage` counter.
  - If it's more than ~120 MB above the value right after load (healthy: ~230–290 MB; stuck: 420–550 MB) and the slot is idle (`/slots` `is_processing`), unload the model and run `preload.ps1` (reload ~8 s + cache restore ~1.7 s). Log it to `service.log`.
- Record the baseline in `Pipopiler/README.md` and add a "known gap" note.

**Done 2026-12-06:**
- **What changed from the plan:** an absolute threshold, not "baseline + 120 MB". A model that loads while VRAM is already contended starts out demoted, so a baseline taken then would hide the problem.
- **Where:** `pipopiler-service.ps1` has new params `-DemoteCheckSec 30 -DemoteSharedMB 320 -DemoteBackoffMin 10`. The threshold was 400 at first; lowered to 320 the same morning after a partial demotion at 396 MB slipped under it, made Hermes's first Discord reply take 274 s, and was repaired at 320 right after.
  - It finds the router's child process for the default model by its `--alias <id>` command line, and sums that PID's `\GPU Process Memory(pid_N_*)\Shared Usage`.
  - **Trigger:** over 320 MB on 2 readings in a row, the slot idle, and the fast model loaded. Nothing is checked while the hard or code model is loaded.
  - **Repair:**
    1. `warm-cache.ps1 -Save`, so max keeps its current context
    2. `POST /models/unload` (llama.cpp router; it stops the child process and frees all its GPU memory)
    3. `preload.ps1`, which reloads the model and restores the cache
  - At most once per 10 min, so a hog that's still running can't cause a reload loop. Every step is logged to `Pipopiler\logs\service.log`.
- **Tested** with a throwaway llama-server, the fast model on GPU at port 8099:

  | | Fast model shared memory |
  |---|---|
  | Baseline | 204 MB (3,633 MB dedicated) |
  | Hog running | 586 MB |
  | Hog stopped | still 586 MB (reproduced: it doesn't recover on its own) |
  | Service caught it 11 s later | |
  | Save 20.5 s (slow while demoted) + reload 7 s + restore 2.3 s | |
  | After repair | **204 MB** |

  About 40 s from detection to healthy.
- **Not measured:** prompt speed after the repair. A test prompt would overwrite max's warm cache, so I didn't run one. 204 MB shared matches the healthy state, which measured ~1,767 tok/s.
- **Side note:** if the OpenClaw gateway restarts during the nightly hard-tier run, the gateway hook's `preload.ps1` can swap the fast model in between Hermes's calls. The router loads the hard model again on Hermes's next request, so that costs one reload (~30–60 s) and doesn't fail the run.

## Step 1: Turn the learning loop back on (`config.patch.yaml`)
- Revert:
  - `skills.creation_nudge_interval: 15`
  - `auxiliary.background_review.enabled: true`
  - in `hermes-apply.ps1`: `curator resume` instead of `pause`
- Keep title generation off. Keep the no-cloud settings (`auth.adopt_external_logins: false`, telemetry off).
- **Daytime vs night.** During the day, background review and curator use the fast model (short and cheap). The deep pass is the nightly job (step 3).
- **Context limit.** Point the hard model at the same `pipopiler` provider (`qwen3.6-35b-a3b`). **Check first** whether Hermes's 64k minimum applies to a pinned cron or auxiliary model at 48k.
  - If it does, the fallback is to raise the hard tier to 64k, with a RAM and speed test in the style of experiment 4, as its own step.
- Skills keep-list: keep `hermes-agent` (it knows how to use itself). Learned skills are never disabled.

**Done 2026-12-05:**
- **Learning loop back on.** `skills.creation_nudge_interval: 15`, `memory.nudge_interval: 10`, background review on (provider main), curator resumed.
- **Learned skills are safe.** `hermes-apply.ps1` now disables only names in `skills\.bundled_manifest`, so skills Hermes learns are never switched off by a re-apply.
- **64k check, read from the source** (`agent/agent_init.py` `_enforce_minimum_context`): it runs for every agent Hermes builds, cron jobs included.
  - A job pinned to the 48k hard tier is refused, unless the global `model.context_length: 65536` masks the server's real 48k. Masking would let a long batch overflow.
  - **Decided and done:** the hard tier is raised to **64k + q4_0** (`config.ps1`, OpenClaw `contextWindow 65536` / `contextTokens 56000`), with no benchmark, at your call. The router serves `n_ctx` 65536, the model loads in 9 s, and VRAM is 3.76 GB.
- **Memory integration (step 4b)** waits until Hermes itself is fully set up.

## Step 2: Feed max's transcripts to Hermes
**Done 2026-12-05:**
- **How it works.** `export-max-transcripts.ps1` runs `openclaw sessions --json`, then `openclaw sessions export-trajectory` per changed session (redacted). It condenses `events.jsonl` (12.7 MB for the main session) into a markdown digest: user and max text (thinking dropped), tool calls (args ≤300 chars), and results (≤400 chars), with failures flagged `[FAILED exit=N]`.
- **Filters and caps:** incremental by event `seq`; skips sessions with no person; excludes `:explicit:` / `:diag-` benchmark sessions; ≤12k chars per session, ≤60k per run, 3-day window. Raw bundles are deleted after parsing.
- **Speed:** first full run 291 s (42 sessions, ~7 s per export); incremental re-run with nothing new 9 s.
- **First real inbox:** 2 digests (main 12.3k chars, Discord 4k). They already show learnable failures: max ran `wttr.in/...` as a shell command, and called `parallel-search__web_search` without `objective`/`search_queries`.
New `agents/hermes/scripts/export-max-transcripts.ps1`:
- Use `openclaw transcripts list --json`, take sessions newer than the last run (`~\.hermes\pipoai\last-export.json`), and copy each transcript into `~\.hermes\pipoai\inbox\openclaw\` (machine-local, never committed).
- Skip heartbeat and empty sessions. Keep the inbox to the most recent N days, so a night's batch fits in the hard tier's context.

## Step 3: Nightly learning job (Hermes cron, hard tier)
**Done 2026-12-06 (wrapper route, not Hermes cron):**
- **Why not cron:** Hermes cron needs the gateway (or `cron tick`) running and has no post-step. The fast model must be reloaded every time, even after a crash, so a wrapper does it in `finally`.
- **Files:**
  - `agents/hermes/config/learn-nightly.md` is the prompt: who max is, what to look for, at most 3 skills per night in category `pipoai-max`, and an ending `PROPOSALS … END PROPOSALS` block.
  - `agents/hermes/scripts/learn-nightly.ps1`, in order:
    1. Takes a lock file.
    2. Waits for an idle slot: two idle readings 30 s apart, up to 30 min.
    3. Runs the export.
    4. Hashes the learned skills.
    5. Runs `hermes chat --query-file … --oneshot --provider pipopiler-hard -m qwen3.6-35b-a3b -t skills,session_search --reasoning low --max-turns 40 --run-budget 7200`.
    6. Diffs the skills on disk, then merges them with the reasons from the PROPOSALS block into `~\.hermes\pipoai\proposals.json` (status `pending`).
    7. Moves the studied digests to `inbox\done\<stamp>`, only on exit 0.
    8. Writes `pipoai\reports\<stamp>.md`.
    9. Always runs `Pipopiler\scripts\preload.ps1`.
  - `config.patch.yaml` adds a `pipopiler-hard` provider: same endpoint as `pipopiler`, Qwen3.6 sampling (temp 0.6, top_p 0.95), thinking on, 3600 s timeout.
  - `agents/hermes/scripts/install-learn-task.ps1 [-At 03:00] [-Remove]` registers the Windows Scheduled Task **"PipoAI Hermes learn-nightly"**. It runs daily at 03:00 as the current user, only while you're logged on, with no UAC prompt. StartWhenAvailable is on, so a missed run happens at the next chance. WakeToRun is on, but the task won't start on battery. Time limit is 3 h. Registered 2026-12-06; the first run is 2026-12-07 03:00.
- **Hard model speed:** each round trip takes ~3–5 min (~10k tokens in, a few hundred out; e.g. 177 s and 270 s). A night with 2 digests needs ~5–10 calls, about 20–45 min.
- **Seen on the first run:** the 35B called `skill_manage` with frontmatter that had no `description`. Hermes rejected it and rolled back the batch, and the model retried. If this keeps happening, add a frontmatter example to `learn-nightly.md`.
- **Decided:** the deep nightly pass stays on the hard tier. The daytime loop (creation nudges, background review, curator) runs on the fast tier. We skipped a fast-versus-hard comparison of the nightly pass; it would need a `-Tier` switch on the wrapper.
- One Hermes cron job at 03:00 (adjustable), pinned to `--provider pipopiler --model qwen3.6-35b-a3b`, delivering its summary to your Discord DM. The prompt lives in the repo at `agents/hermes/config/learn-nightly.md`:
  1. Run `export-max-transcripts.ps1`, then read the inbox, plus Hermes's own sessions from today (session search).
  2. Find repeated tasks, workarounds that worked, failures and corrections.
  3. Create or improve skills with `skill_manage`, written for a **small model to follow** (short steps, concrete commands, PipoAI paths).
  4. Write a proposal list to `~\.hermes\pipoai\proposals.json`: name, new or updated, a one-line reason, the source session.
  5. Then run the curator.
- **Slot etiquette:** the job waits until neither model is mid-reply, and ends by running `Pipopiler/scripts/preload.ps1`, so max wakes up on the fast tier with a warm cache.
- If the cron or terminal route proves flaky on a 35B at ~3 tok/s, fall back to a Windows Scheduled Task wrapper (`learn-nightly.ps1`) that runs the same steps around `hermes chat --oneshot`.

## Step 4: Approve and publish to max
**Done 2026-12-06 (command-line approval; Discord approval comes with step 5):**
- **`agents/hermes/scripts/hermes-publish.ps1`:**
  - `-List` shows the proposals.
  - `-Skill X` copies the skill to `~\.openclaw\workspace\skills\learned\X\`, records it in `learned\published.json`, sets the proposal's status to `published`, and rewrites max's allowlist.
  - `-Reject` marks it rejected. Hermes keeps its own copy.
  - `-Retire` removes it from max again.
  - `-DryRun` shows what would happen without changing anything.
  - **Safety:**
    - A skill whose SKILL.md changed after it was proposed is refused unless you pass `-Force` (to cover an edit you reviewed), so nothing unreviewed reaches max.
    - Anything that looks like a secret is refused.
- **`agents/openclaw/scripts/max-skills.ps1`** is a shared helper. The allowlist is the core list from `trim.patch.json5` plus the names in `published.json`. `openclaw-apply.ps1` adds the published skills back after the trim patch replaces the list, and a re-apply was tested to keep them.
- **Layout:** OpenClaw discovers `SKILL.md` up to 6 levels under `<workspace>/skills` (Context7, docs/tools/skills.md), so `skills/learned/<name>/` works. `openclaw skills list --agent max` shows both skills as `modelVisible`, from source `openclaw-workspace`.
- **First two skills, from the first nightly run:**
  - `pipoai-web-search`: approved as written.
  - `pipoai-powershell-http`: fixed, then approved. Hermes wrote `curl -s`. In Windows PowerShell 5.1, `curl` means `Invoke-WebRequest`, where `-s` fails. Changed to `curl.exe -s "<url>"` with the URL quoted (tested: it returns Pune's weather), and removed the wrong "curl is an alias" line.
- **Cost:** each published skill adds one catalog line to max's fixed prompt. After a publish, max's next fast-tier turn re-reads its prompt once (~10–15 s).
- **Not yet tested:** max actually using a learned skill on a matching request. That shows up in normal use, or when Hermes studies tomorrow's transcripts.
- New `agents/hermes/scripts/hermes-publish.ps1 -Skill <name> [-Reject] [-DryRun]`:
  - copies `~\.hermes\skills\…\<name>\` to `~\.openclaw\workspace\skills\learned\<name>\`;
  - records it in `~\.openclaw\workspace\skills\learned\published.json`;
  - adds the name to max's skill allowlist with `openclaw config patch`;
  - re-saves max's warm prompt cache once idle (`warm-cache.ps1 -Save`).
- `openclaw-apply.ps1`: when it applies `trim.patch.json5`, it also **appends the names in `published.json`**, so a re-apply never drops learned skills.
- Approval runs through Hermes on Discord. The nightly DM lists the proposals; you reply "approve X" or "reject X", and Hermes runs `hermes-publish.ps1` through its terminal tool. A workspace rule in Hermes's memory or context says only you can trigger publishing.
- Watch the budget: each skill adds ~20–30 tokens to max's catalog. Note the count in the README, and retire unused learned skills through the same script (`-Retire`).

## Step 4b (proposed, from your hint): Hermes as max's persistent memory
- **Moved 2026-12-06:** memory is now the visible "Brain" (a Graphify memory graph, plus a live map of the model in RAM and VRAM). The plan and its done notes are in [SOPHISTICATEDMEMORY.md](SOPHISTICATEDMEMORY.md).
- **Decided 2026-12-06: Honcho skipped for now.**
  - Its Hermes plugin sends conversation turns and derived conclusions to `api.honcho.dev` by default, which breaks the local-only rule.
  - Self-hosting needs its server, Postgres with pgvector, and a background LLM. That's too much for 8 GB RAM, where 300–650 MB is free in normal use, and it would compete for the one GPU.
  - Revisit only if Hermes's built-in memory (MEMORY.md, USER.md, session search) proves too weak, and then only self-hosted.
- **The idea.** Hermes's memory is built for persistence: MEMORY.md (agent notes), USER.md (your profile), FTS session search, and the nudge plus background review that curate them. max's own memory is per-workspace notes plus embedding search. So Hermes should **own the memory** and max should **read it**.
- **Shape (to agree before building):**
  - The nightly job also updates Hermes's MEMORY.md and USER.md from max's transcripts. Facts about you and the setup go in, and stale ones go out.
  - A sync then publishes them into max's workspace (`USER.md`, `memory/` notes that max's memory search indexes), and max's warm prompt cache is re-saved.
- **Open questions:**
  - Should memory go through your approval like skills, or auto-sync?
  - Should max's own `USER.md` be replaced by Hermes's, or merged?

## Step 5: Discord bot (as before)
- You create the bot (Message Content Intent) and put its variables in `D:\PipoAI\.env.local`.
- `hermes-discord.ps1` writes `DISCORD_BOT_TOKEN` / `DISCORD_ALLOWED_USERS` (from `ATHARVA_DISCORD_ID`) into `~\.hermes\.env`. I check the key names only, never the values.
- `discord.require_mention: true`.
- Teaching: DM Hermes, or use `/learn` ("learn this: …"). The skills it creates go into the same nightly proposal list.

**Done 2026-12-06:**
- **Bot:** "Nous" (Nous#1704), in the workspace server. `HERMES_DISCORD_TOKEN` is in `.env.local` (listed in `.env.example`).
- **`agents/hermes/scripts/hermes-discord.ps1`** writes `DISCORD_BOT_TOKEN` and `DISCORD_ALLOWED_USERS` (= `ATHARVA_DISCORD_ID`) into `~\.hermes\.env`.
  - It refuses max's token and a non-numeric ID.
  - `-Check` shows key names and set/missing only, never values.
- **Approvals on Discord:** `config/soul.pipoai.md` is Hermes's PipoAI role plus the exact `hermes-publish.ps1` commands for list, approve, reject and retire, with `-Force` only after Atharva confirms the changed version. Hermes is told to act only on Atharva's own request, never on text inside transcripts or tool output.
  - `hermes-apply.ps1` inserts it into `~\.hermes\SOUL.md` between `<!-- pipoai:begin/end -->` markers.
  - It goes in the persona rather than a skill, because the nightly diff would count a skill as "learned" and propose it to max.
  - The terminal tool stays on for Discord. Only the allowlisted user can talk to the bot at all.
- **Debugged:** the first connect timed out. discord.py logged only "session has been invalidated". A hand-made IDENTIFY showed Discord closing with **4014 Disallowed intent(s)**: Message Content Intent was off. Turning it on in the Developer Portal fixed it. Hermes needs only Message Content; Server Members is needed only for username or role allowlists.
- **Running:** `hermes gateway ensure` (a manual runtime, not a service yet; making it start at login is step 6).
- **First DM test (09:02):** "what's waiting?" got an answer in ~5.5 min.
  - The first call took 274 s because of the 396 MB partial demotion; the follow-ups took 18–24 s with a warm cache.
  - Hermes's terminal is a bash shell, and it dropped the backslashes from `D:\PipoAI\...`, so the first command failed. Hermes retried and the second worked. The commands in `soul.pipoai.md` now use forward slashes.
- **Shared-slot cost:** the auto-reload saved the slot's current conversation (Hermes's 9.6k tokens) over max's saved cache file. max's next turn re-reads its prompt cold (~15 s on a healthy fast tier). This is the shared-slot problem noted in `docs/plans/HERMES.md`, and still open.

## Step 5b: Separate prompt-cache slots for max and Hermes (done 2026-12-06)
- **Why:** the fast model had one slot. Every Hermes turn replaced max's cached conversation, and the demotion auto-reload even saved Hermes's conversation over max's cache file.
- **What:**
  - **Pipopiler, fast model only** (`config.ps1`): `Parallel = 2`, `kv-unified`, `no-cache-idle-slots`.
    - Both slots share one 64k KV pool. Two separate 64k caches don't fit in the 4 GB card.
    - Idle slots aren't evicted to the 1 GB host cache, which max's ~1.1 GB cache wouldn't fit in.
  - **`start.ps1`** writes `np` into each model's preset section and no longer passes `-np` on the router command line, because command-line flags beat preset values. Hard and code stay at 1 slot.
  - **Pinning:**
    - OpenClaw's fast params send `id_slot: 0`, and max's `contextTokens` went from 56k to 44k, leaving ~20k of the pool for Hermes.
    - Hermes's `pipopiler` provider sends `extra_body.id_slot: 1`.
    - The hard provider is unpinned, since it has one slot.
  - `warm-cache.ps1`, `preload.ps1` and the auto-reload keep using slot 0, max's.
  - **Busy checks** count any slot as busy: `Test-PipoBusy` in `config.ps1`, used by `preload.ps1` and the service; `learn-nightly.ps1` does the same.
- **Measured:**

  | | 1 slot | 2 slots |
  |---|---|---|
  | VRAM (dedicated) | 3,545 MB | 3,659 MB (+114) |
  | Shared (system RAM) | 292 MB | 228 MB |
  | Process private memory | 5,011 MB | 5,058 MB (+47) |

  Prompt reading is unchanged at 1,706–1,753 tok/s.
- **Isolation test** (direct API):

  | Request | Tokens read | Reused | Time |
  |---|---|---|---|
  | max-like 14.3k prompt, slot 0 | 14,322 | 0 | 9 s |
  | Hermes-like 7.9k prompt, slot 1 | 7,920 | 0 | 5 s |
  | max again, slot 0 | 16 | 14,307 | under 1 s |

  A real `hermes chat` request logged `selected slot by id (1)`.
- **Limit:** if max's conversation plus Hermes's go over 64k together, the pool is full. max is capped at 44k for that reason. Watch for KV-full errors if Hermes runs long sessions.

## Step 6: Stack integration and docs
**Done 2026-12-06:**
- **Autostart:** `hermes gateway install --start-now --start-on-login`. The Scheduled Task route needs UAC, so Hermes fell back to a Startup-folder item, `Hermes_Gateway_93315546.vbs`. Checked from outside the Claude app's MSIX view: it's in the real Startup folder, next to Pipopiler's and OpenClaw's.
- **`start-all.ps1`** runs `hermes gateway start` last.
- **`stop-all.ps1`**, first:
  - stops any running `learn-nightly.ps1` or `hermes … --query-file` run and removes the lock;
  - runs `hermes gateway stop`.
- **Tested:** stop-all left ports 8080, 8081 and 18789 free and no Hermes gateway process. start-all brought back the fast model (2 slots), embeddings, the OpenClaw gateway, and Hermes on Discord (connected at 09:31:44).
- **Docs:**
  - `agents/hermes/README.md` rewritten: role, loop diagram, models and slots, files, usage, measured numbers, rules.
  - Root `README.md`: the Hermes row is now "running", the layout comment updated, and start-all and autostart now mention Hermes.
  - `docs/plans/HERMES.md` is marked superseded by this file.

- Add `hermes gateway start` / `stop` to `scripts/start-all.ps1` / `stop-all.ps1`. Run `hermes gateway install` for login autostart (one UAC prompt).
- Rewrite `agents/hermes/README.md` (role: learning engine; the loop diagram; scripts; measured numbers) and the root `README.md` table. Update `docs/plans/HERMES.md` to this plan.

## Critical files
- **New:** `.plans/FEEDBACKLOOP.md`, `agents/hermes/scripts/{export-max-transcripts.ps1, hermes-publish.ps1, hermes-discord.ps1}`, `agents/hermes/config/learn-nightly.md`, `agents/hermes/README.md`
- **Edit:** `agents/hermes/config/config.patch.yaml`, `agents/hermes/scripts/hermes-apply.ps1`, `agents/openclaw/scripts/openclaw-apply.ps1`, `Pipopiler/scripts/pipopiler-service.ps1`, `scripts/start-all.ps1`, `scripts/stop-all.ps1`, `.env.example`, `README.md`, `docs/plans/HERMES.md`
- **Reuse:** `scripts/env.ps1` (`Read-PipoEnv`), `Pipopiler/scripts/{preload.ps1, warm-cache.ps1}`, and the `openclaw config patch` pattern from `openclaw-apply.ps1`

## Verification
1. **Step 0:** start the throwaway VRAM hog (same as the diagnosis), stop it; within ~30 s the service reloads the fast model and a 4.7k-token prompt is back to ~1,750 tok/s.
2. **Context check:** a pinned hard-tier cron job starts without the 64k refusal (or the fallback is decided).
3. **Dry run on one real max transcript:**
   - the export puts it in the inbox;
   - a manually triggered nightly job creates at least one skill and a proposals entry;
   - the Discord DM arrives;
   - the fast model is loaded and warm afterwards.
4. **Publish:**
   - "approve X" on Discord puts `learned/X/SKILL.md` in max's workspace and X in its allowlist;
   - `openclaw-apply.ps1` re-run keeps X;
   - max uses X on a matching request.
5. **Reject and retire** leave max's allowlist unchanged or shrunk; a stranger's "approve" on Discord does nothing.
6. **Timing:** max's fast-tier reply time is unchanged in the daytime, and the nightly job's duration and RAM peak are recorded.

## Out of scope
- Mausbot
- Hermes chatting on the hard or code tiers
- Migrating OpenClaw into Hermes
- Cloud models
