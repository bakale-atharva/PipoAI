# Plan: the compute brain, v3: a living gyroscope AI core (animated, readable, with HUD)

## Context
Parts 1 and 2 are done: the llama.cpp trace ring and the probe frames carry which helpers each token picks. Part 3 (the 3D view) has gone through three looks, and none landed:
- **A human brain:** rejected.
- **A glowing data sphere:** "looks like the sun, can't see the nodes".
- **A ring orrery:** "very basic", "it should keep revolving", "the helpers working don't revolve".

**Root cause of the "frozen" look:** `Brain3D` follows `prefers-reduced-motion`. When the OS asks for less motion (Windows "Animation effects" off, which this machine reports), it renders on demand and the engine shows still frames. So the user mostly saw a static picture.

**Design brief from research:** the film's Jarvis (Animal Logic) is "orange and box-like… made out of code or data". It is "almost like a traditional orrery, with planetary rings that move around and rings made out of blocks of data", rings that "get agitated" and spin, with a "cause and effect" transfer of information. We build an original take on that, driven by real data.

**User decisions (2026-12-06):**
- Always animate, with a pause button.
- Procedural, in code (no model file).
- HUD readouts.
- Idle life.
- Orange structure, with cyan for firing.
- Gyroscope tumble.
- Pulse wave plus sparks.
- Laptop and phone equally.

## Keep (already built, working, lint-clean)
- `brain/src/components/brain3d/engine.ts`: turns frames into per-helper residency, heat and fire, plus token replay 1.4 s behind live, arcs and the dense/MoE fallback sweep.
- `DataSphere.ts`: the rings layout (one ring per layer, one block per helper, rows on inner rings), per-ring InstancedMesh, the block shader (hollow = SSD only, solid = RAM, yellow = heat, cyan = firing), `hit()`, `select()` and `updatePositions()`.
- `StoragePool.ts` (VRAM/RAM/SSD rings and stream), `Brain3D.tsx` (R3F Canvas, OrbitControls, Bloom, PerformanceMonitor, the container-query frame, tooltip and legend), the `--holo-*` tokens including `--holo-fire`, and the ModelMap wording.

## Changes

### 1. Motion always on, with a pause (`Brain3D.tsx`)
- Drop the `prefers-reduced-motion` store.
- Add `paused`: a `useSyncExternalStore` over localStorage key `pipo.brain.paused`, default false.
- A small HUD button (top-right) reads "Pause" or "Play". Paused means `frameloop="demand"` and the engine's still path.
- `frameloop` is "never" only when off screen or the tab is hidden (this already exists).
- Remove the harness `?motion` hack.

### 2. Gyroscope tumble (`DataSphere.ts`)
- **Per-ring motion state:**
  - spin about the ring's own axis (exists)
  - precession of the tilt axis: `phi += prec*dt`, with prec 0.03–0.12 rad/s and alternating sign
  - a nodding tilt: `tilt = tilt0 + amp*sin(t*w + ph)`, with amp 0.15–0.4
  - built each frame as a quaternion: Y-spin, then tilt about a horizontal axis at `phi`
- The whole group also turns slowly (0.04 rad/s), on top of the camera's autoRotate.
- **Agitation:** an eased multiplier from live tok/s, 1× when idle and up to 2.6× when busy, applied to spin and precession. When generating, it visibly speeds up.
- `updatePositions()` runs each frame (it already does), so firing helpers, sparks and trails ride on their turning ring. That fixes "the helpers working don't revolve".

