# Plan: the compute brain: a 3D Jarvis-style brain with live helpers and the storage pool (Phase C2 + the new /brain/model)

## Context
The current `/brain/model` view is a flat 2D side-view drawing (`brain/src/app/brain/model/BrainView.tsx`). It shows which experts are in RAM and sends one pulse per token, but it can't show **which helpers (MoE experts) fire**, and it doesn't feel like Jarvis's brain in *Age of Ultron*. You want:
- A proper **3D brain model, like Jarvis's**: amber hologram, rotatable.
- The **helpers that are active while the model computes** highlighted, with an animation.
- The **whole memory and storage pool** (VRAM, RAM, SSD) shown around the brain: Jarvis-style rings and data streams, but restrained enough to stay on-design.
- Low cost on the laptop. All rendering happens on the viewer's device; the laptop only sends the small Pusher frames it already sends, at 1 Hz and only while someone is watching.

The memory brain (`/brain/memory`, the graph laid out as a brain map) is a **later, separate plan**. This plan builds the compute brain and a 3D engine designed so the memory brain can reuse it.

Your decisions:
- Amber hologram, on the brain canvas only. The rest of the app stays Datamatics.
- 3D you can rotate.
- Build the trace now (Phase C2).
- Storage rings and streams, but hairline and on-design.

## Step 0: Save the plan
The first action after approval: save this plan as `D:\PipoAI\.plans\BRAINVIEW.md`, as you asked.
- `SOPHISTICATEDMEMORY.md` gets a pointer to it under Phase C2.
- "Done" notes for each part go into BRAINVIEW.md as we go.
- After that, stop and wait for your go-ahead before Part 1, matching the step-by-step approvals.

## What already exists (reuse)
- **The router's picks are already visible.** `experiments/05-expert-preread/preread.patch` hooks `ggml_compute_forward_mul_mat_id`. Thread 0 has `matrix_row_counts[e]` (which experts this op uses) and `src0` (its name is `blk.N.ffn_{gate,up,down}_exps.weight`).
  - The code (30B) and hard (35B) models run with `NCpuMoe = 99` (`Pipopiler/scripts/config.ps1`), so **every expert matmul runs on the CPU**, and the hook sees every pick while generating.
  - Prompt batches may be offloaded to the GPU, so the hook can miss picks during the prompt pass. The UI labels that phase "reading".
- `experiments/05-expert-preread/build.ps1` (rebuilds the DLL into `Pipopiler/bin/llama-b12973-preread/`) and `preread-ab.ps1` (speed and output-hash A/B).
- `apps/brain/agent/pipo_probe.py`:
  - `Probe.frame()` (line ~430) already sends `grid` (expert residency, `nib4-zlib-b64`), `sys`, `llm`, `proc` and `layers`.
  - `Pusher.trigger` and the occupancy gate already work; the user confirmed "viewer connected".
- **Web:**
  - `brain/src/lib/frame.ts` `decodeGrid()` handles the nibble grid.
  - `ModelMap.tsx` handles Pusher, figures, slots and the BRAIN/TABLE switch.
  - `LayerTable` and `DenseTable` stay as the accessible table view.
  - `BrainView.tsx` has the anatomy maths (silhouette, depth = layer) to port to 3D.

## Part 1: Trace ring in llama.cpp (Phase C2)
Extend `preread.patch`, in the same function and called by thread 0 only:
- **Switch:** `PIPO_TRACE=1` (read once, like `PIPO_PREREAD`). When it's on, the patch creates a named file mapping `Local\PipoExpertTrace` (~200 KB).
- **Header:** `{magic 'PXT1', version, n_slots=4096, entry_size, int64 write_idx}`.
- **Entry (48 B):** `{uint64 qpc_ticks; uint16 layer; uint16 n_rows; uint32 reserved; uint8 picked[32]}`, where `picked` is a 256-bit expert bitmap.
- **What's recorded:** only ops named `blk.N.ffn_gate_exps` (or `ffn_gate_up_exps` for fused models), so each layer and token is recorded once, not three times. The layer is parsed from `src0->name`.
- **Writing:** fill the slot, then `InterlockedIncrement64(&write_idx)`. This is lock-free with a single writer. Any failure means no trace and unchanged maths.
- `Pipopiler/scripts/start.ps1` adds `set PIPO_TRACE=1` next to `PIPO_PREREAD=1` in the `cmd /c` line, plus a `config.ps1` switch `Trace = $true`.
- **Rebuild and check:** run `build.ps1`, then `preread-ab.ps1` with a new 4th arm `preread-on+trace`.
  - **The bar:** generation tok/s within noise of `preread-on`, and the same output hash. Otherwise, revert by setting `Trace = $false`.

