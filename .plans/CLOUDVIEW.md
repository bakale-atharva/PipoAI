# CORE-137: Make cloud models visible in the dashboard (live cloud activity on the Model page)

## Context

The Model page (`/brain/model`) only shows the laptop's local llama-server.

Most real work runs on cloud models through the LiteLLM gateway (`:4000`):
- max talks on `gateway/nemotron` by default.
- Scheduled jobs overflow to `sched-cloud`.
- Hermes and browser-use use `free` and `browser`.

None of this shows anywhere, so the page can look idle while max is busy.

**What the user wants:** "live activity" (their choice). The Model page should show:
- which cloud model is answering right now, and for whom (max, a scheduled job, Hermes…);
- how long each call has been running;
- errors and fallbacks;
- recent finished calls.

It sits next to the local model's view. A status list of all models (up/down, cooldowns) is **not** part of this.

## Approach (chosen)

```
LiteLLM :4000 ──callback──► ~/.pipoai-brain/gateway/activity.jsonl ──tail──► pipo_probe.py
  (pipo_activity.py: one line per call start/end,          (CloudTail, like RecallTail)
   no prompts, no replies)                                        │ adds "cloud" to each frame
                                                                  ▼
                                      Pusher private-pipo-model ─► Model page: "Cloud" section
```

- **Gateway:** a LiteLLM custom callback (`gateway/pipo_activity.py`) appends one JSON line when each
  call starts and when it ends. It writes no prompt, reply or key, and only the error *class* for failures.
- **Probe:** reads the new lines once a second while the Model page is open, using the same pattern as
  `RecallTail` (`apps/brain/agent/pipo_probe.py:1069`). It sends what's running now plus the last 8
  calls in the existing 1 Hz frame.
- **Page:** a new "Cloud" section on the Model page, styled like the Slots table.

Other ways considered and not chosen:
- **LiteLLM spend logs and its DB:** needs Postgres, and spend logs are disabled for privacy.
- **A proxy in front of :4000:** another process, and it would duplicate what the callback gets for free.

Each failed attempt shows as its own red row. A fallback therefore reads naturally, for example
`nemotron FAILED · RateLimit` followed by `sched-cloud OK`, with no fallback bookkeeping.

## First action on approval (user request, made while planning)

In Velo, create a sub-issue of CORE-122 set up the same way as CORE-137 and CORE-138:
- **title:** "Make the local model available to other devices"
- **team:** CORE, **project:** Agent Lifecycle, **state:** Todo, **assignee:** Atharva Bakale
- no description, no priority

## Ground rules (for the executor)

- Branch `feat/cloud-activity`. Commit messages end with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Step 0:** copy this plan to `.plans/CLOUDVIEW.md` and commit it.
- **Privacy:** never write messages, prompts, replies, API keys, full api_base URLs or exception
  *messages* to the file. Use only the exception class name and the HTTP status.
- The callback must never break or slow a request:
  - wrap everything in `try/except: pass`;
  - do no network I/O;
  - write one short line per event.
- Don't touch other gateway routes, Pipopiler, max's model settings or the Discord gate.
- `brain/`: Next 16.5. Read `brain/node_modules/next/dist/docs/` before changing pages. Run
  `pnpm typecheck` and `pnpm lint` (no `-s`).

## Phase 1: Gateway callback

### 1.1 Create `gateway/pipo_activity.py`

It subclasses `litellm.integrations.custom_logger.CustomLogger` and exports
`proxy_handler_instance = PipoActivity()`.

**Hooks:** `async_log_pre_api_call(model, messages, kwargs)` writes a start event.
`async_log_success_event` and `async_log_failure_event(kwargs, response_obj, start_time, end_time)`
write end events. All three are in `litellm/integrations/custom_logger.py`; check their signatures
in `gateway/.venv`.

**Line format** (JSON, one per line). Start:
`{"e":"start","id":<litellm_call_id>,"t":<epoch ms>,"group":<model_group>,"model":<deployment model>,"provider":<custom_llm_provider>,"local":<bool>,"ua":<user-agent ≤60 chars>}`

End adds:
- `"e":"end"`, `"ok":bool`, `"ms"` (total), `"ttft_ms"` (or null)
- `"in"`, `"out"` (prompt and completion tokens, or null)
- `"err"`: the error class plus the status, e.g. `"RateLimitError 429"`, or null

**Where the fields live:**
- For end events, read them from `kwargs["standard_logging_object"]` when it exists:
  `model_group`, `model`, `custom_llm_provider`, `api_base`, `response_time`, `completion_start_time`,
  `prompt_tokens`, `completion_tokens`, `error_information`.
- For start events, read `kwargs["litellm_params"]["metadata"]["model_group"]`,
  `kwargs["litellm_params"]["api_base"]` and
  `kwargs["litellm_params"]["proxy_server_request"]["headers"]["user-agent"]`.
- If a key is missing, do a one-off debug run that prints **key names only** (never values) to the
  gateway log. Adjust, then remove the debug code.

