# Plan: the model page reacts to every reply (fix), plus the memory page as a live 3D memory core

## Context
**The bug (2026-12-06, 17:00):** you messaged max on Telegram while watching `/brain/model` on localhost, and the page didn't react. What the logs show:
- max got the message and replied (gateway turn 17:00:35–17:01:07) on the **fast model, Qwen3.5-4B** (dense, 32 layers).
- The probe had a viewer and was publishing one frame a second, with no errors. So Pusher and the page connection are fine.
- **But the model did under ~2 s of work:** since its 16:55 restart it had generated only 23 tokens (35 tok/s, so under a second) and read 1,027 prompt tokens (most of max's prompt is cached). The rest of max's 30 s was gateway time.
- **Root cause:** the probe's router thread polls `/slots` only **every 2 s** (`pipo_probe.py` ~line 600). A reply that finishes between two polls is never seen, so the frames say "idle" throughout.
- **Also:** the dense view never sets the HUD layer, sends no pulse rings and leaves the strip empty, so even a caught reply looks faint next to the MoE models.

**Found on the way, not part of this plan:** the fast model is demoted (356–420 MB in shared RAM) **even right after each reload**, so Pipopiler reloads it every ~10 min, 31 times today (`Pipopiler/logs/service.log`). Graphics memory is 3.8 of 4.0 GB in use, with Comet, the Claude app, VS Code, Edge WebView and others holding some. That's a separate Pipopiler fix (stop reloading when a reload can't help), proposed as its own task.

**The memory page (your choices, 2026-12-06):**
- 3D, in the same circuit style as the model page;
- **max's recalls light up live**, sending file and section names only, never the question;
- HUD readouts are the only extra: no new-notes glow, no region labels in 3D, no report on the page;
- a note's source is shown by shape, all orange;
- laptop and phone equally, like the model page.

## Part 1: Fix: the model page shows every reply

### 1a. Probe: never miss a reply (`apps/brain/agent/pipo_probe.py`, Router thread)
- **Poll faster while someone watches:** poll `/slots` every **0.25 s** while sampling is on (it already stops when nobody watches). It's a local HTTP call costing ~1 ms. Keep `/models` and `/metrics` at 2 s.
- **Catch replies that finish between polls:** also read the `/metrics` totals (`tokens_predicted_total`, `prompt_tokens_total`) every second. A rise since the last frame means a reply ran even if no poll saw it busy.
- **Count work per frame:** gather into each 1 s frame:
  - `gen_n`: tokens generated, from `n_decoded` deltas, or from the metrics delta when that's larger;
  - `prompt_n`: prompt tokens read;
  - `busy_ms`;
  - the phases seen.
- **Send `act` for dense models too** (today only the MoE trace sends it): `act: {tps, phase, last_ms, gen_n, prompt_n}`.
  - Phase is `reading` if any prompt work was seen, else `gen` if `gen_n > 0`, else `idle`.
  - `last_ms` is the time since the last work.
- **Keep the cost low:** probe CPU under 3% and RAM under 60 MB, the same limits as Phase C1.

### 1b. Web: replay that work on the dense view
- **`lib/types.ts`:** add `gen_n` and `prompt_n` (both optional) to `ProbeFrame.act`.
- **`components/brain3d/engine.ts`, dense branch of `step()`:**
  - Replace the live `genTps` rate with **replayed work**. Each frame's `gen_n` becomes that many sweeps, spread evenly over the next second, 1.4 s behind live like the MoE replay.
  - `prompt_n > 0` gives a steady reading sweep.
  - Sweeps are capped at about 24 a second.
  - So a 23-token reply plays as 23 sweeps instead of nothing.
- **Make the dense view as readable as the MoE one:** dense sweeps fill `out.fronts` and `out.front`, so the pulse rings and the HUD layer work. `out.strip` becomes one cell per layer (topk 1) lit up to the front.
- **`Brain3D.tsx` `setData`:** pass `act.gen_n` and `act.prompt_n` through, and take the phase from `act` when present.
- **`Hud.tsx`:** for dense models, "Helpers working" reads "Layers working". The strip shows layers only.

## Part 2: The memory page: a live 3D memory core

