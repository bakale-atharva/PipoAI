# Hermes Agent: PipoAI's learning engine

**Status:** running (Hermes Agent v0.23.6, native Windows, installed in `C:\Users\nitin\.hermes`, the `HERMES_HOME` user variable).

**Hermes does not do the daily work.** `max` (OpenClaw) and Mausbot do that. Hermes exists to **learn**. It studies what max did, writes skills, and once you approve a skill, max gets it. The more max is used, the stronger it gets.

```
 max (OpenClaw) conversations ─▶ export-max-transcripts.ps1 ─▶ inbox digests
                                                                    │  03:00 nightly
 you teach Hermes (Discord DM) ──────────┐                          ▼
                                         ├──▶ Hermes writes skills (hard tier, learn-nightly.ps1)
 daytime learning loop (fast tier) ──────┘                          │
                                                                    ▼
                         proposals.json (pending) ─▶ you approve (Discord or CLI)
                                                                    │
                                                                    ▼
             hermes-publish.ps1 ─▶ ~\.openclaw\workspace\skills\learned\<name> + max's allowlist
```

## Models (all local, through Pipopiler)
- **Chat, Discord and the daytime loop:** the fast tier (Qwen3.5-4B), on **slot 1**.
  - Slot 0 is max's, so Hermes never overwrites max's prompt cache.
  - The daytime loop is the skill-creation nudges, background review and the curator.
  - Hermes refuses context windows under 64k; the fast model's shared pool is 64k.
- **Nightly learning pass:** the hard tier (Qwen3.6-35B, 64k).
  - Takes ~20–45 min, with ~3–5 min per model call.
  - The fast model is reloaded and warmed afterwards.
- **No cloud models:** `auth.adopt_external_logins: false`, telemetry is off and update checks are off.

## Files
| File | What it does |
|---|---|
| `config/config.patch.yaml` | Hermes settings: the `pipopiler` provider (fast, `id_slot: 1`) and `pipopiler-hard`; learning loop on; Parallel search and Context7 MCP; trimmed toolsets and bundled skills. |
| `config/soul.pipoai.md` | Hermes's PipoAI role and the approval rules. Inserted into `~\.hermes\SOUL.md` between markers. |
| `config/learn-nightly.md` | The nightly prompt: what to look for in max's transcripts, the skill format rules (60-char description), at most 3 skills, and a `PROPOSALS` block. |
| `scripts/hermes-apply.ps1` | Applies the two config files above. Re-runnable. Only *bundled* skills are disabled; learned skills are never touched. |
| `scripts/export-max-transcripts.ps1` | Turns max's new OpenClaw sessions into short markdown digests in `~\.hermes\pipoai\inbox\openclaw`. Incremental, 3-day window, capped size, benchmark sessions excluded. |
| `scripts/learn-nightly.ps1` | The nightly run: wait for an idle model, export, one hard-tier Hermes run, diff skills, write `proposals.json` and a report, archive digests, reload the fast model. |
| `scripts/install-learn-task.ps1` | Registers the "PipoAI Hermes learn-nightly" Scheduled Task (daily 03:00, current user, no UAC). `-Remove` unregisters it. |
| `scripts/hermes-publish.ps1` | `-List` / `-Skill X` (approve) / `-Reject` / `-Retire` / `-Force` / `-DryRun`. Refuses a skill that changed after it was proposed unless you pass `-Force`. |
| `scripts/hermes-discord.ps1` | Writes Hermes's Discord bot token and allowed user from `.env.local` into `~\.hermes\.env`. `-Check` shows key names only. |

## Using it
- **Approve skills from Discord.** DM the **Nous** bot "what's waiting?", then "approve X", "reject X" or "retire X". It answers only `ATHARVA_DISCORD_ID`. In a server channel it answers only when @mentioned.
- **Approve skills from the command line:**
  ```powershell
  pwsh -File D:\PipoAI\agents\hermes\scripts\hermes-publish.ps1 -List
  ```
- **Teach it** by DMing the bot, e.g. "learn this: …". Skills it creates join the proposal list.
- **Reports** are in `~\.hermes\pipoai\reports\<date>.md`; proposals are in `~\.hermes\pipoai\proposals.json`.

## Start and stop
- `scripts\start-all.ps1` and `scripts\stop-all.ps1` start and stop Hermes's gateway with the rest of the stack. `stop-all` also stops a learning run in progress.
- At login, a Startup-folder item (`Hermes_Gateway_*.vbs`, installed by `hermes gateway install`) starts the gateway. It uses the Startup folder because the Scheduled Task route needs UAC.

## Measured (2026-12-06)
- **First nightly run:** 2 digests (16 KB), 27 min, 2 skills proposed.
  - Both were approved: `pipoai-web-search` as written, and `pipoai-powershell-http` after a fix to `curl.exe`.
  - 4 calls were lost to the 60-char description limit; the prompt now states it.
- **Discord:** a reply takes ~20 s per call with a warm cache. The first call cold-reads ~9k tokens, ~5 s on a healthy fast tier.
- **Two slots:** a Hermes turn leaves max's 14.3k-token cache intact; max's next reply reused it in under 1 s. Cost: +114 MB VRAM.

## Rules
- Never run `hermes import-agent openclaw` or `hermes claw cleanup`. They migrate away from OpenClaw, and cleanup renames `~\.openclaw`.
- Secrets live only in `D:\PipoAI\.env.local`. `~\.hermes` (Hermes's state, its `.env`, sessions) is never committed.
- The full plan and the decisions behind it are in [.plans/FEEDBACKLOOP.md](../../.plans/FEEDBACKLOOP.md); the install and debugging history is in [docs/plans/HERMES.md](../../docs/plans/HERMES.md).