**Other rules:**
- `local` is true when api_base starts with `http://127.0.0.1` or `http://localhost`. That's the
  `sched` route through `local_gate.py`.
- File: `Path.home()/".pipoai-brain"/"gateway"/"activity.jsonl"`. Append under a `threading.Lock`.
  When the file passes 2 MB, `os.replace` it to `activity.jsonl.1` first.
- If start events never appear in 1.4, also implement the sync `log_pre_api_call`, and dedupe by `id`.

### 1.2 Load it

- `gateway/litellm.config.yaml`: under `litellm_settings:` add
  `callbacks: pipo_activity.proxy_handler_instance` with a comment.
- LiteLLM resolves the module next to the config **file it was started with**
  (`litellm/proxy/types_utils/utils.py:get_instance_fn`). That's `gateway/logs/litellm.runtime.yaml`.
- So in `gateway/prepare_config.py` `build_runtime_config`, after writing `dst`, copy
  `src.parent / "pipo_activity.py"` to `dst.parent / "pipo_activity.py"` with `shutil.copy2`.

### 1.3 Restart

```powershell
pwsh -File gateway\gateway.ps1 -Stop
pwsh -File gateway\gateway.ps1
```
The output must list the groups, and `gateway/logs/` must have no import error.

### 1.4 Check

1. Run `cd gateway; .\.venv\Scripts\python.exe test_sched_overflow.py -n 3; cd ..`.
2. **Pass:** `activity.jsonl` has 3 starts and 3 ends with matching ids, `local:true` on the one served
   locally, and sensible ms and tokens.
3. Run `Select-String -Path $HOME\.pipoai-brain\gateway\activity.jsonl -Pattern 'Count from'`.
   It must find **nothing**: no prompt text in the file.
4. Note the `ua` values seen. Also look at lines written while max answers a Discord message (ask the
   user to send one) and during a Hermes run, if one happens. These go in the "who" map in 2.1.

Commit: `gateway: record each model call (no content) for the Model page (CORE-137)`

## Phase 2: Probe

### 2.1 `apps/brain/agent/pipo_probe.py`: add `class CloudTail`

Put it next to `RecallTail`.

**Constants:**
- `ACTIVITY = Path.home()/".pipoai-brain"/"gateway"/"activity.jsonl"`
- `GATEWAY = ("127.0.0.1", 4000)`

**`start()`:**
- If the file exists, read its last 64 KB and drop the first, partial line.
- Replay those lines to rebuild the state, so a call already running when the page opens still shows.
- Then set the offset to the end of the file.

**`stop()`:** clears the state.

**`read()`:**
- Read the new lines since the offset. If the size is below the offset (rotated), start again at 0.
- A start line puts `live[id]`.
- An end line pops `live[id]` (merging its start fields) and adds the call to `recent`, a
  `deque(maxlen=8)`.
- Drop `live` entries older than 15 min.
- Ignore malformed lines.

**`snapshot()`** returns:
```
{"up": bool,
 "live":   [{"group","model","provider","local","who","since"}],                       ≤6, newest first
 "recent": [{"group","model","provider","local","who","t","ok","ms","ttft_ms","out","err"}]}  newest first
```
- `up` comes from a TCP connect to :4000 with a 0.3 s timeout, cached for 10 s.
- `model` is shortened to its last path segment, at most 48 chars.
- `who`: first match the `ua` against a small map from 1.4 (for example `openclaw` → `max`, `hermes`
  → `Hermes`). Otherwise use the group: `sched`/`sched-cloud` → `Scheduled job`, `free`/`browser` →
  `Hermes / browser`, `nemotron` → `max`, anything else → the group name.
- `ua` itself is never sent.

### 2.2 Wire it into `run_daemon`

- Create `cloud = CloudTail()`.
- When `watching` turns on or off, call `cloud.start()` or `cloud.stop()`, next to
  `probe.start` / `probe.stop`.
- Before `pusher.trigger(CHANNEL, ...)`:
  ```python
  try: cloud.read(); f["cloud"] = cloud.snapshot()
  except Exception as e: log(f"cloud: {e!r}")
  f = fit(f)
  ```
  The `fit` call is needed because `frame()` can return early without calling `fit`.
- Also add `cloud` to the `--json` path, so it can be tested without Pusher.
- In `fit()`: first trim `f["cloud"]["recent"]` down to 3, before the existing trace trimming.
- Docstring: add one line saying the Model frame now carries the gateway's cloud calls (CORE-137).

### 2.3 Check

1. Run `& <probe python> apps\brain\agent\pipo_probe.py --json` while `test_sched_overflow.py` runs.
   Find the probe's python in `pipo-probe.ps1`; it's `%APPDATA%\uv\tools\graphifyy\Scripts\python.exe`.
2. **Pass:** `cloud.live` or `cloud.recent` has the calls, and the whole JSON is under 9000 bytes.
3. Restart the probe: `pwsh -File apps\brain\agent\pipo-probe.ps1 -Stop`, then start it again the same
   way without `-Stop`.