> **Step 0 done (2026-12-06):** plan saved here; pointer added under Phase C in `SOPHISTICATEDMEMORY.md`.
>
> **Part 1 done (2026-12-06). Passed.** What changed from the plan as built:
> - **Entry is 96 B, not 48:** `{int64 seq; uint64 qpc; uint32 pid; uint16 layer; uint16 n_expert; uint32 n_rows; uint32 reserved; uint8 picked[64]}`. The bitmap is 512-bit, for headroom over 256 experts.
> - **Header is 64 B** and adds `qpc_freq`.
> - **Writing:** a slot is claimed with `InterlockedIncrement64`, then `seq = slot+1` is written last behind a barrier. That makes it safe with several writers (code and hard model processes), and readers can drop torn entries.
> - **Ring check, hard model, 12 tokens:** 40 entries per generated token (L0–L39), exactly 8 experts each, one pid. One token takes 130–210 ms to cross all layers.
> - **Speed A/B, 3 cold rounds:** `preread-on` 5.38 tok/s against `preread-on+trace` 5.82. That's within noise. Output was identical in all 6 runs (`81D11958A4A7`). Full table in `experiments/05-expert-preread/README.md`.
> - **Live:** `config.ps1` sets `Trace = $true`, and the router runs with the trace on.
> - `preread-ab.ps1` gained `-Only <arm,arm>`.

## Part 2: Probe reads the ring
In `pipo_probe.py`, add a new class `Trace`:
- Opens the mapping with `OpenFileMappingW` (read-only, through ctypes, as `Counters`/`Remote` already do). It re-opens when the model process changes.
- Each tick it reads the entries since the last `write_idx` and groups them into **tokens**: a new token starts when the layer number drops back.
- **What it keeps:**
  - `heat[layer][expert]`: picks with exponential decay (half-life 2 s), sent as a nibble grid (`nib4-zlib-b64`, same encoder as `grid`).
  - `recent`: the last ≤6 tokens' exact picks, as `[[t_offset_ms, base64(layers × top-k expert ids as uint8)]]`. That's 40×8 = 320 bytes per token, about 2.6 KB for 6 tokens.
  - `act_tps`: tokens counted from the ring in the last second.
- **New frame keys:** `heat`, `recent`, `topk`.
  - Only while `PIPO_TRACE` data is fresh; otherwise they're omitted, and the web falls back to residency plus the generic pulse.
  - The frame stays under Pusher's 10 KB limit. It's ~1–2.6 KB today, plus ~2 KB heat and ~2.6 KB recent. Size is logged in `--print` mode, and if a frame would go over 9 KB the probe trims `recent`.
- **Dense fast model:** no ring entries (it has no experts). Each token fires every layer, so the web animates a full sweep. That's accurate, not invented.
- **Laptop cost:** one memcpy of new entries per second plus a 10k-cell decay. The current bar (CPU <3%, RAM <60 MB) must still hold.