### 2a. The look (`src/components/brain3d/MemorySphere.ts`, new, a plain three.js class like `DataSphere`)
- **Same visual system:** hex-mesh core, trace shell, orange structure that never blooms, red only for live activity, breathing and idle glints. Move the shared pieces (`hexShell`, `shellTraces`, `lineMat`, `pointMat`, `pointCloud`, `hash`) into **`components/brain3d/holo.ts`** so both spheres use them.
- **Regions (Graphify communities):**
  - Each region is a cluster: its centre sits on a Fibonacci sphere at radius 0.75.
  - Its notes spread around that centre (a seeded jitter, then a short force pass on the CPU, run once per upload).
  - Each region turns slowly on its own axis, gyroscope-style, so the core is always alive.
- **Notes (graph nodes):**
  - Instanced pads (hollow circle plus dot), sized by number of links, so the most-linked notes stand out.
  - Colour shows the source, and so does shape, never colour alone:
    - **max's notes:** solid pad;
    - **conversations:** ring;
    - **skills:** diamond.
  - All three use orange shades from `--holo-*`.
- **Links:** curved circuit traces between notes, through the inside of the sphere (quadratic arcs, 8 segments each), faint orange.
- **No labels in 3D** (your choice). Region names show in the region filter, the hover tooltip and the details panel. Choosing a region in the filter flies the camera to its cluster.
- **Reuse the frame from the model page:**
  - `Brain3D`'s Canvas setup: flat linear, OrbitControls, Bloom, PerformanceMonitor effect shedding, Pause store, off-screen pause, touch-pan-y and camera fit.
  - Factor that shell out into **`components/brain3d/HoloCanvas.tsx`** so both pages share it.

### 2b. Live recall: notes light up when max remembers
- **`recall_server.py`:** after each lookup, also append one JSON line to `~\.pipoai-brain\recall-events.jsonl`: `{t, ms, hits: [{file, section}]}`.
  - The vault-relative file and section of each note returned.
  - **No question text**, so nothing max was asked leaves the laptop live.
  - The existing `recall.log` stays as is.
- **`pipo_probe.py`:**
  - A second channel, `private-pipo-memory`, with its own occupancy check (every 10 s, the same as the model channel).
  - While it's occupied, tail `recall-events.jsonl` and publish each new line as event `recall`. Nothing is published when nobody watches.
- **`api/pusher/auth/route.ts`:** allow exactly the two channels, `private-pipo-model` and `private-pipo-memory`, still owner-only.
- **On the page:**
  - Each hit maps to the nodes whose `source_file` matches.
  - A red pulse runs from the core along the links to those notes.
  - The notes flash red and stay highlighted for ~3 s, with sparks like the model page.
  - A "Last recall" HUD line shows the time, hit count and lookup ms.

### 2c. Upload path (Phase D item still open)
- **`apps/brain/agent/upload.py` (new, stdlib only):**
  - Reads `~\.pipoai-brain\graphify-out\graph.json` and the vault file dates, and trims it to `BrainGraph`.
  - Sends `{graph, summary: {built_at, tier, report}}` to `BRAIN_URL/api/ingest`, the shape the route already accepts.
  - Signs with HMAC exactly as `ingest/route.ts` verifies: header `X-Brain-Signature: sha256=hex(HMAC(secret, "<ts>.<body>"))`.
  - Keys come from the environment, which `brain-build.ps1` fills with `Read-PipoEnv`. Values are never printed.
- **`brain-build.ps1`:** calls `upload.py` after a successful build. With no `BRAIN_URL` or `BRAIN_INGEST_SECRET` it says "upload skipped".
- **Keys you add (names only):** `BRAIN_URL` and `BRAIN_INGEST_SECRET` (32+ characters) to `.env.local` and Vercel, and `BLOB_READ_WRITE_TOKEN` on Vercel. `.env.example` lists them.

### 2d. Page and HUD (`app/brain/memory/page.tsx`, `MemoryGraph.tsx` reworked as `MemoryCore.tsx`)
- **Keep what works today:**
  - the filter row (sources, time window, region, search);
  - the details panel (region, file, date, links);
  - the **table view**, which stays the accessible source;
  - the "No memory graph yet" empty state.
- **Replace sigma.js with the 3D core.** Filters dim hidden notes rather than rebuilding. Search and region focus fly the camera to the match.
- **HUD (DOM, the same style as the model page):**
  - top left: notes, links, regions;
  - top right: built time and tier, recalls today, last recall;
  - Pause button.
  - Phones get one compact line.
- **Drop dependencies:** remove `sigma`, `graphology` and `graphology-layout-forceatlas2` once nothing imports them (`pnpm remove`).