Commit: `brain agent: cloud calls in the Model frame (CORE-137)`

## Phase 3: Model page

### 3.1 `brain/src/lib/types.ts`

Add `CloudCall`, `CloudInfo` and `ProbeFrame.cloud?: CloudInfo`, matching 2.1.

### 3.2 `brain/src/app/brain/model/ModelMap.tsx`

**New `Cloud` section** (`<Cloud f={frame} now={now} />`), rendered between `<Figures>` and `<Slots>`.
It copies the Slots markup: `signal-label` heading, `border-rule` rows, the `data` font, `SignalFlash`.
- **Heading:** `Cloud / gateway`. When `cloud.up` is false, the heading reads
  `GATEWAY NOT RUNNING`, with a muted line "gateway.ps1 starts it".
- **Live rows:**
  - a pulsing dot (`animate-pulse`, `--holo-1`)
  - the model name, plus a provider badge (NVIDIA / GROQ / GEMINI / FREELLM / LOCAL · SLOT 1)
  - who, in muted text
  - the group
  - elapsed time ticking from `since` (`12 S`)
- **No live calls:** a single muted row, "Nothing running on the cloud right now."
- **Recent rows** (label `Recent`):
  `OK` or `FAILED` · model · who · `3.2 S` · `412 TOK` · `2M AGO`.
  - A failed row uses `text-destructive` and shows `err`.
  - A row with `local` true shows the LOCAL badge.
- If `frame.cloud` is missing (an older probe), render nothing.

**Other changes:**
- In `Figures`, add a cell: label `Cloud`, value = live count, sub = `<ok>/<recent> OK RECENTLY`.
- In the header, when no local model is loaded but cloud calls are live, `keyBlock` shows `Cloud`
  instead of `Off`, and `meta` reads `NO LOCAL MODEL · CLOUD ANSWERING`.
- Copy `ago()` from Settings, or reuse it from `@/lib/format` if one exists there.
- Accessibility: `role="table"`, `role="row"` and `role="cell"`, as in the Settings tables. Badges are
  text, not colour only.

### 3.3 Check

Run `cd brain; pnpm typecheck; pnpm lint; pnpm build; cd ..`. All three must pass.

Commit: `brain: Model page shows live cloud calls (CORE-137)`

## Phase 4: Verify, ship, tracker

1. **End to end.**
   - Push the branch, open a PR, and wait for the Vercel preview. Merge only with the user's OK, or if
     they have already said to deploy.
   - Open `/brain/model` signed in.
   - Run `test_sched_overflow.py -n 3`. **Pass:** live rows appear within about 2 s, then move to
     Recent with OK and their times. One row has the LOCAL badge.
   - Ask the user to message max on Discord. **Pass:** a `nemotron` row with who = max.
2. **Failure path.** Temporarily make one deployment fail by running a request at a group whose key is
   unset, or stop the gateway. **Pass:** a red FAILED row, or `GATEWAY NOT RUNNING`.
3. **Privacy check.** Run the `Select-String` from 1.4 again on the file and on a `--json` frame: no
   prompt text.
4. **Regression.**
   - The Model page brain view and Slots still work.
   - The Memory, Scheduled and Settings pages still work.
   - Gateway latency isn't noticeably changed: compare `test_sched_overflow` times before and after.
5. **Docs.** Add a short "Cloud activity" note to `gateway/` (top comment of `pipo_activity.py`) and one
   line to `agents/openclaw/README.md` under Scheduled jobs. Update PROGRESS.md.
6. **Velo.** Ask the user, then comment on CORE-137 and move it to Done.

## Critical files

- **New:** `gateway/pipo_activity.py`
- **Edit:**
  - `gateway/litellm.config.yaml` (litellm_settings.callbacks)
  - `gateway/prepare_config.py` (copy the module next to the runtime config)
  - `apps/brain/agent/pipo_probe.py` (CloudTail, run_daemon, fit, --json)
  - `brain/src/lib/types.ts`
  - `brain/src/app/brain/model/ModelMap.tsx`
- **Reuse:**
  - `RecallTail` (`pipo_probe.py:1069`) for tailing
  - `fit()` / `FRAME_MAX` (`pipo_probe.py:799`)
  - the Slots table and `Figures` (`ModelMap.tsx`)
  - `SignalFlash`, `FigureStrip`
  - the `Settings.tsx` result-line style

## Known limits (tell the user)

- **Only while the page is open.** Activity shows only while the Model page is open, because the probe
  publishes frames only to viewers. When the page opens, calls from the last 64 KB of the log are
  replayed.
- **"Who" is a best guess.** It comes from the user-agent and the model group. A caller that sends a
  generic user-agent shows its group name.
- **Calls that bypass the gateway.** Calls that go straight to the local llama-server (max's `llamacpp/*`
  models) don't pass through the gateway. They already show in Slots.
