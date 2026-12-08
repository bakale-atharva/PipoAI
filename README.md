# PipoAI

PipoAI is a workspace for running AI agents on one consumer laptop (i5-11320H, 8 GB RAM, RTX 3050 4 GB, NVMe): **local models (`fast`/`code`/`hard`) run on Pipopiler, while `max`'s default session model (`gateway/nemotron`, NVIDIA Nemotron 3.5 Lightning 30B), public research, and Nemotron brain builds route through the local LiteLLM gateway (`127.0.0.1:4000`).** Switch `max` to strictly local anytime via `/model fast|code|hard`; `research__fanout` still refuses private data.

## Workspace map

```
PipoAI/
  README.md          # this map
  .env.local         # all keys and variables (git-ignored); see .env.example for the names
  .env.example       # variable names, no values
  scripts/           # workspace-wide: start-all, stop-all, env.ps1 (.env.local loader)
  Pipopiler/         # inference engine: model router, three tiers, embeddings, prompt cache
  gateway/           # LiteLLM free-API proxy (127.0.0.1:4000/v1) for public research & brain
  agents/            # one folder per agent framework
    openclaw/        # agent "max" (Telegram + Discord)
    hermes/          # learning engine: turns max's use into skills for max
    mausbot/         # dropped: will not be built (see its README)
  experiments/       # numbered research steps, done in order (see experiments/README.md)
    01-prefetcher/       # outside SSD prefetcher: done, no speed-up
    02-disk-health/      # drive health and raw read speed: measured
    03-disk-competitors/ # what else uses the SSD during generation: next
    04-ram-headroom/     # free RAM vs speed: planned
    05-expert-preread/   # router-aware expert pre-read: done, +46%, now default
    06-smaller-quants/   # fewer bytes per token: planned
  apps/
    brain/           # max's memory graph (Graphify, local models) + the "brain" viewer
    monitor/         # .exe + web app: planned
  docs/
    plans/           # implementation plans (PIPOPILER.MD phases 1-6, ROUTER.md phase 7, EXPERTPRE-READ.md experiment 5)
    specs/           # design specs from brainstorms
```

## Components

| Folder | What it is | Status |
|---|---|---|
| [Pipopiler](Pipopiler/README.md) | Streams mixture-of-experts weights from the SSD, so ~30B models run on 8 GB RAM and 4 GB VRAM. Serves fast / code / hard tiers on `127.0.0.1:8080/v1` and embeddings on `:8081`. | running |
| [gateway](gateway/litellm.config.yaml) | Local LiteLLM proxy on `127.0.0.1:4000/v1` pooling free LLM APIs (`free`, `free-small`, `browser`, `nemotron`, plus `/model` choices `nvidia-lightning`, `nvidia-bolt`, `freellm`) with shuffle routing and 429 failover. | running |
| [agents/openclaw](agents/openclaw/README.md) | OpenClaw agent `max`: local models only, memory search, web search (Parallel MCP), docs (Context7 MCP). | running |
| [agents/hermes](agents/hermes/README.md) | Hermes Agent, the learning engine. Studies max's conversations nightly on the hard tier, writes skills, and publishes the ones you approve (Discord bot "Nous" or CLI) to max. | running |
| [agents/mausbot](agents/mausbot/README.md) | Always-on agent. Dropped 2026-12-06: max does this work on a schedule. | dropped |
| [experiments](experiments/README.md) | Six numbered experiments on the SSD bottleneck, worked through in order: 1 prefetcher (no gain), 2 disk health, 3 disk competitors, 4 RAM headroom, 5 expert pre-read, 6 smaller quants. | 1–5 done (4: 48k context; 5: +46% generation, now default); 6 next |
| [apps/brain](apps/brain/README.md) | max's memory as a graph (Graphify on local models): rebuilt at 03:00 on the hard model, updated every 4 h on the fast model. Next: max's `brain` tool and the viewer. | memory graph running |
| [apps/monitor](apps/monitor/README.md) | Monitoring `.exe` and web app. | planned |

## Everyday commands

```powershell
pwsh -File scripts\start-all.ps1     # Pipopiler service (servers + cache), the OpenClaw gateway and Hermes's gateway
pwsh -File scripts\stop-all.ps1      # stops all of it
```

All of them also start automatically at login (`Startup\Pipopiler.cmd`, `Startup\PipoAI Gateway.cmd` from `gateway\install-autostart.ps1`, the OpenClaw gateway login item and the Hermes gateway login item). max's default model is `gateway/nemotron` with `llamacpp/qwen3.5-4b` as its fallback, so a down gateway or an NVIDIA quota error falls back to the local fast model. Hermes's nightly learning run is a Scheduled Task at 03:00.

## Conventions

- **Secrets** live only in `.env.local`. Scripts read it through `scripts/env.ps1` (`Read-PipoEnv`), never print values, and nothing secret is committed. OpenClaw's own state (`~\.openclaw`) is never committed.
- **Machine-local data** (models, binaries, caches, logs) is git-ignored wherever it lives.
- **Folder names:** `Pipopiler` is capitalized as the product name; everything else is lowercase.
- **Plans** go in `docs/plans/` and design specs in `docs/specs/`.