## Critical files
- **Edit:**
  - `apps/brain/agent/{pipo_probe.py, recall_server.py, brain-build.ps1}`
  - `brain/src/components/brain3d/{engine.ts, Brain3D.tsx, Hud.tsx, DataSphere.ts}` (imports move to `holo.ts`)
  - `brain/src/app/brain/memory/page.tsx`
  - `brain/src/app/api/{pusher/auth,ingest}/route.ts`
  - `brain/src/lib/types.ts`
  - `.env.example`
  - `.plans/SOPHISTICATEDMEMORY.md` (Phase D notes) and `.plans/BRAINVIEW.md`
- **New:**
  - `.plans/MEMORYVIEW.md` (this plan)
  - `apps/brain/agent/upload.py`
  - `brain/src/components/brain3d/{holo.ts, HoloCanvas.tsx, MemorySphere.ts}`
  - `brain/src/app/brain/memory/MemoryCore.tsx`
- **Reuse:**
  - `Read-PipoEnv` (`scripts/env.ps1`)
  - the probe's Pusher HMAC client and occupancy gate
  - `checkOwner`, `getJson`/`putJson`, `kindOf`/`perDay` in `lib/`
  - `NotAllowed`, `PageHeader`, `SignalBand`

## Order
0. Save this plan to `D:\PipoAI\.plans\MEMORYVIEW.md` (you asked). Progress notes go there as we go, and `SOPHISTICATEDMEMORY.md` Phase D gets a pointer to it.
1. Part 1 (the fix), checked live, before you deploy.
2. 2c, the upload path.
3. 2a and 2d, the core and the page.
4. 2b, live recall.

## Verification
1. **Fix:**
   - With `/brain/model` open on localhost, send max a short Telegram message.
   - The page shows Reading, then a burst of sweeps with pulse rings, and the HUD layer moves.
   - `pipo_probe.py --print 30` during the reply shows nonzero `gen_n`.
   - Probe CPU stays under 3% and RAM under 60 MB.
   - With no viewer, the probe publishes nothing.
2. **Upload:**
   - `upload.py` against localhost returns `{ok, nodes, links}`.
   - A bad signature gets 401.
   - The memory page shows the graph and the right summary.
3. **Memory core:**
   - Browser pane checks at laptop width and 375 px, dark and light.
   - Regions turn, sources read by shape, choosing a region flies the camera to it, and tapping a note opens its details.
   - The table view lists every note, and filters and search work.
4. **Live recall:**
   - Ask max "what did we do on December 5?" with the memory page open.
   - The returned notes flash red with a pulse from the core within ~2 s.
   - The Pusher event carries no question text.
   - With the page closed, nothing is published.
5. `pnpm exec tsc --noEmit` and `pnpm exec eslint src` pass. Nothing is committed unless you ask.

## Out of scope
- The fast model's demotion loop: a separate Pipopiler task.
- Showing question text live.
- A 2D graph view.
- New-notes glow, region labels in 3D, and the build report on the page (not chosen).

## Progress (2026-12-06)
- Part 1 (fix): done and checked live by Atharva with a Telegram message.
- 2c upload: `apps/brain/agent/upload.py` (stdlib, HMAC as ingest/route.ts), run by `brain-build.ps1` after a good build; "upload skipped" without `BRAIN_URL` / `BRAIN_INGEST_SECRET` (both in `.env.example`). Not yet sent to a live app.
- 2a/2d core and page: `components/brain3d/{holo.ts, MemorySphere.ts, MemoryCanvas.tsx}`, `app/brain/memory/MemoryCore.tsx`. Shared pieces moved to holo.ts (DataSphere and Brain3D import them). Deviation: no separate HoloCanvas component; MemoryCanvas repeats the small Canvas setup and shares the stores and colours through holo.ts instead. sigma, graphology and forceatlas2 removed.
  Checked in the browser pane with the real graph (113 notes, 23 named regions): laptop and 375 px, dark and light, region flight, tap to select, hover label, recall pulses.
- 2b live recall: `recall_server.py` appends `{t, ms, hits:[{file, section}]}` to `recall-events.jsonl` (trimmed to 2,000 lines; no question). `pipo_probe.py` checks `private-pipo-memory` every 10 s and publishes new lines as `recall` with the day's count. Pusher auth allows both channels. max's running recall MCP server needs a restart to pick up the new logging.
- `brain/.data/` (local dev store) is now git-ignored; it had not been.