### 3. Firing: pulse wave and sparks (`engine.ts` + `DataSphere.ts`)
- **Engine:** `step()` also returns fire events: the helper indices whose layer crossed its fire time this frame, per token, plus `front` (the newest token's current layer) for the HUD.
- **Block pop:** fast attack (~60 ms), then 520 ms decay. Scale up to 1.9×, lift outwards 0.04, cyan, above 1.0 so it blooms. Mostly exists; the attack curve is new.
- **Shockwave:** one thin cyan ring per token, billboarded to the camera.
  - It expands from the core to the outer ring in sync with the token's layer front, fading as it goes.
  - It's a pooled set of 12 line loops.
- **Sparks:** a GPU points pool of 2,000. Each fire event spawns 3 sparks at the block's world position.
  - Velocity is outward plus the ring's tangential velocity.
  - Life is 450 ms. They're additive, cyan and shrinking.
  - Positions are integrated in JS into one buffer; that's cheap at this count.
- **Path pulse:** the trail segments exist; add a bright head point travelling along each segment while its progress p < 1, so you see information move ring to ring.

### 4. Idle life (`DataSphere.ts`), all in orange so that cyan only ever means real work
- **Breathing:** a 0.2 Hz brightness swell on the guides and the core.
- **Scan sweep:** every 7 s a plane passes through the sphere and lifts block brightness slightly as it crosses (shader uniform `uScan`).
- **Thought flickers:** about 2 a second, a random resident helper glints orange for 300 ms. Never cyan, and never counted in the HUD.
- The core pulses with tok/s when busy, and slowly when idle.

### 5. HUD readouts (new `brain3d/Hud.tsx`, DOM overlay in the existing frame)
- **Top-left:** the model short name; the phase `GENERATING · READING · IDLE` (with a blinking dot when generating); live tok/s large in mono.
- **Top-right:**
  - `LAYER 17 / 40` (the newest token's front)
  - `HELPERS FIRING n` (the last second)
  - `TOP-8`
  - the Pause button
- **Bottom-left:** a mini "last token" strip, a 2D canvas of L × topk cells. It lights column by column as the wave passes and doubles as a readable key for the 3D firing.
  - Hidden below `@sm/brain`.
- **Bottom-right:** no change. The ring labels already give VRAM, RAM and SSD.
- **How it updates:** at 8 Hz from `useFrame`, through refs writing `textContent`, with no React re-render per frame. The strip is drawn into its canvas directly.
- **Layout:** container queries. Below `@md/brain` the HUD collapses to one compact top line (phase · tok/s · layer).
- **Accessibility:** the HUD is `aria-hidden`. The figure's `aria-label` and the table view stay the accessible source.
- **Style:** Geist Mono, uppercase, tracked, in `--holo-line`/`--holo-fire`, with thin bracket corners. Text never glows.

### 6. Performance, so it runs on both laptop and phone
- DPR stays at [1, 1.5].
- PerformanceMonitor decline turns off bloom, then sparks, then drops DPR to 1, in steps.
- Rendering pauses off screen or in a hidden tab (already in place).
- Arcs are capped (MAX_ARCS) and sparks pooled; nothing is allocated per frame.
- The target is 60 fps on the laptop iGPU and ≥ 30 on a phone.

### 7. Wording and docs
- **Legend:** add "Faint orange glints = idle activity, not tokens".
- **ModelMap text:** mention that the rings speed up with the token rate.
- **`D:\PipoAI\.plans\BRAINVIEW.md`:** a Part 3 note covering the redirects, the final design and the decisions above.

## Critical files
- **Edit:**
  - `brain/src/components/brain3d/DataSphere.ts` (tumble, wave, sparks, path heads, idle)
  - `engine.ts` (fire events, front)
  - `Brain3D.tsx` (motion and pause, mounting the HUD, fallback steps)
  - `brain/src/app/brain/model/ModelMap.tsx` (one line)
  - `.plans/BRAINVIEW.md`
- **New:** `brain/src/components/brain3d/Hud.tsx`
- **Delete after the check:** `brain/src/app/dev-brain/` (the temporary harness)

## Verification
1. `pnpm exec tsc --noEmit` and `pnpm exec eslint src` pass.
2. **Visual check in the browser pane** (needs the user at the computer to approve the browser) on `/dev-brain`, which replays the recorded real hard-model frame:
   - The rings tumble and spin continuously.
   - Every token sends a cyan wave out ring by ring at about the frame's tok/s, with sparks and moving path heads.
   - Firing blocks visibly ride their ring.
   - The HUD numbers update, and the mini strip lights in step with the wave.
   - Pause freezes everything; Play resumes it.
3. **Idle check:** the harness with `act` and `recent` removed shows breathing, the scan and orange glints, with no cyan.
4. **Responsive check:** desktop width and 375 px, dark and light. The HUD collapses on narrow screens, the labels don't overlap, and vertical swipes still scroll the page.
5. **Frame rate:** a requestAnimationFrame counter in the pane (≥ 50 fps on desktop), and the PerformanceMonitor fallback still works.
6. **Live:** `/brain/model` while the hard model generates. The ring speed and wave rate follow real tok/s, and the HUD layer and tok/s match the figures strip.
7. Delete the harness, then report and wait. Nothing is committed unless asked.
