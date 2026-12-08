# Brain: PipoAI's memory you can see

**Status:** Phases A, B and C1 are done.
- The memory graph is built locally, and max and Hermes look things up with `brain__recall` (~4 ms, no model call).
- The live model map's laptop agent (`pipo_probe.py`) works locally. It waits for the Pusher keys and the web page.
- Next is the Next.js viewer on Vercel (D), then live expert activity (C2).

The plan and done notes are in
[.plans/SOPHISTICATEDMEMORY.md](../../.plans/SOPHISTICATEDMEMORY.md).

```
 max's workspace (USER, SOUL, AGENTS, DREAMS, memory/, dreaming/) ─┐
 Hermes's memory (MEMORY.md, USER.md) ─────────────────────────────┤ build_vault.py
 skills Hermes wrote for max ──────────────────────────────────────┤ (redacted copy)
 max's conversation digests ───────────────────────────────────────┘        │
                                                                            ▼
                                                     ~\.pipoai-brain\vault\{max,hermes,skills,conversations}
                                                                            │ graphify extract
                                                                            │ (local model, via slot_proxy.py)
                                                                            ▼
                                                     ~\.pipoai-brain\graphify-out\graph.json
```

## Files (`agent/`)
| File | What it does |
|---|---|
| `build_vault.py` | Copies every memory source into `~\.pipoai-brain\vault`, sorted by agent and kind, with a short frontmatter (agent, kind, source, date). Redacts anything that looks like a secret. Rewrites a file only when it changed, so updates stay incremental. `--check` shows what would change. |
| `slot_proxy.py` | Loopback-only proxy on `127.0.0.1:8082` that forwards to Pipopiler (`127.0.0.1:8080`, adding `id_slot` and disabling thinking) or to the local LiteLLM gateway (`127.0.0.1:4000`, `--upstream gateway`, `nemotron` model, thinking also off: with it on, Nemotron spent ~90% of its output reasoning and every extraction came back truncated). Logs every call. |
| `brain-build.ps1` | One build: redacted vault, proxy, Graphify locked to the proxy (cloud keys cleared, refuses a non-loopback URL), extract, report. `-Tier fast\|hard\|nemotron`, `-FallbackTier fast\|hard\|none` (`none`: a failed Nemotron run just keeps the old graph), `-Full`, `-BudgetMin`, `-Force`. `-Tier nemotron` sends redacted vault notes through `127.0.0.1:4000` and falls back to local `fast`/`hard` if `NVIDIA_API_KEY`, the gateway, or quota fails. Keeps the previous graph if a build fails. |
| `recall_server.py` | max's memory tool (MCP, stdio): one tool, `recall(question, token_budget=1000)`. Ranks the vault's sections by the question's words, re-ranked by the graph, and returns the notes' **text** with file, section and date. It opens with "NOT IN MEMORY: …" for any part of the question no note covers, and leaves out weak matches, so the model says "I don't know" instead of inventing. ~4 ms per lookup, reloads when the brain changes, and logs calls to `~\.pipoai-brain\recall.log`. `--ask "..."` tests it without MCP. Graphify's own MCP server is not used: it answers with bare node labels. |
| `mcp_bench.py` | Times any MCP server over stdio: start-up, prompt cost per tool, 10 lookups. |
| `gguf_map.py` | GGUF layout for the model map: each tensor's offset, size, shape and type, and the byte range of every MoE expert. Cached per model in `~\.pipoai-brain\probe\`. `python gguf_map.py <model.gguf>` prints a summary. |
| `pipo_probe.py` | Live model map agent. Once a second, and only while someone watches, it builds a frame: a layers × experts grid of what's in RAM for the MoE models (one `QueryWorkingSetEx` call over ~61k sampled pages), or GPU dedicated/shared memory with a "demoted" flag for the fast model, plus RAM, standby cache, VRAM, SSD reads, slots and live tok/s. It publishes to the private Pusher channel `private-pipo-model` only while it has subscribers, which it checks every 10 s. Pages in the standby list count as not resident, and the frame says so. `--print 30` shows a text map locally; `--json` prints one frame. ~0.3% CPU, ~40 MB. |
| `pipo-probe.ps1` | Starts the probe hidden, with the `PUSHER_*` keys from `.env.local` (via `Read-PipoEnv`), plus `BRAIN_URL` and `BRAIN_INGEST_SECRET` when set (for the Settings buttons); skips if the Pusher keys are missing. `-Stop` stops it. Called by `scripts/start-all.ps1` and `stop-all.ps1`. |
| `install-probe-autostart.ps1` | Adds the probe to the Startup folder ("PipoAI Brain probe.cmd"), so the site can reach the laptop after every reboot, Settings buttons included. `-Remove` takes it out. |
| `install-brain-task.ps1` | Registers "PipoAI brain-update": incremental update on the fast model at 07:00, 11:00, 15:00, 19:00 and 23:00. `-Remove` unregisters it. |

