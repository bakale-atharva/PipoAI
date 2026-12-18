# Plan: CORE-140: Picture-in-picture for the brain

Part B of the CORE-122 plan set (`.plans/REMOTEACCESS.md`, `PIPBRAIN.md`, `DECISION.md`, `HARNESS.md`, `FREEGPUS.md`). Order: A → B → C → D; E any time.

## Ground rules (every part)

1. Work on one branch per part: `feat/remote-access`, `feat/pip-brain`, `feat/decision`,
   `feat/harness`, `research/free-gpus`. Create each from an up-to-date `main`.
2. Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Every PR
   body ends with `🤖 Generated with [Claude Code](https://claude.com/claude-code)`. **Merge only when the
   user says so.**
3. **Never print, log or commit a secret.** That covers `.env.local`, `GATEWAY_MASTER_KEY`,
   `BRAIN_INGEST_SECRET`, `NVIDIA_API_KEY`, `PUSHER_*`, device keys and tokens. Never paste one into
   chat.
4. **Never change any of these** without asking the user:
   - `Pipopiler/scripts/config.ps1`
   - max's `id_slot: 0`
   - `agents.defaults.model`
   - the Discord mention gate
   - Tailscale's port-443 handler
5. **Do not commit** `out/gigs/RESEARCH.md` (the user's).
6. **Website text never reaches a shell.** Run OpenClaw as `[node.exe, openclaw.mjs, ...argv]`; see
   `apps/brain/agent/sched_sync.py`, the function that reads pnpm's shim. Never go through
   `openclaw.ps1` or `cmd`.
7. For `brain/` (Next.js 16.5):
   - Read `brain/AGENTS.md` and the matching guide in `brain/node_modules/next/dist/docs/` before
     writing pages or routes.
   - Run `pnpm typecheck`, `pnpm lint` and `pnpm build` inside `brain/` (pnpm 12: no `-s` flag).
8. From the Bash tool, start the gateway only with `pwsh -File gateway\gateway.ps1`.
9. If a **Pass** check fails, stop. Write what you saw in `PROGRESS.md` (gitignored) and tell the user.
   Never switch to a different design on your own.

---

## Context

The user wants the live 3D brain from the Model page (`/brain/model`) to **float in a small window
that stays on top** while they work in other apps. This is desktop Chrome or Edge only; that is the
user's choice.

The browser feature is the **Document Picture-in-Picture API**: `window.documentPictureInPicture`. It
opens an always-on-top window whose DOM the page controls. Firefox, Safari and phones don't have it,
so on those the button is simply hidden.

**What floats:**
- the brain (`brain/src/components/brain3d/Brain3D.tsx`, React Three Fiber 9.8, React 19.3);
- three lines: the model in use (the header's `keyBlock` value), tok/s, and the live cloud-call count.

## Two traps the plan avoids (read before coding)

1. **Animation freezes.** R3F drives its render loop with the *main* window's `requestAnimationFrame`.
   When the user switches to another tab or app, Chrome pauses that window's rAF, so a PiP brain would
   freeze. **Fix:** when Brain3D runs inside PiP, set `frameloop="never"` and drive frames from the PiP
   window's own `requestAnimationFrame`, calling R3F's `advance`.
2. **Visibility checks.** Brain3D pauses itself through `document.hidden` and an IntersectionObserver,
   around lines 40–52. Both look at the *main* document. Inside PiP they must use the PiP window's
   document, and treat the brain as on screen.

## Steps (branch `feat/pip-brain`)

### B1. `Brain3D.tsx`: run inside another window

1. Add an optional prop: `hostWindow?: Window`.
2. **Visibility:**
   - If `hostWindow` is set, skip the IntersectionObserver and treat `onScreen` as `true`.
   - Use `hostWindow.document` instead of `document` for `hidden` and for the `visibilitychange`
     listener.
3. **Frame loop:**
   - If `hostWindow` is set, pass `frameloop="never"` to `<Canvas>`. Render a small child component
     `<HostLoop win={hostWindow} />` inside the Canvas.
   - `HostLoop` takes `const advance = useThree((s) => s.advance)`. In a `useEffect` it runs a loop:
     `let id = win.requestAnimationFrame(function tick(t) { advance(t); id = win.requestAnimationFrame(tick); })`.
     Clean up with `win.cancelAnimationFrame(id)`.
   - First check the exact signature of `advance` in `brain/node_modules/@react-three/fiber`; grep for
     `advance`.
4. **Pointer events** need no change: R3F attaches them to the canvas element, which lives in the PiP
   document.

### B2. New `brain/src/components/brain3d/PipBrain.tsx` (client component)

**`export function usePip()`** returns `{ supported, win, open, close }`.
- `supported = typeof window !== "undefined" && "documentPictureInPicture" in window`.
- **`open()`:**
  1. `const pip = await window.documentPictureInPicture.requestWindow({ width: 340, height: 400 })`.
     Add a minimal `declare global` type for `documentPictureInPicture` in this file.
  2. Copy the styles. For each `document.styleSheets` entry:
     - try to read `cssRules` into a new `<style>` in `pip.document.head`;
     - if that throws (a cross-origin sheet), clone the `<link>` instead.
  3. Copy `document.documentElement.className` (the dark/light theme class) onto
     `pip.document.documentElement`.
  4. Set `pip.document.body.style.margin = "0"`.
  5. `pip.addEventListener("pagehide", () => setWin(null))`, then `setWin(pip)`.
- **`close()`:** `win?.close()`.

**`export function PipView({ frame, cells, heat, win, label })`:**
- Returns `createPortal(<div className="h-screen w-screen flex flex-col bg-background">…</div>, win.document.body)`.
- Inside: `<Brain3D frame={frame} cells={cells} heat={heat} hostWindow={win} />` filling the space, with
  a 3-line strip below it in the `data` font:
  - `label` (the model in use);
  - `{tok/s} TOK/S`, taken from the same field the Figures strip shows;
  - `{n} CLOUD LIVE`, from `frame.cloud?.live.length ?? 0`.

### B3. `ModelMap.tsx`: the button and the hand-off

1. `const pip = usePip();`
2. **Button:** next to the brain's frame, only when `pip.supported`, show a small button:
   - `Float` when `!pip.win`, calling `pip.open`;
   - `Bring back` when `pip.win` is set, calling `pip.close`.

   Style it like the existing Settings buttons and give it an `aria-label`.
3. **Render:** where `<Brain3D …/>` renders now (line ~184):
   - if `pip.win` is set, render the placeholder `Floating in its own window` with the Bring-back
     button instead (only one WebGL context at a time);
   - also render `{pip.win && <PipView … win={pip.win} label={<the same string as keyBlock>} />}`.
4. **No probe changes.** The Pusher subscription stays in the main page, so frames keep arriving while
   the tab is in the background.

### B4. Check

1. Run `pnpm typecheck`, `pnpm lint` and `pnpm build` in `brain/`. All must pass.
2. Run the brain site locally (`pnpm dev` in `brain/`) or use the Vercel preview of the PR. In
   **Chrome**, open `/brain/model` signed in, with the probe running.
3. **Pass:**
   - Float opens a small window with the brain moving and the 3 lines filled in.
   - Switch to another app **and** to another Chrome tab: the PiP brain keeps animating, and tok/s
     changes while max answers something.
   - Closing the PiP window brings the brain back on the page.
   - In Firefox, no Float button.
4. Commit `brain: float the brain in a picture-in-picture window (CORE-140)`, open the PR, and wait for
   the user's OK to merge.

**Critical files:**
- **New:** `brain/src/components/brain3d/PipBrain.tsx`
- **Edit:**
  - `brain/src/components/brain3d/Brain3D.tsx`
  - `brain/src/app/brain/model/ModelMap.tsx`

**Known limits:**
- desktop Chrome and Edge only;
- one PiP window at a time;
- it needs the Model tab to stay open (it can be in the background).