> **Part 2 done (2026-12-06). Passed.** `class Trace` in `apps/brain/agent/pipo_probe.py`. How the frame keys came out (Part 3 reads these):
> - **`topk`:** 8. The model's `n_expert_used`.
> - **`heat`:** `{enc: "bit2-zlib-b64", rows, cols, levels: [0.3, 1.5, 3.5], half_life_s: 2, data}`.
>   - This is a **2-bit** grid, 4 levels, first cell in the high bits.
>   - The plan's 4-bit grid took ~5 KB while generating and pushed the replay tokens out, so it was dropped. 2-bit is ~2.3 KB.
>   - Prompt batches count ¼ per pick, because the bitmap can't say how many of the batch's tokens used each expert.
> - **`recent`:** `{id_bytes: 1, tokens: [[id, start_ms, cross_ms, b64], ...]}`.
>   - `id` rises and is unique (the ring index of the token's first entry). Tokens from the last 1.3 s are sent, so a token can appear in two frames: **dedupe by `id`**.
>   - `start_ms` is relative to the frame's `t` (negative). `cross_ms` is the time to go from layer 0 to the last layer.
>   - `b64` holds `rows × topk` expert ids, in layer order. 0xFF (or 0xFFFF with `id_bytes` 2) means no pick in that layer.
>   - Only single-token steps are included. Steps with several slots at once and prompt batches go into heat only.
> - **`act`:** `{tps, phase: "gen" | "reading" | "idle", last_ms}`. `last_ms` is the time since the last ring entry.
> - **Present only for MoE models,** and only while the trace is fresh: the last entry is under 30 s old, or heat hasn't faded yet. The dense fast model never has them.
> - **Size guard:** frames are capped at 9 KB. Trimming drops the oldest tokens down to 3 first, then heat, then the rest.
> - **Live check (hard model, 200 tokens):**
>   - The probe counted 5–7 tok/s against the server's 5.92.
>   - Each frame carried 6–8 token paths, 109–251 ms per token. Frames were 7.6–9.0 KB, and heat was never trimmed.
>   - A decoded token had 40 layers × 8 distinct ids, and every one of its picks showed in heat.
>   - Probe cost: 0.6% of the machine's CPU and ~10 MB RAM (bar: <3%, <60 MB).
> - **Restarted:** the background probe now runs this code. The fast model and max's 21,292-token cache were restored after the check.

## Part 3: The 3D brain (web, renders on the viewer's device)
**New deps (check versions with Context7 first):** `three`, `@react-three/fiber`, `@react-three/drei` (OrbitControls), and `@react-three/postprocessing` (bloom). The brain is loaded with `next/dynamic` (`ssr: false`), so nothing renders on the server and the hydration risk is zero.

**Files:**
- `brain/src/components/brain3d/anatomy.ts`: procedural 3D brain, seeded, so it's the same on every load.
  - Two hemispheres (ellipsoids shaped like the current 2D silhouette, with frontal/temporal/occipital lobes), sulci from 3D noise displacement, a longitudinal fissure, cerebellum and stem.
  - `placeNeurons(L, E)` puts layer *l* at depth `l/L`, from the thalamus core out to the cortex. Expert *e* is spread evenly over that shell (Fibonacci sphere, warped into the brain shape), split between the hemispheres.
  - Positions are cached per model.
  - Shared with the future memory brain.
- `brain/src/components/brain3d/BrainScene.tsx`: the R3F `<Canvas>`.
  - **Neurons:** one `THREE.Points` with a custom shader. Per-point attributes: `resident` (0–1 from `grid`), `heat` (from `heat`), `fire` (the current token, animated), `demoted`.
    - Additive blending, amber palette: dim amber for "on SSD only", warm amber for "in RAM", bright gold-white for "firing now".
    - 10k points is trivial for WebGL.
  - **Shell:** a faint wireframe or point-cloud cortex surface and the fissure lines (holographic scan look), with a slow scan-line sweep shader.
  - **Helper firing:** `recent` tokens are replayed spread across the second they cover.
    - For each token, the 8 picked helpers in layer *l* flare one after another, layer by layer, from the core to the cortex.
    - Arcs (line segments) join the picks in layer *l* to the picks in layer *l+1*, with a pulse travelling along them. That's the token's real path through the helpers.
    - Each flare fades over ~600 ms.
  - **Without the trace:** the generic pulse at `gen_tps`, as now.
  - **Camera:** slow auto-rotate (paused while dragging), OrbitControls to rotate and zoom, damped.
  - **Click a neuron:** locks a tooltip: layer, helper, % in RAM, how often it fired recently.
  - **Bloom:** modest. Lowered on weak GPUs: DPR capped at 1.5, and bloom turned off if the frame time stays above 25 ms.
  - **Reduced motion:** no auto-rotate, no arcs, instant state changes.
  - **Tab hidden:** `frameloop="demand"` and a paused clock.
- `brain/src/components/brain3d/StoragePool.tsx`: rings and streams, deliberately restrained.
  - Three **hairline rings** orbit the brain at slight tilts: `VRAM 4.0 GB`, `RAM 8 GB`, `SSD · model file`.
  - Each ring has a filled arc for its real use (`sys.vram_used_mb`, `sys.ram_used_mb` with standby shown as a second, dimmer arc, and expert bytes resident versus `resident.expert_total_mb`).
  - Labels are Geist Mono drei `<Html>` overlays in Datamatics label style (uppercase, tracked, small). No glow on text.
  - **Streams:** sparse particles flow from the SSD ring into the brain while `sys.disk_read_mbs > 0`, at a rate proportional to MB/s (capped). The fast model streams VRAM→brain instead.
  - **Demotion:** the VRAM ring shows the shared-RAM share as a segment in the urgent colour (`--destructive`), with the same wording as now.
- **Theme tokens:** add brain-only `--holo-1` (amber `#ffb347`), `--holo-2` (gold `#ffd27a`), `--holo-hot` (`#fff3d6`) and `--holo-dim` to `globals.css`.
  - Light mode keeps the same scene but on the ground colour, with darker amber ink (`#b36b00`), no bloom and normal blending.
  - The rest of the UI stays black and white.
- `ModelMap.tsx`:
  - Replace `<BrainView>` with the dynamic `<Brain3D frame cells heat recent />` as the hero, full width, ~70vh.
  - Figures, slots and the table view stay.
  - Add a small legend under it: "in RAM", "on SSD only", "firing now", "shared RAM (demoted)", "one arc = one token's path".
  - Remove the old 2D `BrainView.tsx` once the 3D brain works.
- `brain/src/lib/frame.ts`: `decodeRecent()` (base64 to `Uint8Array[]`) and types for `heat`, `recent` and `topk` in `lib/types.ts`.

> **Part 3, first pass built (2026-12-06), then redirected.** You decided the procedural human brain won't do. Part 3 will move to a react-three-fiber component library with a **Jarvis model you provide**.
>
> **What exists now, and what carries over:**
> - **Keeps (the data layer, independent of the model):**
>   - `lib/types.ts` has the `heat` / `recent` / `act` / `topk` types and `TracedToken`.
>   - `lib/frame.ts` has `decodeHeat()` (2-bit) and `decodeRecent()`.
>   - `ModelMap.tsx` decodes heat and loads the brain with `next/dynamic` (`ssr: false`), with the reworded explanation.
>   - The `--holo-*` tokens are in `globals.css`.
>   - `three@0.187` is installed.
> - **Reusable logic in `components/brain3d/BrainScene.ts`:**
>   - Token replay: 1.4 s buffer, dedupe by `id`, layer-by-layer flares, nearest-pick path arcs.
>   - Fallback sweep with no trace.
>   - Heat and residency easing, bloom fallback, reduced motion, pausing when the tab is hidden or the brain is off screen, and tap/hover inspect.
>   - All of it is written against a neuron layout (`positions` per (layer, expert)), so it can sit on any model's points.
> - **Reusable as is:** `StoragePool.ts` (VRAM/RAM/SSD rings, streams, short labels in narrow containers).
> - **To replace:** `anatomy.ts` (the procedural brain shape and neuron placement). The shell meshes in `BrainScene.ts` give way to the provided model.
> - **Responsive** by container query: `@container/brain`, square frame on narrow containers, 16:10 from `@2xl`. Ring labels and the hint shorten when narrow. The camera backs off on narrow aspects. `touch-action: pan-y`, so phones can still scroll past it.
> - **Checked:**
>   - Recorded real hard-model frame in a temporary dev page (now deleted): desktop and 375 px, dark and light, still and animated.
>   - `tsc` and `eslint` clean.
>   - Not checked live on `/brain/model`: the in-app browser is signed in to a non-owner account.
> - **Removed:** the old 2D `BrainView.tsx`.
> - **Open, needs your input:** the model file (format, and where it lives), and which R3F component library. Then: map layers and helpers onto the model, and port the scene to R3F (`<Canvas>`, `useFrame`, drei `<Html>` labels).

> **Part 3, v3 built (2026-12-06): the living gyroscope.** Full plan and decisions: `.plans/JARVISMODEL.md`.
> - **How we got here:**
>   - The human brain was rejected.
>   - The glowing data sphere "looked like the sun".
>   - The static ring orrery was "too basic".
>   - It looked frozen because the view followed the OS reduced-motion setting, which this machine reports.
> - **Decisions:**
>   - Always animate, with a Pause button remembered per device.
>   - Procedural, in R3F (no model file).
>   - Orange structure, with cyan only for real work.
>   - Gyroscope tumble, pulse wave plus sparks, HUD readouts and idle life.
>   - Laptop and phone equally.
> - **Files (`brain/src/components/brain3d/`):**
>   - `engine.ts`: the data layer, plus fire events, wave fronts and path heads (`StepOut`).
>   - `DataSphere.ts`:
>     - one ring per layer, spinning, nodding and precessing, faster with tok/s
>     - one block per helper, riding its ring
>     - cyan flash and lift, sparks, shockwaves and path heads
>     - orange breathing, scan and glints when idle
>   - `Hud.tsx`: model, phase, tok/s, live layer, helpers working, the last token's strip and the Pause button. It updates at 8 Hz through DOM refs.
>   - `Brain3D.tsx`: Canvas, OrbitControls, Bloom, PerformanceMonitor shedding (bloom, then sparks, then DPR 1), tooltip and legend.
>   - `StoragePool.ts`: re-centred on the origin.
>   - Deleted: `anatomy.ts` and `BrainScene.ts`. Added: `--holo-fire` in `globals.css`.
> - **Checked:** `tsc` and `eslint` clean.
> - **Checked 2026-12-06 in the browser pane:** laptop width and 375 px, dark and light, on the recorded hard-model frame. The look then moved to circuit-trace bands (the user's ArtStation reference): hex-mesh core, trace shell, needle ring, red for working helpers, layers spread out (R_CORE 0.42, R_OUT 1.14); phones fit the model to the width and hide the memory-ring labels. The user approved it; the temporary harness `src/app/dev-brain/` is deleted. Frame rate not measured.

## Out of scope (next plan)
- The memory brain (`/brain/memory` as a brain map of the Graphify graph). It reuses `anatomy.ts` and `BrainScene` with memories as neurons and regions as communities.
- The upload of memory graphs (`upload.py`), `DESIGN.md`, and the Phase D docs. Those stay pending from the earlier list.

## Critical files
- **Edit:**
  - `experiments/05-expert-preread/preread.patch`, `build.ps1`, `preread-ab.ps1` (trace arm)
  - `Pipopiler/scripts/start.ps1`, `config.ps1`
  - `apps/brain/agent/pipo_probe.py`
  - `brain/src/app/brain/model/ModelMap.tsx`, `brain/src/lib/frame.ts`, `brain/src/lib/types.ts`, `brain/src/app/globals.css`, `brain/package.json`
- **New:** `brain/src/components/brain3d/{anatomy.ts, BrainScene.tsx, StoragePool.tsx, Brain3D.tsx}`
- **Remove:** `brain/src/app/brain/model/BrainView.tsx`, after the switch.
- **Docs:** add a "Phase C2 done" note in `.plans/SOPHISTICATEDMEMORY.md` and update the experiment 5 README (trace switch).

## Verification
1. **Patch:**
   - `build.ps1` succeeds.
   - With `PIPO_TRACE=1`, `pipo_probe.py --print 5` shows ring entries per layer during generation on the hard model.
   - Each token has 40 layer entries with 8 bits set.
   - `preread-ab.ps1` with the trace arm: tok/s within noise of `preread-on`, and the same output hash.
2. **Probe:**
   - Frame JSON stays under 9 KB (logged).
   - Probe CPU <3% and RAM <60 MB while generating.
   - With no viewer it publishes nothing (the existing gate).
3. **Web (dev):**
   - `pnpm exec tsc --noEmit` and `pnpm exec eslint src` are clean.
   - A temporary dev-only harness page feeds recorded real frames (saved from `--json`) to check the scene, then is deleted.
   - Look at screenshots in both themes.
   - Measure FPS (aim for 60 on a laptop iGPU, with the bloom fallback working).
   - With reduced motion, the scene is still.
4. **Live:**
   - Open `/brain/model` signed in while max answers on the hard model.
   - Helpers flare along per-token paths at about the real tok/s.
   - The SSD stream follows the disk-read rate.
   - RAM and VRAM ring arcs match the figures strip.
   - Switching to the fast model shows the dense sweep and the demotion segment.
5. **Vercel:** deploy later as part of Phase D. Nothing new is needed on the server: the brain is static JS, and the data is the same Pusher channel.