The 03:00 full rebuild on the hard model runs at the end of Hermes's nightly learning task
(`agents/hermes/scripts/learn-nightly.ps1`, step 6; that task's limit is now 6 h).

## Using it
```powershell
pwsh -File D:\PipoAI\apps\brain\agent\brain-build.ps1            # incremental, fast model
pwsh -File D:\PipoAI\apps\brain\agent\brain-build.ps1 -Full      # re-extract everything
```
- Look at it now: open `~\.pipoai-brain\graphify-out\graph.html` (Graphify's own viewer) until the web app exists.
- Ask it as max does: `& "$env:APPDATA\uv\tools\graphifyy\Scripts\python.exe" D:\PipoAI\apps\brain\agent\recall_server.py --ask "what does Atharva use max for?"`
- **How max uses it:**
  - `brain__recall` is registered in `agents/openclaw/config/llamacpp.patch.json5` (`mcp.servers.brain`) and kept directly visible by `trim.patch.json5` (`tools.toolSearch.exclude`).
  - max's `AGENTS.md` tells it to check the brain first, and to say it doesn't know when the notes don't say.
  - Hermes has the same tool (`mcp__brain__recall`).
- Reports and proxy logs: `~\.pipoai-brain\reports\`.
- **See the model map now** (no Pusher needed): `& "$env:APPDATA\uv\tools\graphifyy\Scripts\python.exe" D:\PipoAI\apps\brain\agent\pipo_probe.py --print 30`. On the hard or code model each character is one layer: blank means none of its experts are in RAM, `+` some, `#` most. Probe log: `~\.pipoai-brain\probe\probe.log`.

## Settings page (start, stop, restart)
`/brain/settings` shows whether the OpenClaw gateway, the Hermes gateway and Pipopiler are running,
with Start, Stop and Restart for each and Start all / Stop all for the whole stack.
- **How a press reaches the laptop:** the page POSTs to `/api/control` (owner only), which stores one
  command. While the page is open (channel `private-pipo-control` occupied), the probe asks
  `GET /api/control` every 2 s, signed with `BRAIN_INGEST_SECRET` over `control.{ts}.`, runs the
  command and publishes the result and status back. The laptop still opens no port.
- **Only these commands can run** (`control_table()` in `pipo_probe.py`): `openclaw gateway start` /
  `stop --force`; `hermes.exe gateway start` / `stop`; `scripts/start-pipopiler.ps1` /
  `stop-pipopiler.ps1`; `scripts/start-all.ps1` / `stop-all.ps1 -KeepProbe`. Restart is stop, then start.
  Commands older than 60 s are refused, one runs at a time, and each times out after 150 s.
- The probe itself is never stopped from the page (`-KeepProbe`), so the page can always start things again.
- Needs `BRAIN_URL` and `BRAIN_INGEST_SECRET` in `.env.local`; without them the page shows status only.
  The last command's full output is in `~\.pipoai-brain\probe\control-last.log`.

## Rules
- **Local by default; Nemotron opt-in for brain builds.** Vault files are secret-redacted by `build_vault.py` before extraction. Local builds (`-Tier fast|hard`) talk only to Pipopiler (`127.0.0.1:8080`); `-Tier nemotron` talks only to the loopback gateway (`127.0.0.1:4000`, `nemotron` on NVIDIA NIM) and automatically falls back to local on missing key/quota/gateway errors. `brain-build.ps1` clears every cloud key variable for Graphify and sets `GRAPHIFY_BACKEND=openai`, which also stops Graphify's fallback to the `claude` CLI for naming communities.
- The vault and the graph are machine-local (`~\.pipoai-brain`) and never committed.
- Graphify comes from `uv tool install "graphifyy[openai,mcp]"`. The scripts call uv's copy by path, because an older `graphify.exe` in the system Python's `Scripts` folder shadows it on PATH.
