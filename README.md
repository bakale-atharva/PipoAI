# PipoAI

PipoAI is a workspace for running AI agents entirely on one consumer laptop (i5-11320H, 8 GB RAM, RTX 3050 4 GB, NVMe), with no cloud models.

## Workspace map

```
PipoAI/
  README.md          # this map
  .env.local         # all keys and variables (git-ignored); see .env.example for the names
  .env.example       # variable names, no values
  scripts/           # workspace-wide: start-all, stop-all, env.ps1 (.env.local loader)
  Pipopiler/         # inference engine: model router, three tiers, embeddings, prompt cache
  agents/            # one folder per agent framework
    openclaw/        # agent "max" (Telegram + Discord)
    hermes/          # planned
    mausbot/         # planned
  experiments/       # numbered research steps, done in order (see experiments/README.md)
    01-prefetcher/       # outside SSD prefetcher: done, no speed-up
    02-disk-health/      # drive health and raw read speed: measured
    03-disk-competitors/ # what else uses the SSD during generation: next
    04-ram-headroom/     # free RAM vs speed: planned
    05-expert-preread/   # router-aware expert pre-read: done, +46%, now default
    06-smaller-quants/   # fewer bytes per token: planned
  apps/
    monitor/         # .exe + web app: planned
  docs/
    plans/           # implementation plans (PIPOPILER.MD phases 1-6, ROUTER.md phase 7, EXPERTPRE-READ.md experiment 5)
    specs/           # design specs from brainstorms
```

## Components

| Folder | What it is | Status |
|---|---|---|
| [Pipopiler](Pipopiler/README.md) | Streams mixture-of-experts weights from the SSD, so ~30B models run on 8 GB RAM and 4 GB VRAM. Serves fast / code / hard tiers on `127.0.0.1:8080/v1` and embeddings on `:8081`. | running |
| [agents/openclaw](agents/openclaw/README.md) | OpenClaw agent `max`: local models only, memory search, web search (Parallel MCP), docs (Context7 MCP). | running |
| [agents/hermes](agents/hermes/README.md), [agents/mausbot](agents/mausbot/README.md) | The rest of the agent team. | planned |
| [experiments](experiments/README.md) | Six numbered experiments on the SSD bottleneck, worked through in order: 1 prefetcher (no gain), 2 disk health, 3 disk competitors, 4 RAM headroom, 5 expert pre-read, 6 smaller quants. | 1–5 done (4: 48k context; 5: +46% generation, now default); 6 next |
| [apps/monitor](apps/monitor/README.md) | Monitoring `.exe` and web app. | planned |

## Everyday commands

```powershell
pwsh -File scripts\start-all.ps1     # Pipopiler service (servers + cache) and the OpenClaw gateway
pwsh -File scripts\stop-all.ps1      # stops all of it
```

Both also start automatically at login (`Startup\Pipopiler.cmd` and the OpenClaw gateway login item).

## Conventions

- **Secrets** live only in `.env.local`. Scripts read it through `scripts/env.ps1` (`Read-PipoEnv`), never print values, and nothing secret is committed. OpenClaw's own state (`~\.openclaw`) is never committed.
- **Machine-local data** (models, binaries, caches, logs) is git-ignored wherever it lives.
- **Folder names:** `Pipopiler` is capitalized as the product name; everything else is lowercase.
- **Plans** go in `docs/plans/` and design specs in `docs/specs/`.
