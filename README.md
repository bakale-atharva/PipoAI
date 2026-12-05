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
  experiments/       # research that isn't part of the running system
    prefetcher/      # SSD expert prefetch: done, no speed-up
    expert-preread/  # router-aware expert pre-read: planned
  apps/
    monitor/         # .exe + web app: planned
  docs/
    plans/           # implementation plans (PIPOPILER.MD phases 1-6, ROUTER.md phase 7)
    specs/           # design specs from brainstorms
```

## Components

| Folder | What it is | Status |
|---|---|---|
| [Pipopiler](Pipopiler/README.md) | Streams mixture-of-experts weights from the SSD, so ~30B models run on 8 GB RAM and 4 GB VRAM. Serves fast / code / hard tiers on `127.0.0.1:8080/v1` and embeddings on `:8081`. | running |
| [agents/openclaw](agents/openclaw/README.md) | OpenClaw agent `max`: local models only, memory search, web search (Parallel MCP), docs (Context7 MCP). | running |
| [agents/hermes](agents/hermes/README.md), [agents/mausbot](agents/mausbot/README.md) | The rest of the agent team. | planned |
| [experiments/prefetcher](experiments/prefetcher/README.md) | Outside-process SSD prefetcher. | done: no gain |
| [experiments/expert-preread](experiments/expert-preread/README.md) | Router-aware expert pre-read inside llama.cpp (from kimi-k3-in-c). | designing |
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
