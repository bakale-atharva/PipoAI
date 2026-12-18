# CORE-123 / 124 / 129: Scheduled tasks in parallel, with fallback, and a Scheduled page

Status: built 2026-12-18 on branch feat/scheduled-tasks. Changes from this plan made while building:
- The gate also refuses prompts estimated over 12k tokens (`--max-prompt-tokens`), and drops a local
  attempt that sends nothing for 100 s. A full OpenClaw prompt (~18k tokens with tool schemas)
  took minutes to prefill locally, so OpenClaw jobs normally run on the cloud model.
- The `sched` route has `model_info.cooldown_time: 0`.
- `gateway.ps1` starts the gate with `cmd /c` and unquoted paths.
- `create` passes `--agent max`.
- `setModel` to a local model uses `--clear-fallbacks`.
- OpenClaw ops report plain result text.

## Context

Scheduled jobs (OpenClaw cron jobs for agent `max`, plus two Windows Scheduled Tasks) can't run at the
same time today. OpenClaw itself already runs isolated cron jobs in parallel (its `cron` lane). The
bottleneck is the laptop's model server, Pipopiler's llama-server router on `:8080`:
- `--models-max 1`: one model in memory.
- The fast model `qwen3.5-4b` has 2 slots sharing one 64k KV pool. Slot 0 is max's; slot 1 is Hermes
  and brain builds.
- The code and hard models have 1 slot each.

Anything sent to a local model waits in line there. Anything sent to the LiteLLM gateway (`:4000`, cloud
models) already runs in parallel.

What the user decided (do not change these):
1. **Local first, cloud when busy.** A scheduled job uses local Qwen if a local slot is free right now;
   otherwise it goes to a cloud model at once instead of waiting. The same path is the CORE-124 fallback:
   local down, local erroring or local too small for the prompt all send the job to the cloud.
2. **Drag-and-drop order decides who gets the local slot** when several jobs fire together.
3. **A model dropdown per job**, listing the models available in OpenClaw's config. When the user adds a
   model to the config, it appears in the dropdown automatically.
4. **The page shows OpenClaw jobs and the two Windows tasks** ("PipoAI brain-update", "PipoAI Hermes
   learn-nightly").
5. **Offline:** when the laptop is off, the page shows the last known state with an "offline since…" badge.
   Edits are queued and applied when the laptop is back.
6. **Live:** while the page is open, changes made anywhere (in the page, by max in Discord, or with the
   CLI) show within about 10 s.

## How it works (read this before writing code)

```
 Vercel: brain (Next.js 16)                          Laptop
 ┌──────────────────────────────┐                    ┌────────────────────────────────────────────┐
 │ /brain/scheduled page        │◄── Pusher ─────────│ pipo_probe.py ──► sched_sync.py (NEW)      │
 │  (live snapshot + results)   │  private-pipo-sched│   • snapshot: `openclaw automations list`  │
 │                              │                    │     + sched_win.ps1 list + model list      │
 │ POST /api/schedules  (owner) │  queue an op       │   • POST /api/schedules/sync (HMAC "sched.")│
 │ GET  /api/schedules  (owner) │  last state        │     sends snapshot + results,              │
 │ POST /api/schedules/sync     │◄── laptop polls ───│     gets pending ops, runs them one by one │
 │  (HMAC, laptop only)         │                    │                                            │
 │ Blob: sched-snapshot.json,   │                    │ OpenClaw cron job, model "gateway/sched"   │
 │   sched-ops.json,            │                    │   └► LiteLLM :4000 group "sched"           │
 │   sched-results.json         │                    │        └► local_gate.py :8083 (NEW)        │
 └──────────────────────────────┘                    │             slot 1 free & fast model       │
                                                     │             loaded? ─yes─► llama-server     │
                                                     │                   :8080, id_slot 1         │
                                                     │             no ─► HTTP 429 at once         │
                                                     │        429/503/context error ─► fallback   │
                                                     │          group "sched-cloud" (Nemotron …)  │
                                                     │   gateway itself down ─► job's OpenClaw    │
                                                     │     fallback llamacpp/qwen3.5-4b           │
                                                     └────────────────────────────────────────────┘
```

**Priority.** OpenClaw accepts 6-field cron expressions, with seconds first. A job at drag rank `r`
(0 = top) is stored as `"<min(r*10, 50)> <the 5-field expression the user typed>"` with `--exact`.
When jobs share a minute, the top one fires at :00 and takes the local slot. The next fires at :10, gets
429 from the gate, and goes to the cloud. The 5-field "base" expression is kept on the laptop in
`~/.pipoai-brain/sched/meta.json`.

**Scope of priority:**
- Applies only to OpenClaw `cron` jobs.
- `every` jobs and memory-core's managed job are listed but are not re-timed.
- Windows tasks never use the gateway. They are shown and controlled (enable, disable, run now, edit
  times), but take no part in routing or priority.

**Nothing is changed automatically on deploy.** Existing jobs keep their model and exact cron expression
until the user changes them on the page. Only a `reorder` or `setCron` op rewrites a job's schedule.

## Ground rules for the executor

- Work on a new branch: `git switch -c feat/scheduled-tasks`. Commit at the end of each phase with the
  message given. End every commit message with the line
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Windows + PowerShell 7 (`pwsh`). Repo root is `D:\PipoAI`. Run commands from the repo root unless a
  step says otherwise.
- **Never** pass text from the website through a shell:
  - Python calls OpenClaw as `[node.exe, openclaw.mjs, ...args]`, never `openclaw.ps1`, `openclaw.cmd`,
    `cmd /c` or `pwsh -Command`.
  - Windows tasks go only through `sched_win.ps1`, whose parameters use `ValidateSet` or are checked with
    a regex.
- Do **not** touch:
  - `Pipopiler\scripts\config.ps1` (slot counts and context sizes)
  - max's `llamacpp/qwen3.5-4b` params (`id_slot: 0`)
  - the Discord @mention gate
  - `agents.defaults.model`
  - any existing route's behaviour
- Never log or print secrets (`BRAIN_INGEST_SECRET`, `GATEWAY_MASTER_KEY`, `PUSHER_*`).
- `brain\AGENTS.md`: this Next.js (16.5) has breaking changes. Before writing route handlers or pages,
  read `brain\node_modules\next\dist\docs\` (start at `index.md`, then the route handler and app router
  pages). Copy the patterns in `brain\src\app\api\control\route.ts` and
  `brain\src\app\brain\settings\*`, which already work.
- If a CLI flag in this plan is rejected, run `<command> --help`, use the documented spelling, and note
  the change in the phase's commit message. OpenClaw docs are at
  `D:\pnpm-global\v11\6b40-18edc7e0918d1cac-0\node_modules\.pnpm\openclaw@2026.12.1_@opentel_74159585ae6e35b4aec7a257bc83fb0b\node_modules\openclaw\docs\cli\cron.md`.
- After each "Check" below, stop if the result differs, and fix it before moving on.

---

## Phase 1: Local gate and gateway groups (parallelism + CORE-124 fallback)

### 1.1 Create `gateway\local_gate.py` (standard library only)

```python
"""local_gate: LiteLLM's "sched" model -> Pipopiler's fast model on slot 1, or HTTP 429 at once.

Scheduled OpenClaw jobs use the gateway model "sched" (gateway/litellm.config.yaml). Its only deployment
points here (127.0.0.1:8083). For each chat request this gate checks llama-server (:8080):
  * the fast model qwen3.5-4b must already be loaded (never force a model swap under max), and
  * slot 1 must be idle, and no other scheduled request may be in flight through this gate.
If so, it forwards the request with id_slot=1 (Hermes/brain slot; max keeps slot 0 and its cache) and
streams the reply back. Otherwise it answers 429 immediately, and LiteLLM falls back to "sched-cloud".
Router down -> 503; prompt too big for the local context -> 503; both fall back too (CORE-124).
Loopback only. Usage: python local_gate.py [--port 8083] [--router-port 8080]
"""
import argparse
import http.client
import json
import sys
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MODEL = "qwen3.5-4b"
SLOT = 1
ROUTER = ["127.0.0.1", 8080]
LOG = Path(__file__).resolve().parent / "logs" / "local-gate.log"
_inflight = threading.Lock()


def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def router_json(path, timeout=2):
    with urllib.request.urlopen(f"http://{ROUTER[0]}:{ROUTER[1]}{path}", timeout=timeout) as r:
        return json.loads(r.read())


def refuse_reason():
    """(status, reason) when the local model can't take a job right now, else None."""
    try:
        data = router_json("/models").get("data", [])
    except (OSError, ValueError) as e:
        return 503, f"router unreachable: {e}"
    loaded = next((m.get("id") for m in data if (m.get("status") or {}).get("value") == "loaded"), None)
    if loaded != MODEL:
        return 429, f"loaded model is {loaded!r}, not {MODEL}"
    try:
        slots = router_json(f"/slots?model={MODEL}")
    except (OSError, ValueError) as e:
        return 503, f"slots unreadable: {e}"
    slot = next((s for s in slots if s.get("id") == SLOT), None)
    if slot is None:
        return 503, f"slot {SLOT} missing"
    if slot.get("is_processing"):
        return 429, f"slot {SLOT} busy"
    return None


class Gate(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _refuse(self, code, why):
        log(f"{code} {why}")
        kind = "rate_limit_error" if code == 429 else "service_unavailable"
        self._reply(code, {"error": {"message": f"local busy: {why}", "type": kind}})

    def do_GET(self):
        if self.path.rstrip("/") in ("/health", "/v1/models"):
            why = refuse_reason()
            return self._reply(200, {"object": "list", "data": [{"id": MODEL, "object": "model"}],
                                     "busy": why[1] if why else None})
        self._reply(404, {"error": {"message": "not found"}})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._reply(404, {"error": {"message": "only /v1/chat/completions"}})
        if not _inflight.acquire(blocking=False):
            return self._refuse(429, "another scheduled job holds the local slot")
        try:
            why = refuse_reason()
            if why:
                return self._refuse(*why)
            try:
                req = json.loads(body)
            except ValueError:
                return self._reply(400, {"error": {"message": "bad json"}})
            req["model"] = MODEL
            req["id_slot"] = SLOT
            req.setdefault("chat_template_kwargs", {})["enable_thinking"] = False
            self._forward(json.dumps(req).encode(), bool(req.get("stream")))
        finally:
            _inflight.release()

    def _forward(self, body, stream):
        t0 = time.time()
        headers = {"Content-Type": "application/json"}
        if self.headers.get("Authorization"):
            headers["Authorization"] = self.headers["Authorization"]
        conn = http.client.HTTPConnection(ROUTER[0], ROUTER[1], timeout=3600)
        sent = False
        try:
            conn.request("POST", "/v1/chat/completions", body=body, headers=headers)
            resp = conn.getresponse()
            if resp.status != 200:
                data = resp.read()
                text = data.decode("utf-8", "replace")
                if "context" in text.lower() and resp.status in (400, 413, 500):
                    return self._refuse(503, f"prompt too big for the local context ({resp.status})")
                log(f"upstream {resp.status}: {text[:200]}")
                return self._refuse(503, f"local error {resp.status}")
            self.send_response(200)
            self.send_header("Content-Type", resp.getheader("Content-Type", "application/json"))
            if stream:
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                sent = True
                while True:
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            else:
                data = resp.read()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                sent = True
                self.wfile.write(data)
            log(f"200 local slot {SLOT} stream={stream} {time.time() - t0:.1f}s")
        except OSError as e:
            log(f"upstream error {e}")
            if not sent:
                try:
                    self._refuse(503, f"router unreachable: {e}")
                except OSError:
                    pass
        finally:
            conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8083)
    ap.add_argument("--router-port", type=int, default=8080)   # tests: a closed port = "local down"
    a = ap.parse_args()
    ROUTER[1] = a.router_port
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Gate)   # loopback only
    log(f"local gate on 127.0.0.1:{a.port} -> 127.0.0.1:{a.router_port} ({MODEL}, slot {SLOT})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

### 1.2 Add the groups to `gateway\litellm.config.yaml`

Insert this block **after** the `nemotron` group, before `router_settings:`:

```yaml
  # --- Scheduled OpenClaw jobs (CORE-123/124). OpenClaw job model: gateway/sched.
  # "sched" = the local fast model through gateway/local_gate.py, which answers 429 at once when
  # slot 1 is busy (or 503 when Pipopiler is down / the prompt is too big). router_settings.fallbacks
  # then sends the job to "sched-cloud", so scheduled jobs run in parallel instead of queueing.
  - model_name: sched
    litellm_params:
      model: openai/qwen3.5-4b
      api_base: http://127.0.0.1:8083/v1
      api_key: pipopiler-local
      max_parallel_requests: 1
      timeout: 900

  - model_name: sched-cloud
    litellm_params:
      model: nvidia_nim/nvidia/nemotron-3.5-lightning-30b-a3b
      api_key: os.environ/NVIDIA_API_KEY
      api_base: https://integrate.api.nvidia.com/v1
      extra_body: { chat_template_kwargs: { enable_thinking: false } }
      rpm: 30
      order: 1

  - model_name: sched-cloud
    litellm_params:
      model: groq/llama-3.3-70b-versatile
      api_key: os.environ/GROQ_API_KEY
      rpm: 25
      order: 2

  - model_name: sched-cloud
    litellm_params:
      model: gemini/gemini-2.5-flash
      api_key: os.environ/GEMINI_API_KEY
      rpm: 15
      order: 2

  - model_name: sched-cloud
    litellm_params:
      model: openai/auto
      api_base: os.environ/FREELLM_API_URL
      api_key: os.environ/FREELLM_API_KEY
      rpm: 30
      order: 3
```

In `router_settings:` add these two keys (keep the existing ones):

```yaml
  fallbacks: [{"sched": ["sched-cloud"]}]
  context_window_fallbacks: [{"sched": ["sched-cloud"]}]
```

`prepare_config.py` needs no change: the `sched` deployment has no `os.environ/` reference, so it is
always kept. Cloud deployments whose key is missing are dropped as before.

### 1.3 Start and stop the gate with the gateway: `gateway\gateway.ps1`

1. Add these variables after `$base = ...` (line 12):
   ```powershell
   $gatePort = 8083
   $gateLog  = Join-Path $logsDir 'local-gate.out.log'
   ```
2. Inside `Stop-Gateway`, before `Remove-Item $pidFile -EA 0`, stop the gate by its port:
   ```powershell
   $gate = Get-NetTCPConnection -LocalAddress $gwHost -LocalPort $gatePort -State Listen -EA 0 | Select-Object -ExpandProperty OwningProcess -Unique
   foreach ($id in @($gate)) { if ($id) { Stop-Process -Id $id -Force -EA 0; Write-Host "gateway: stopped local gate $id" } }
   ```
3. Immediately **before** the `# Already healthy?` block (so the gate starts even when LiteLLM is already
   up), add:
   ```powershell
   # Local gate for the "sched" group (local_gate.py): stdlib-only, loopback, hidden.
   $venvPyGate = Join-Path $gwDir '.venv\Scripts\python.exe'
   if (-not (Get-NetTCPConnection -LocalAddress $gwHost -LocalPort $gatePort -State Listen -EA 0) -and (Test-Path $venvPyGate)) {
       Start-Process -FilePath $venvPyGate -ArgumentList @((Join-Path $gwDir 'local_gate.py'), '--port', "$gatePort") `
           -WorkingDirectory $gwDir -WindowStyle Hidden -RedirectStandardOutput $gateLog -RedirectStandardError "$gateLog.err" | Out-Null
       Write-Host "gateway: local gate starting on ${gwHost}:${gatePort}"
   }
   ```
4. Update the usage comment at the top of the file: `# Also starts gateway/local_gate.py on :8083 for the "sched" model group.`

### 1.4 Create the overflow test `gateway\test_sched_overflow.py`

```python
"""Fire N scheduled-style requests at once at gateway model "sched"; print where each one ran.
Usage: .venv\\Scripts\\python.exe test_sched_overflow.py [-n 3]
Expect: at most 1 answered by qwen3.5-4b (local), the rest by a cloud model, all within ~10 s first byte."""
import argparse, json, os, threading, time, urllib.request
from pathlib import Path

KEY = os.environ.get("GATEWAY_MASTER_KEY") or (Path.home() / ".pipoai-brain" / "gateway.key").read_text().strip()

def one(i, out):
    body = json.dumps({"model": "sched", "stream": False, "max_tokens": 200,
                       "messages": [{"role": "user", "content": "Count from 1 to 60, comma separated."}]}).encode()
    req = urllib.request.Request("http://127.0.0.1:4000/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            j = json.loads(r.read())
            out[i] = (j.get("model"), r.headers.get("x-litellm-model-group"), f"{time.time() - t0:.1f}s")
    except Exception as e:
        out[i] = ("ERROR", str(e)[:200], f"{time.time() - t0:.1f}s")

ap = argparse.ArgumentParser(); ap.add_argument("-n", type=int, default=3); a = ap.parse_args()
out = [None] * a.n
ts = [threading.Thread(target=one, args=(i, out)) for i in range(a.n)]
[t.start() for t in ts]; [t.join() for t in ts]
for i, o in enumerate(out):
    print(i, *o)
```

### 1.5 Check Phase 1

```powershell
pwsh -File gateway\gateway.ps1 -Stop
pwsh -File gateway\gateway.ps1
```
1. The output lists groups including `sched, sched-cloud`. `Invoke-RestMethod http://127.0.0.1:8083/health`
   returns `busy` as null, or a reason.
2. Make sure Pipopiler is running with the fast model loaded (`pwsh -File scripts\start-pipopiler.ps1`
   if not). Then:
   ```powershell
   cd gateway; .\.venv\Scripts\python.exe test_sched_overflow.py -n 3; cd ..
   ```
   **Pass:** exactly one line shows model `qwen3.5-4b`, the other two show a cloud model, and none show
   `ERROR`. `gateway\logs\local-gate.log` shows one `200 local` and at least one `429`.
3. **Local-down test:**
   - Stop the gate: `Get-NetTCPConnection -LocalPort 8083 -State Listen | % { Stop-Process -Id $_.OwningProcess -Force }`.
   - Start it pointed at a closed port:
     `Start-Process gateway\.venv\Scripts\python.exe -ArgumentList 'gateway\local_gate.py','--router-port','9' -WindowStyle Hidden`.
   - Rerun the test. **Pass:** all three answered by cloud models.
   - Then stop that gate and run `pwsh -File gateway\gateway.ps1` again to restore the normal one.
4. **If step 2 shows overflow slower than ~10 s to the first byte:** LiteLLM is retrying the 429 before
   falling back. Add the following under `router_settings:` and repeat step 2:
   `model_group_retry_policy: {"sched": {"RateLimitErrorRetries": 0, "InternalServerErrorRetries": 0}}`
5. **If step 2 shows a 429 error instead of a cloud answer** (fallback not taken), check that `fallbacks`
   is under `router_settings` in `gateway\logs\litellm.runtime.yaml`. If it is, move it to
   `litellm_settings:` as `fallbacks: [{"sched": ["sched-cloud"]}]` and repeat.

Commit: `gateway: "sched" model group, local first with cloud overflow (CORE-123, CORE-124)`

---

## Phase 2: OpenClaw knows the `gateway/sched` model

### 2.1 Edit `agents\openclaw\config\llamacpp.patch.json5`

1. In `models.providers.gateway.models`, append after the `freellm` entry:
   ```json5
          // Scheduled jobs (CORE-123): local Qwen on slot 1 when it's free, otherwise a cloud model at
          // once (gateway/local_gate.py + litellm "sched" -> "sched-cloud"). The budget is the cloud
          // one; a prompt too big for the local slot falls back to the cloud automatically.
          {
            id: "sched",
            name: "Scheduled: local Qwen if free, else cloud (gateway)",
            reasoning: false,
            input: ["text"],
            cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
            compat: { supportsTools: true },
            contextWindow: 131072,
            contextTokens: 100000,
            maxTokens: 8192,
          },
   ```
2. In `agents.defaults.models`, after `"gateway/freellm": {...}`, add:
   ```json5
        "gateway/sched": {
          alias: "sched",
          agentRuntime: { id: "openclaw" },
        },
   ```

### 2.2 Apply and check

```powershell
pwsh -File agents\openclaw\scripts\openclaw-apply.ps1
openclaw gateway restart
```
(If `openclaw gateway restart` is not a command, use `openclaw gateway stop --force` then
`openclaw gateway start`, as `pipo_probe.py` `control_table()` does.)

Check:
1. Create a throwaway job:
   ```powershell
   openclaw automations add --cron "0 4 1 1 *" --name "sched-test-1" --message "Reply with the single word pong." --session isolated --model gateway/sched --fallbacks llamacpp/qwen3.5-4b --no-deliver --json
   ```
   Note the `id`.
2. Run `openclaw automations run <id> --wait`. **Pass:** it ends ok, and `gateway\logs\local-gate.log`
   has a new `200 local` line.
3. Delete the job: `openclaw automations rm <id>` (add `--yes` if it asks).

Commit: `openclaw: gateway/sched model for scheduled jobs`

---

## Phase 3: Laptop side: Windows-task helper, sync module, probe wiring

### 3.1 Create `apps\brain\agent\sched_win.ps1`

```powershell
# Windows Scheduled Tasks for the /brain/scheduled page (sched_sync.py). Only these two tasks, only
# these actions; times are checked before use. Output of -Action list is JSON.
param(
    [Parameter(Mandatory)][ValidateSet('list', 'enable', 'disable', 'run', 'settimes')][string]$Action,
    [ValidateSet('PipoAI brain-update', 'PipoAI Hermes learn-nightly')][string]$Task,
    [string]$Times = ''
)
$ErrorActionPreference = 'Stop'
$names = 'PipoAI brain-update', 'PipoAI Hermes learn-nightly'
function ms($d) { if (-not $d -or $d.Year -lt 2000) { $null } else { ([DateTimeOffset]$d).ToUnixTimeMilliseconds() } }
if ($Action -ne 'list' -and -not $Task) { throw '-Task is required' }
switch ($Action) {
    'list' {
        $out = foreach ($n in $names) {
            $t = Get-ScheduledTask -TaskName $n -EA SilentlyContinue
            if (-not $t) { continue }
            $i = $t | Get-ScheduledTaskInfo
            [pscustomobject]@{
                name       = $n
                enabled    = ($t.State -ne 'Disabled')
                running    = ($t.State -eq 'Running')
                times      = @($t.Triggers | Where-Object StartBoundary | ForEach-Object { ([datetime]$_.StartBoundary).ToString('HH:mm') })
                nextRun    = ms $i.NextRunTime
                lastRun    = ms $i.LastRunTime
                lastResult = $i.LastTaskResult
            }
        }
        ConvertTo-Json -InputObject @($out) -Depth 4 -Compress
    }
    'enable'  { Enable-ScheduledTask -TaskName $Task | Out-Null; 'ok' }
    'disable' { Disable-ScheduledTask -TaskName $Task | Out-Null; 'ok' }
    'run'     { Start-ScheduledTask -TaskName $Task; 'ok' }
    'settimes' {
        if ($Times -notmatch '^([01]\d|2[0-3]):[0-5]\d(,([01]\d|2[0-3]):[0-5]\d){0,7}$') { throw 'times must be HH:MM, comma separated, 1-8 of them' }
        $trig = $Times.Split(',') | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
        Set-ScheduledTask -TaskName $Task -Trigger $trig | Out-Null; 'ok'
    }
}
```

Check: `pwsh -NoProfile -File apps\brain\agent\sched_win.ps1 -Action list` prints a JSON array with
both tasks, `times` as `["07:00","11:00",...]`, and numeric `nextRun`.

### 3.2 Create `apps\brain\agent\sched_sync.py`

The full module is below. Keep the constants and function names: later steps and the TS types refer
to them.

```python
"""Scheduled tasks for the /brain/scheduled page (Velo CORE-123/124/129). Imported by pipo_probe.py.

Sync: POST BRAIN_URL/api/schedules/sync, signed like api/control (HMAC-SHA256 with BRAIN_INGEST_SECRET over
"sched.{ts}.{body}"). The body carries a snapshot (when it changed, or as a heartbeat) and the results of
ops run since the last sync; the reply is every op still pending (edits made on the page, kept in the
website's store while the laptop was off). Every 3 s while the page is open (Pusher channel
private-pipo-sched has subscribers), every 5 min otherwise. Snapshots and results also go out on Pusher
while the page is open.

Ops run one at a time in a worker thread. Nothing from the website reaches a shell: OpenClaw runs as
[node.exe, openclaw.mjs, ...argv] and Windows tasks only through sched_win.ps1.

Priority: OpenClaw cron jobs in the page's order get seconds offsets (rank 0 -> :00, 1 -> :10 ... max :50)
so the top job reaches the local slot first (gateway/local_gate.py). The 5-field expression the user
typed is kept in ~/.pipoai-brain/sched/meta.json. Test: python sched_sync.py --snapshot | --once
"""
import argparse
import fnmatch
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

CHANNEL = "private-pipo-sched"
STATE = Path.home() / ".pipoai-brain" / "sched"
META = STATE / "meta.json"
WIN_PS1 = Path(__file__).with_name("sched_win.ps1")
OPENCLAW_JSON = Path.home() / ".openclaw" / "openclaw.json"
ROUTER = "http://127.0.0.1:8080"
LOCAL_MODEL, LOCAL_SLOT = "qwen3.5-4b", 1
AUTO = "gateway/sched"
LOCAL_FALLBACK = "llamacpp/qwen3.5-4b"
WIN_TASKS = ("PipoAI brain-update", "PipoAI Hermes learn-nightly")
SYNC_LIVE_S, SYNC_IDLE_S = 3, 300
SNAP_LIVE_S = 10
UPLOAD_LIVE_MIN_S, HEARTBEAT_S = 60, 1800
RUN_TTL_S = 300
OFFSET_STEP_S, OFFSET_MAX_S = 10, 50
PUSHER_MAX = 9500
CRON5 = re.compile(r"^[0-9*,/-]+( [0-9*,/-]+){4}$")
TZ = re.compile(r"^[A-Za-z]+(/[A-Za-z0-9_+-]+){0,2}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
NO_WINDOW = 0x08000000


LOGGER = None   # pipo_probe.py sets this to its log(); never import pipo_probe from here


def _log(msg):
    if LOGGER:
        LOGGER(f"sched: {msg}")
    else:
        print(f"sched: {msg}", flush=True)


def _tail(text, n=3):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return [re.sub(r"(?i)(token|secret|key|password)\S*\s*[:=]\s*\S+", r"\1=***", ln)[:200] for ln in lines[-n:]]


# ---------------------------------------------------------------- OpenClaw and Windows calls
def openclaw_cmd():
    """[node.exe, openclaw.mjs] read from pnpm's openclaw.ps1 shim, so no shell is ever involved."""
    shim = Path(os.environ.get("LOCALAPPDATA", "")) / "pnpm" / "bin" / "openclaw.ps1"
    m = re.search(r'"([^"]+openclaw\.mjs)"', shim.read_text(encoding="utf-8"))
    if not m:
        raise RuntimeError(f"openclaw.mjs not found in {shim}")
    node = shim.with_name("node.exe")
    node = str(node) if node.exists() else shutil.which("node")
    if not node:
        raise RuntimeError("node.exe not found")
    return [node, m.group(1)]


_OC = None


def oc(*args, timeout=120):
    global _OC
    _OC = _OC or openclaw_cmd()
    p = subprocess.run([*_OC, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("; ".join(_tail(p.stdout + "\n" + p.stderr)) or f"exit {p.returncode}")
    return p.stdout


def oc_json(*args):
    out = oc(*args)
    return json.loads(out[out.find("{"):] if "{" in out else out)   # skip any banner line


def win(*args, timeout=60):
    p = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(WIN_PS1), *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("; ".join(_tail(p.stdout + "\n" + p.stderr)) or f"exit {p.returncode}")
    return p.stdout


def router_json(path):
    with urllib.request.urlopen(ROUTER + path, timeout=2) as r:
        return json.loads(r.read())


# ---------------------------------------------------------------- meta (order + typed expressions)
def load_meta():
    try:
        m = json.loads(META.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        m = {}
    m.setdefault("order", [])
    m.setdefault("base", {})   # key -> {"expr": 5-field, "tz": str|None, "compiled": what OpenClaw holds}
    return m


def save_meta(m):
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = META.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, indent=1), encoding="utf-8")
    os.replace(tmp, META)


# ---------------------------------------------------------------- snapshot
def model_list():
    cfg = json.loads(OPENCLAW_JSON.read_text(encoding="utf-8"))
    allow = (((cfg.get("agents") or {}).get("defaults") or {}).get("modelPolicy") or {}).get("allow") or ["gateway/*", "llamacpp/*"]
    out = [{"ref": AUTO, "label": "Auto: local Qwen if free, else cloud", "local": False}]
    for prov, p in (((cfg.get("models") or {}).get("providers")) or {}).items():
        for m in (p or {}).get("models") or []:
            ref = f"{prov}/{m.get('id')}"
            if ref == AUTO or not any(fnmatch.fnmatch(ref, pat) for pat in allow):
                continue
            out.append({"ref": ref, "label": m.get("name") or ref, "local": prov == "llamacpp"})
    return out


def local_state():
    try:
        data = router_json("/models").get("data", [])
        loaded = next((m.get("id") for m in data if (m.get("status") or {}).get("value") == "loaded"), None)
        busy = None
        if loaded == LOCAL_MODEL:
            s = next((s for s in router_json(f"/slots?model={LOCAL_MODEL}") if s.get("id") == LOCAL_SLOT), None)
            busy = bool(s and s.get("is_processing"))
        return {"loaded": loaded, "slotBusy": busy}
    except Exception:
        return {"loaded": None, "slotBusy": None}


def openclaw_jobs(meta):
    data = oc_json("automations", "list", "--all", "--json")
    jobs = []
    for j in data.get("jobs", []):
        key = "oc:" + str(j.get("id"))
        s = j.get("schedule") or {}
        st = j.get("state") or {}
        p = j.get("payload") or {}
        d = j.get("delivery") or {}
        if s.get("kind") == "cron":
            expr = s.get("expr", "")
            b = meta["base"].get(key) or {}
            if b.get("compiled") == expr:
                expr = b.get("expr", expr)     # show what the user typed, not the seconds offset
            sched = {"kind": "cron", "expr": expr, "tz": s.get("tz")}
        elif s.get("kind") == "every":
            sched = {"kind": "every", "everyMs": int(s.get("everyMs") or 0)}
        else:
            sched = {"kind": "other", "text": json.dumps(s)[:120]}
        last = st.get("lastRunStatus") or st.get("lastStatus")
        err = st.get("lastError")
        jobs.append({
            "key": key, "source": "openclaw",
            "name": str(j.get("displayName") or j.get("name") or key)[:120],
            "enabled": bool(j.get("enabled")),
            "managed": bool(j.get("declarationKey")),
            "schedule": sched,
            "model": p.get("model"),
            "deliveryTo": d.get("to") if d.get("mode") == "announce" else None,
            "status": j.get("status") or "unknown",
            "nextRunAt": st.get("nextRunAtMs") or j.get("nextRunAtMs"),
            "lastRunAt": st.get("lastRunAtMs") or j.get("lastRunAtMs"),
            "lastDurationMs": st.get("lastDurationMs"),
            "lastResult": (f"{last}: {str(err)[:160]}" if err else last),
        })
    order = [k for k in meta["order"] if any(j["key"] == k for j in jobs)]
    rest = sorted((j for j in jobs if j["key"] not in order), key=lambda j: j["nextRunAt"] or 9e15)
    by_key = {j["key"]: j for j in jobs}
    return [by_key[k] for k in order] + list(rest)


def windows_jobs():
    out = []
    for t in json.loads(win("-Action", "list") or "[]"):
        res = t.get("lastResult")
        out.append({
            "key": "win:" + t["name"], "source": "windows", "name": t["name"], "enabled": bool(t.get("enabled")),
            "managed": False, "schedule": {"kind": "daily", "times": list(t.get("times") or [])},
            "model": None, "deliveryTo": None,
            "status": "disabled" if not t.get("enabled") else ("running" if t.get("running") else ("ok" if res in (0, None) else "error")),
            "nextRunAt": t.get("nextRun"), "lastRunAt": t.get("lastRun"), "lastDurationMs": None,
            "lastResult": None if res is None else ("ok" if res == 0 else f"exit 0x{int(res) & 0xffffffff:x}"),
        })
    return out


def take_snapshot():
    meta = load_meta()
    oc_list = openclaw_jobs(meta)
    try:
        win_list = windows_jobs()
    except Exception as e:
        _log(f"windows tasks unreadable: {e}")
        win_list = []
    return {
        "v": 1, "t": int(time.time() * 1000),
        "jobs": oc_list + win_list,
        "models": model_list(),
        "deliveries": sorted({j["deliveryTo"] for j in oc_list if j["deliveryTo"]}),
        "local": local_state(),
    }


def snap_hash(s):
    return hashlib.sha256(json.dumps({k: v for k, v in s.items() if k != "t"}, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------- applying ops
class OpError(Exception):
    pass


def _job_id(key):
    if not key.startswith("oc:") or not UUID.match(key[3:]):
        raise OpError(f"bad key {key!r}")
    return key[3:]


def compile_job(meta, key, current_expr, tz):
    """Give one OpenClaw cron job its priority seconds. Returns True when OpenClaw was edited."""
    b = meta["base"].setdefault(key, {})
    if "expr" not in b:
        if not CRON5.match(current_expr or ""):
            return False                    # 6-field or unknown expression set elsewhere: leave it
        b["expr"], b["tz"] = current_expr, tz
    if key not in meta["order"]:
        meta["order"].append(key)
    rank = meta["order"].index(key)
    compiled = f"{min(rank * OFFSET_STEP_S, OFFSET_MAX_S)} {b['expr']}"
    if b.get("compiled") == compiled:
        return False                        # OpenClaw already holds this exact expression
    args = ["automations", "edit", _job_id(key), "--cron", compiled, "--exact"]
    if b.get("tz"):
        args += ["--tz", b["tz"]]
    oc(*args, "--json")
    b["compiled"] = compiled
    return True


def apply_op(op, snapshot):
    """Run one op. Returns tail lines; raises OpError/RuntimeError on failure."""
    kind, key = op.get("kind"), str(op.get("key") or "")
    if kind == "run" and time.time() - float(op.get("at", 0)) / 1000 > RUN_TTL_S:
        raise OpError("expired: a Run now older than 5 minutes is not run")
    if key.startswith("win:"):
        task = key[4:]
        if task not in WIN_TASKS:
            raise OpError(f"unknown Windows task {task!r}")
        if kind in ("enable", "disable", "run"):
            return _tail(win("-Action", kind, "-Task", task))
        if kind == "setTimes":
            times = [str(t) for t in op.get("times") or []]
            if not 1 <= len(times) <= 8 or not all(HHMM.match(t) for t in times):
                raise OpError("times must be 1-8 HH:MM values")
            return _tail(win("-Action", "settimes", "-Task", task, "-Times", ",".join(times)))
        raise OpError(f"{kind} is not possible for a Windows task")

    jobs = {j["key"]: j for j in snapshot["jobs"]} if snapshot else {}
    meta = load_meta()
    try:
        if kind in ("enable", "disable", "run"):
            return _tail(oc("automations", kind, _job_id(key), "--json"))
        if kind == "delete":
            out = oc("automations", "rm", _job_id(key), "--json")
            meta["order"] = [k for k in meta["order"] if k != key]
            meta["base"].pop(key, None)
            return _tail(out)
        if kind == "setModel":
            model = str(op.get("model") or "")
            refs = {m["ref"] for m in model_list()}
            if model and model not in refs:
                raise OpError(f"model {model!r} is not in OpenClaw's model list")
            if (jobs.get(key) or {}).get("managed"):
                raise OpError("this job is managed by OpenClaw (memory-core); its model can't be changed here")
            if not model:
                return _tail(oc("automations", "edit", _job_id(key), "--clear-model", "--clear-fallbacks", "--json"))
            fb = LOCAL_FALLBACK if model.startswith("gateway/") else ""
            return _tail(oc("automations", "edit", _job_id(key), "--model", model, "--fallbacks", fb, "--json"))
        if kind == "setCron":
            expr, tz = str(op.get("expr") or "").strip(), str(op.get("tz") or "").strip()
            if not CRON5.match(expr) or (tz and not TZ.match(tz)):
                raise OpError("schedule must be 5 cron fields (minute hour day month weekday) and an IANA timezone")
            if (jobs.get(key) or {}).get("managed"):
                raise OpError("this job is managed by OpenClaw (memory-core); its schedule can't be changed here")
            meta["base"][key] = {"expr": expr, "tz": tz or None}
            compile_job(meta, key, None, tz or None)
            return [f"schedule {expr} {tz}".strip()]
        if kind == "reorder":
            order = [str(k) for k in op.get("order") or [] if str(k).startswith("oc:")]
            meta["order"] = order + [k for k in meta["order"] if k not in order]
            edited = 0
            for k in meta["order"]:
                j = jobs.get(k)
                if j and j["schedule"]["kind"] == "cron" and not j["managed"]:
                    edited += compile_job(meta, k, j["schedule"]["expr"] if CRON5.match(j["schedule"]["expr"]) else None,
                                          j["schedule"].get("tz"))
            return [f"order saved; {edited} schedule(s) re-timed"]
        if kind == "create":
            name, msg = str(op.get("name") or "").strip(), str(op.get("message") or "").strip()
            expr, tz = str(op.get("expr") or "").strip(), str(op.get("tz") or "").strip()
            model, to = str(op.get("model") or AUTO), op.get("deliverTo")
            if not name or len(name) > 80 or not msg or len(msg) > 4000:
                raise OpError("name (1-80 chars) and prompt (1-4000 chars) are required")
            if not CRON5.match(expr) or (tz and not TZ.match(tz)):
                raise OpError("bad schedule")
            if model not in {m["ref"] for m in model_list()}:
                raise OpError(f"model {model!r} is not in OpenClaw's model list")
            snap_to = set(snapshot.get("deliveries") or []) if snapshot else set()
            if to is not None and to not in snap_to:
                raise OpError("deliver-to must be one of the targets existing jobs already use")
            rank = len(meta["order"])
            compiled = f"{min(rank * OFFSET_STEP_S, OFFSET_MAX_S)} {expr}"
            args = ["automations", "add", "--cron", compiled, "--exact", "--name", name, "--message", msg,
                    "--session", "isolated", "--model", model]
            if tz:
                args += ["--tz", tz]
            if model.startswith("gateway/"):
                args += ["--fallbacks", LOCAL_FALLBACK]
            args += ["--announce", "--to", to] if to else ["--no-deliver"]
            res = oc_json(*args, "--json")
            new_id = str((res.get("job") or res).get("id"))
            key = "oc:" + new_id
            meta["order"].append(key)
            meta["base"][key] = {"expr": expr, "tz": tz or None, "compiled": compiled}
            return [f"created {name}"]
        raise OpError(f"unknown op {kind!r}")
    finally:
        save_meta(meta)


# ---------------------------------------------------------------- the sync loop (called from pipo_probe)
class Schedules:
    def __init__(self, pusher):
        self.pusher = pusher
        self.url = os.environ.get("BRAIN_URL", "").rstrip("/")
        self.secret = os.environ.get("BRAIN_INGEST_SECRET", "").encode()
        self.ready = bool(self.url) and len(self.secret) >= 32
        self.watching = False
        self.busy = False
        self.next_sync = 0.0
        self.next_snap = 0.0
        self.snapshot = None
        self.uploaded_hash, self.uploaded_at = None, 0.0
        self.done = []          # results not yet acknowledged by the website
        self.seen = set()       # op ids already run
        self.errors = 0

    def tick(self, watching):
        if watching != self.watching:
            self.watching = watching
            self.next_sync = self.next_snap = 0.0
        if not self.ready or self.busy or time.time() < min(self.next_sync, self.next_snap):
            return
        self.busy = True
        threading.Thread(target=self._cycle, name="sched-sync", daemon=True).start()

    def _publish(self, event, data):
        if not self.watching or self.pusher is None:
            return
        body = json.dumps(data, separators=(",", ":"))
        if event == "snapshot" and len(body) > PUSHER_MAX:
            body = json.dumps({"t": data["t"], "big": True})
        try:
            self.pusher.trigger(CHANNEL, event, body)
        except Exception as e:
            _log(f"publish {event} failed: {e}")

    def _post(self, payload):
        body = json.dumps(payload, separators=(",", ":"))
        ts = str(int(time.time()))
        sig = hmac.new(self.secret, f"sched.{ts}.{body}".encode(), hashlib.sha256).hexdigest()
        req = urllib.request.Request(f"{self.url}/api/schedules/sync", data=body.encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Brain-Timestamp": ts,
                                              "X-Brain-Signature": f"sha256={sig}"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")

    def _snap(self):
        self.snapshot = take_snapshot()
        self._publish("snapshot", self.snapshot)

    def _cycle(self):
        try:
            now = time.time()
            if now >= self.next_snap or self.snapshot is None:
                self._snap()
                self.next_snap = now + (SNAP_LIVE_S if self.watching else SYNC_IDLE_S)
            if now >= self.next_sync:
                h = snap_hash(self.snapshot)
                min_gap = UPLOAD_LIVE_MIN_S if self.watching else 0
                send_snap = (h != self.uploaded_hash and now - self.uploaded_at >= min_gap) or now - self.uploaded_at >= HEARTBEAT_S
                done, self.done = self.done, []
                try:
                    reply = self._post({"snapshot": self.snapshot if send_snap else None, "done": done})
                    self.errors = 0
                except Exception as e:
                    self.done = done + self.done          # try again next time
                    self.errors += 1
                    if self.errors in (1, 10) or self.errors % 100 == 0:
                        _log(f"sync failed ({self.errors}x): {e}")
                    self.next_sync = now + min(SYNC_IDLE_S, (SYNC_LIVE_S if self.watching else 30) * self.errors)
                    return
                if send_snap:
                    self.uploaded_hash, self.uploaded_at = h, now
                ran = 0
                for op in reply.get("ops") or []:
                    oid = str(op.get("id"))
                    if oid in self.seen:
                        continue
                    self.seen.add(oid)
                    t0 = time.time()
                    try:
                        tail, ok = apply_op(op, self.snapshot), True
                    except Exception as e:
                        tail, ok = [str(e)[:200]], False
                    _log(f"op {op.get('kind')} {op.get('key', '')} {'ok' if ok else 'FAILED'} in {time.time() - t0:.1f}s")
                    res = {"id": oid, "kind": op.get("kind"), "ok": ok, "at": int(time.time() * 1000), "tail": tail}
                    self.done.append(res)
                    self._publish("result", res)
                    ran += 1
                if ran:
                    self._snap()                          # show the new state at once
                    self.next_sync = 0.0                  # acknowledge right away
                else:
                    self.next_sync = now + (SYNC_LIVE_S if self.watching else SYNC_IDLE_S)
        except Exception as e:
            _log(f"cycle failed: {e}")
            self.next_snap = time.time() + 30
        finally:
            self.busy = False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snapshot", action="store_true", help="print one snapshot as JSON")
    ap.add_argument("--once", action="store_true", help="one sync with BRAIN_URL (or --url), then exit")
    ap.add_argument("--url", help="override BRAIN_URL, e.g. http://localhost:3000")
    a = ap.parse_args()
    if a.snapshot:
        print(json.dumps(take_snapshot(), indent=1))
        return
    if a.once:
        if a.url:
            os.environ["BRAIN_URL"] = a.url
        s = Schedules(None)
        if not s.ready:
            raise SystemExit("BRAIN_URL and BRAIN_INGEST_SECRET (32+ chars) must be set")
        s.busy = True
        s._cycle()
        if s.done:                     # ops ran: send their results
            s.busy = True
            s.next_sync = 0
            s._cycle()
        print(json.dumps({"uploaded": bool(s.uploaded_at), "results": s.done or "acknowledged"}, indent=1))


if __name__ == "__main__":
    main()
```

Notes for the executor:
- Before relying on the following flags, confirm each with `--help` and adjust if the spelling differs:
  - `openclaw automations add --message`, `--announce --to`, `--no-deliver`
  - `automations rm <id>`: may need `--yes`
  - `--fallbacks ""` passed as an empty argv item
- `oc_json` skips anything printed before the first `{`, in case a banner line is printed. If
  `automations add --json` returns `{ "job": {...} }` or a bare job, the `(res.get("job") or res)`
  handles both.

Check:
```powershell
cd apps\brain\agent
& "C:/Users/nitin/AppData/Roaming/uv/tools/graphifyy/Scripts/python.exe" sched_sync.py --snapshot
cd ..\..\..
```
(Use the same Python that `pipo-probe.ps1` uses. Check `scripts\pipo-probe.ps1` or
`apps\brain\agent\pipo-probe.ps1` for the exact interpreter and use that one.)

**Pass:** the JSON has:
- all OpenClaw jobs, including the disabled `gig-search-2h` and `Proactive check (max)`
- `Memory Dreaming Promotion` with `managed: true`
- both Windows tasks with their times
- `models` starting with `gateway/sched`, then the gateway and llamacpp models
- `local.loaded`

### 3.3 Wire it into `apps\brain\agent\pipo_probe.py`

1. Imports: after `from gguf_map import load_map  # noqa: E402`, add:
   ```python
   import sched_sync  # noqa: E402
   from sched_sync import CHANNEL as SCHED_CHANNEL, Schedules  # noqa: E402
   ```
   and right after the `def log(msg): ...` function definition, add `sched_sync.LOGGER = log`.
2. Module docstring: after the "Controls (the /brain/settings page)" paragraph, add a short paragraph
   for "Scheduled tasks (the /brain/scheduled page)". It says the probe always syncs with
   BRAIN_URL/api/schedules/sync: every 5 min with no viewers, every 3 s while private-pipo-sched has
   subscribers. See sched_sync.py.
3. In `run_daemon()`:
   - After `control = Control(pusher)`, add `sched = Schedules(pusher)`.
   - After the `if not control.ready: ...` log, add:
     `if not sched.ready: log("scheduled tasks off: no BRAIN_URL or BRAIN_INGEST_SECRET")`.
   - Change the state tuple to
     `watching, mem_watching, ctrl_watching, sched_watching, next_check, errors = False, False, False, False, 0.0, 0`.
   - In the occupancy `try:` add `sw = pusher.occupied(SCHED_CHANNEL)`, and in its `except` set
     `w = mw = cw = sw = False`.
   - After the `if cw != ctrl_watching:` block add:
     ```python
     if sw != sched_watching:
         sched_watching = sw
         log("scheduled page open: live sync" if sw else "scheduled page closed: sync every 5 min")
     ```
   - After the `if ctrl_watching: ... control.tick()` block (and before `if not watching:`) add:
     ```python
     try:
         sched.tick(sched_watching)
     except Exception as e:
         log(f"sched tick failed: {e}")
     ```
   - Change the idle sleep to
     `time.sleep(0.5 if (mem_watching or ctrl_watching or sched_watching) else max(0.5, next_check - time.time()))`.

`Schedules.tick` returns at once. The slow work (OpenClaw CLI ~1–2 s) runs in its own thread, so the
probe loop is never blocked.

Commit: `brain agent: scheduled tasks sync (sched_sync.py, sched_win.ps1) in the probe`

---

## Phase 4: Dashboard backend (`brain\`)

### 4.1 Create `brain\src\lib\sched.ts` (shared types and validation; no `server-only`)

```ts
// Scheduled tasks (Velo CORE-123/129): shapes shared by api/schedules*, the /brain/scheduled page and the
// laptop's apps/brain/agent/sched_sync.py. Keep the two in step.

export const WIN_TASKS = ["PipoAI brain-update", "PipoAI Hermes learn-nightly"] as const;
export const AUTO_MODEL = "gateway/sched";
export const SCHED_CHANNEL = "private-pipo-sched";

export type SchedSchedule =
  | { kind: "cron"; expr: string; tz: string | null } // the 5 fields the user typed (no priority seconds)
  | { kind: "every"; everyMs: number }
  | { kind: "daily"; times: string[] } // Windows tasks
  | { kind: "other"; text: string };

export type SchedJob = {
  key: string; // "oc:<uuid>" | "win:<task name>"
  source: "openclaw" | "windows";
  name: string;
  enabled: boolean;
  managed: boolean; // OpenClaw's own memory-core job: run / enable / disable only
  schedule: SchedSchedule;
  model: string | null; // null = agent default; always null for Windows tasks
  deliveryTo: string | null;
  status: "ok" | "error" | "running" | "skipped" | "idle" | "disabled" | "unknown";
  nextRunAt: number | null;
  lastRunAt: number | null;
  lastDurationMs: number | null;
  lastResult: string | null;
};

export type SchedModel = { ref: string; label: string; local: boolean };

export type SchedSnapshot = {
  v: 1;
  t: number; // laptop clock, ms
  jobs: SchedJob[]; // OpenClaw jobs in priority order, then Windows tasks
  models: SchedModel[];
  deliveries: string[];
  local: { loaded: string | null; slotBusy: boolean | null };
};

export type SchedOpBody =
  | { kind: "enable" | "disable" | "run" | "delete"; key: string }
  | { kind: "setModel"; key: string; model: string } // "" = agent default
  | { kind: "setCron"; key: string; expr: string; tz: string }
  | { kind: "setTimes"; key: string; times: string[] }
  | { kind: "reorder"; order: string[] }
  | { kind: "create"; name: string; message: string; expr: string; tz: string; model: string; deliverTo: string | null };
export type SchedOp = SchedOpBody & { id: string; at: number };

export type SchedResult = { id: string; kind: SchedOp["kind"]; ok: boolean; at: number; tail: string[] };

export const CRON5 = /^[0-9*,/-]+( [0-9*,/-]+){4}$/;
export const TZ = /^[A-Za-z]+(\/[A-Za-z0-9_+-]+){0,2}$/;
export const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;
const OC_KEY = /^oc:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const MODEL_REF = /^[A-Za-z0-9_-]+\/[A-Za-z0-9._:-]+$/;
const isWinKey = (k: string) => WIN_TASKS.some((t) => k === `win:${t}`);
const isKey = (k: unknown): k is string => typeof k === "string" && (OC_KEY.test(k) || isWinKey(k));
const str = (v: unknown, max: number) => (typeof v === "string" && v.length <= max ? v : null);

/** A page request turned into an op body, or an error message. The laptop checks everything again. */
export function parseOp(b: unknown): SchedOpBody | string {
  if (!b || typeof b !== "object") return "bad body";
  const o = b as Record<string, unknown>;
  switch (o.kind) {
    case "enable":
    case "disable":
    case "run":
    case "delete":
      if (!isKey(o.key)) return "unknown task";
      if (o.kind === "delete" && !OC_KEY.test(o.key)) return "only OpenClaw jobs can be deleted";
      return { kind: o.kind, key: o.key };
    case "setModel": {
      const model = str(o.model, 120);
      if (!isKey(o.key) || !OC_KEY.test(o.key)) return "only OpenClaw jobs have a model";
      if (model === null || (model !== "" && !MODEL_REF.test(model))) return "bad model";
      return { kind: "setModel", key: o.key, model };
    }
    case "setCron": {
      const expr = str(o.expr, 100)?.trim().replace(/\s+/g, " ");
      const tz = str(o.tz, 64)?.trim() ?? "";
      if (!isKey(o.key) || !OC_KEY.test(o.key)) return "only OpenClaw jobs have a cron schedule";
      if (!expr || !CRON5.test(expr)) return "schedule must be 5 cron fields: minute hour day month weekday";
      if (tz && !TZ.test(tz)) return "bad timezone";
      return { kind: "setCron", key: o.key, expr, tz };
    }
    case "setTimes": {
      if (!isKey(o.key) || !isWinKey(o.key)) return "only Windows tasks have times";
      const times = Array.isArray(o.times) ? o.times.filter((t): t is string => typeof t === "string" && HHMM.test(t)) : [];
      if (times.length < 1 || times.length > 8 || times.length !== (o.times as unknown[]).length) return "times must be 1-8 HH:MM values";
      return { kind: "setTimes", key: o.key, times };
    }
    case "reorder": {
      const order = Array.isArray(o.order) ? o.order.filter((k): k is string => typeof k === "string" && OC_KEY.test(k)) : [];
      if (!order.length || order.length > 100) return "bad order";
      return { kind: "reorder", order };
    }
    case "create": {
      const name = str(o.name, 80)?.trim();
      const message = str(o.message, 4000)?.trim();
      const expr = str(o.expr, 100)?.trim().replace(/\s+/g, " ");
      const tz = str(o.tz, 64)?.trim() ?? "";
      const model = str(o.model, 120) ?? AUTO_MODEL;
      const deliverTo = o.deliverTo === null ? null : str(o.deliverTo, 200);
      if (!name || !message) return "name and prompt are required";
      if (!expr || !CRON5.test(expr)) return "schedule must be 5 cron fields";
      if (tz && !TZ.test(tz)) return "bad timezone";
      if (!MODEL_REF.test(model)) return "bad model";
      if (deliverTo === undefined) return "bad deliver-to";
      return { kind: "create", name, message, expr, tz, model, deliverTo };
    }
    default:
      return "unknown op";
  }
}

/** Ops replaced by a newer one: the newest edit of the same kind on the same task wins. */
export function supersedes(newer: SchedOpBody, older: SchedOp): boolean {
  if (newer.kind === "reorder") return older.kind === "reorder";
  if (newer.kind === "setModel" || newer.kind === "setCron" || newer.kind === "setTimes")
    return older.kind === newer.kind && "key" in older && older.key === newer.key;
  if (newer.kind === "enable" || newer.kind === "disable")
    return (older.kind === "enable" || older.kind === "disable") && older.key === newer.key;
  return false;
}
```

### 4.2 `brain\src\lib\hmac.ts`

Change the signature's domain type from `"" | "control."` to `"" | "control." | "sched."`. Add
`, sched uses "sched."` to the comment about domains.

### 4.3 `brain\src\app\api\pusher\auth\route.ts`

Add `"private-pipo-sched"` to `CHANNELS`. Update the comment to add "and the Scheduled page's jobs".

### 4.4 Create `brain\src\app\api\schedules\route.ts` (owner only)

```ts
import { randomUUID } from "node:crypto";
import { checkOwner } from "@/lib/owner";
import { parseOp, supersedes, type SchedOp, type SchedResult, type SchedSnapshot } from "@/lib/sched";
import { getJson, putJson } from "@/lib/store";

// The Scheduled page (owner):
//   GET:  the laptop's last snapshot, ops still waiting for it, and recent results.
//   POST: queue one edit (validated by parseOp). The laptop fetches it through /api/schedules/sync,
//         at once while the page is open, within 5 minutes otherwise, or when it comes back online.
const MAX_PENDING = 100;

export async function GET() {
  const owner = await checkOwner();
  if (!owner.ok) return Response.json({ error: "forbidden" }, { status: 403 });
  const [snapshot, ops, results] = await Promise.all([
    getJson<SchedSnapshot>("sched-snapshot.json"),
    getJson<SchedOp[]>("sched-ops.json"),
    getJson<SchedResult[]>("sched-results.json"),
  ]);
  return Response.json({ snapshot, ops: ops ?? [], results: results ?? [] }, { headers: { "Cache-Control": "no-store" } });
}

export async function POST(req: Request) {
  const owner = await checkOwner();
  if (!owner.ok) return Response.json({ error: "forbidden" }, { status: 403 });
  let raw: unknown;
  try {
    raw = await req.json();
  } catch {
    return Response.json({ error: "bad json" }, { status: 400 });
  }
  const body = parseOp(raw);
  if (typeof body === "string") return Response.json({ error: body }, { status: 400 });
  const op = { ...body, id: randomUUID(), at: Date.now() } as SchedOp;
  const ops = ((await getJson<SchedOp[]>("sched-ops.json")) ?? []).filter((o) => !supersedes(body, o));
  if (ops.length >= MAX_PENDING) return Response.json({ error: "too many edits waiting for the laptop" }, { status: 429 });
  ops.push(op);
  await putJson("sched-ops.json", ops);
  return Response.json({ ok: true, op });
}
```

### 4.5 Create `brain\src\app\api\schedules\sync\route.ts` (laptop only, HMAC)

```ts
import { verifySigned } from "@/lib/hmac";
import type { SchedOp, SchedResult, SchedSnapshot } from "@/lib/sched";
import { getJson, putJson } from "@/lib/store";

// The laptop's sched_sync.py, signed with BRAIN_INGEST_SECRET over "sched.<ts>.<raw body>":
//   body  { snapshot: SchedSnapshot | null, done: SchedResult[] }
//   reply { ops: SchedOp[] }: every edit still waiting (done ones removed).
const MAX_BYTES = 256 * 1024;

export async function POST(req: Request) {
  const raw = await req.text();
  if (raw.length > MAX_BYTES) return Response.json({ error: "too large" }, { status: 413 });
  if (!verifySigned("sched.", raw, req.headers.get("x-brain-timestamp"), req.headers.get("x-brain-signature"))) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }
  let body: { snapshot?: SchedSnapshot | null; done?: SchedResult[] };
  try {
    body = JSON.parse(raw);
  } catch {
    return Response.json({ error: "bad json" }, { status: 400 });
  }
  const snap = body.snapshot;
  if (snap && snap.v === 1 && Array.isArray(snap.jobs) && Array.isArray(snap.models)) {
    await putJson("sched-snapshot.json", snap);
  }
  const done = Array.isArray(body.done) ? body.done.filter((r) => r && typeof r.id === "string").slice(0, 100) : [];
  let ops = (await getJson<SchedOp[]>("sched-ops.json")) ?? [];
  if (done.length) {
    const ids = new Set(done.map((r) => r.id));
    // read again just before writing: an edit queued during this request must not be lost
    ops = ((await getJson<SchedOp[]>("sched-ops.json")) ?? []).filter((o) => !ids.has(o.id));
    await putJson("sched-ops.json", ops);
    const results = (await getJson<SchedResult[]>("sched-results.json")) ?? [];
    await putJson("sched-results.json", [...done, ...results].slice(0, 50));
  }
  return Response.json({ ops }, { headers: { "Cache-Control": "no-store" } });
}
```

Check:
```powershell
cd brain; pnpm typecheck; pnpm lint; cd ..
```
Both must pass with no new errors.

Commit: `brain: schedules API (queue, laptop sync) and private-pipo-sched channel`

---

## Phase 5: The Scheduled page

### 5.1 Install drag-and-drop

```powershell
cd brain; pnpm add @dnd-kit/react; cd ..
```
API used, verified against the dnd-kit docs:
- `DragDropProvider` from `@dnd-kit/react`
- `useSortable` and `isSortable` from `@dnd-kit/react/sortable`
- `onDragEnd(event)`: when `!event.canceled && isSortable(event.operation.source)`, move from
  `source.initialIndex` to `source.index`
- The hook returns `{ ref, handleRef }`. Put `ref` on the row and `handleRef` on the grip button.

If a name differs in the installed version, read `brain\node_modules\@dnd-kit\react\README.md`.

### 5.2 Navigation: `brain\src\components\nav.ts`

Import `CalendarClock` (checked: it exists in lucide-react 1.88). Add this entry after `Memory`:
`{ href: "/brain/scheduled", label: "Scheduled", keys: "G T", icon: CalendarClock },`
"G T" is free; existing keys are G O, G M, G E, G S. Check `Shell.tsx` and `CommandPalette.tsx`:
they read `NAV`, so nothing else should be needed. If either hard-codes routes, add the new one the
same way.

### 5.3 Create `brain\src\app\brain\scheduled\page.tsx`

Copy `brain\src\app\brain\settings\page.tsx` and change:
- the title to `"Scheduled · PipoAI Brain"`
- the component name to `ScheduledPage`
- the render to `<Scheduled pusherKey=... cluster=... />`, imported from `./Scheduled`

### 5.4 Create `brain\src\app\brain\scheduled\Scheduled.tsx` (client component)

Use the same look as `Settings.tsx`:
- `FadeIn`, `PageHeader`, `Frame`
- `border-rule`, `data`, `text-muted-foreground`, `bg-tile`, `inverted`, `text-destructive`
- buttons styled like Settings' `data h-8 border px-3 text-[12px] uppercase`
- status dots `size-[7px] rounded-full` with the `--holo-1` / `--holo-2` / `destructive` colours
- the `ago()` helper

Copy `ago()` from Settings into the file, and add `inFuture()` for next runs.

Required behaviour (all of it):

1. **Data**
   - On mount, `fetch("/api/schedules")` → `{snapshot, ops, results}`.
   - Refetch every 30 s, and again when a Pusher `snapshot` event says `big: true`.
   - Subscribe to `SCHED_CHANNEL` exactly as Settings does (`channelAuthorization` endpoint
     `/api/pusher/auth`):
     - On `snapshot`, set the snapshot.
     - On `result`, add it to results and remove the op with that `id` from pending.
2. **Online state**
   - `online = snapshot && now - snapshot.t < 30_000` (live snapshots arrive every 10 s while the page
     is open).
   - Header `keyBlock`: `"Online"` or `"Off"`.
   - Header `meta`:
     - online: `LAPTOP ONLINE · LOCAL MODEL <loaded or NONE> · SLOT <BUSY|FREE>`
     - offline: `LAPTOP OFFLINE · LAST SEEN <ago> AGO · EDITS WAIT FOR IT`
     - nothing yet: `WAITING FOR THE LAPTOP`
3. **Sending**
   - `send(body)`: POST `/api/schedules`; on success, push the returned `op` onto pending.
   - Show server errors in the same red line as Settings.
4. **Pending badges**
   - For each row, list the pending ops whose `key` matches, plus a pending `reorder` for OpenClaw rows.
   - Show `APPLYING…` when online, else `QUEUED · APPLIES WHEN THE LAPTOP IS BACK`.
   - Show the optimistic value in the control: the new model in the select, the new schedule text, the
     toggled state.
5. **OpenClaw section** (`snapshot.jobs.filter(j => j.source === "openclaw")`, in snapshot order; if a
   reorder is pending, show its order):
   - Wrap in `<DragDropProvider onDragEnd=...>`. Each row uses `useSortable({ id: job.key, index })`.
   - On a completed drag, compute the new key order and `send({ kind: "reorder", order })`.
   - Also give each row `↑` and `↓` buttons (`aria-label="Move up"/"Move down"`) that do the same, for
     keyboard users and as a fallback.
   - Columns per row:
     - **Grip handle** (lucide `GripVertical`, `aria-label="Drag to change priority"`).
     - **Rank number.** The top row also gets the badge `FIRST CLAIM ON LOCAL`.
     - **Name**, with badges:
       - `MANAGED` if `managed`
       - `EVERY 30M` for `every` schedules, with the tooltip "Interval jobs aren't re-timed by order"
     - **Schedule**: the cron text plus tz, and an `Edit` button. Edit opens an inline form with an
       expression input (placeholder `0 7 * * *`) and a timezone input (default `Asia/Kolkata`).
       Save sends `setCron`. Validate on the client with `CRON5`/`TZ` from `@/lib/sched` before
       sending. Hidden when `managed` or the schedule isn't cron.
     - **Next / last run**:
       - `NEXT IN 3H` / `NEXT —`
       - `LAST OK 1M 44S · 2H AGO`, or the error text in red
       - `RUNNING` with a pulsing dot when `status === "running"`
     - **Model `<select>`**:
       - First option `Agent default` (value `""`).
       - Then `<optgroup label="Auto">` with `gateway/sched`, `<optgroup label="Cloud (gateway)">` and
         `<optgroup label="Local (waits for the laptop's model)">`, built from `snapshot.models`
         split by `local` and by ref prefix.
       - `onChange` sends `setModel`. Disabled when `managed`.
       - Under the select, when a `llamacpp/*` model is chosen, show in small muted text:
         "Runs only on the laptop's model and waits its turn; pick Auto to run in parallel."
     - **Enabled toggle**: a button `ON`/`OFF` that sends `enable`/`disable`.
     - **`Run now`**: sends `run`. When offline, show a confirm line: "The laptop is offline. A Run now
       older than 5 minutes is dropped, so this will probably not run." with Send anyway / Cancel.
     - **`Delete`**: a confirm `alertdialog` like Settings ("Deletes this job from OpenClaw. Its run
       history is kept.") then sends `delete`. Hidden when `managed`.
     - **Last result** for this key (`results.find(r => …)`): to find it, keep a map from op id to key
       when sending. Show it like Settings' result lines (done/failed, tail lines).
6. **Windows section** (heading "Windows tasks", text: "Run by Windows Task Scheduler on the laptop.
   They use the laptop's model directly, so priority and the model picker don't apply."). Each row
   shows:
   - name
   - times (`07:00 · 11:00 …`), with an `Edit` button that opens an input taking comma-separated
     `HH:MM` and sends `setTimes`; check with `HHMM` first
   - next and last run, with the last result
   - the ON/OFF toggle
   - `Run now`
7. **New task** (a `Frame` titled "New scheduled task", collapsed behind a `+ New task` button). Fields:
   - Name
   - Prompt (textarea, 4000 max, with a character counter)
   - Schedule (cron), and Timezone (default `Asia/Kolkata`)
   - Model (same select, default `gateway/sched`)
   - Post result to: a select of `snapshot.deliveries` plus `Don't post` (`null`)

   Submit sends `create`, then collapses and clears the form.
8. **Footer** (muted, max-w-2xl):
   - "Jobs on Auto use the laptop's Qwen when it's free and a cloud model when it's busy, so they run at
     the same time instead of waiting."
   - "When jobs fire in the same minute, the higher one starts first and gets the laptop; the others
     start 10 seconds apart and go to the cloud."
   - "Edits made while the laptop is off are kept and applied when it's back."
9. **Accessibility:** rows use `role="table"`/`role="row"`/`role="cell"` like Settings. Every icon
   button has an `aria-label`, and selects have a visible or `sr-only` label.
10. **No other state libraries** (no SWR or React Query). Plain `useState`/`useEffect`, as Settings does.

Check:
```powershell
cd brain; pnpm typecheck; pnpm lint; pnpm build; cd ..
```
All three must pass. Then `pnpm dev` (in `brain\`) and open `http://localhost:3000/brain/scheduled`
signed in as the owner. The page loads, the nav shows "Scheduled", and `G` then `T` goes there.

Commit: `brain: /brain/scheduled page (live jobs, drag priority, model picker, offline queue)`

---

## Phase 6: End-to-end verification

Run these in order and confirm each **Pass** before moving to the next.

1. **Local sync without deploying.**
   - In one terminal: `cd brain; pnpm dev`. Make sure `brain\.env.local` has the same
     `BRAIN_INGEST_SECRET` as the root `.env.local`, plus `PUSHER_*`.
   - In another:
     `& <probe python> apps\brain\agent\sched_sync.py --once --url http://localhost:3000`, with the
     env vars loaded via `. scripts\env.ps1; Read-PipoEnv` as `pipo-probe.ps1` does.
   - **Pass:** prints `"uploaded": true`, and `brain\.data\sched-snapshot.json` exists. Refresh the page:
     every job shows, with "LAST SEEN …" (no Pusher yet, so offline is expected).
2. **Queued edit applied.**
   - On the page, create a task: name `sched-e2e`, prompt `Reply with the single word pong.`, schedule
     `0 4 1 1 *`, model Auto, `Don't post`. It shows as queued.
   - Run the `--once` command again. **Pass:** the output has a result with `ok: true`;
     `openclaw automations list --all --json` contains `sched-e2e` with `payload.model = gateway/sched`
     and the cron `"<sec> 0 4 1 1 *"`. After refreshing, the page shows it with no pending badge.
3. **Probe live mode.**
   - Restart the probe (`pwsh -File apps\brain\agent\pipo-probe.ps1 -Stop`, then start it again the same
     way; check the script for the exact switches). For a fully live test, temporarily set
     `BRAIN_URL=http://localhost:3000` in the probe's environment, or test this step against the
     deployed site after Phase 7.
   - Open the page. **Pass:** within 10 s the header shows `LAPTOP ONLINE`, and
     `~\.pipoai-brain\probe\probe.log` shows `scheduled page open: live sync`.
4. **Changes from elsewhere show live.**
   - In a terminal: `openclaw automations disable <sched-e2e id>`. **Pass:** the row flips to OFF within
     about 10 s without a refresh.
   - Run `openclaw automations enable <id>` to undo.
5. **Drag priority.**
   - Drag `sched-e2e` to the top. **Pass:** within a few seconds the result line says
     `order saved; N schedule(s) re-timed`.
   - Check with `openclaw automations get <id> --json`: `sched-e2e`'s cron starts with `0 `, the
     second cron job's with `10 `, and so on. Memory Dreaming and the `every` jobs are unchanged.
6. **Parallel run.**
   - On the page, set the model of two cron jobs to Auto (for example `sched-e2e`, and a second
     throwaway job created the same way, `sched-e2e-2`).
   - Press Run now on both within a second. **Pass:** both finish ok
     (`openclaw automations runs <id> --json`), and `gateway\logs\local-gate.log` shows one `200 local`
     and one `429`. The two runs overlap in time instead of one waiting for the other.
7. **Offline queue.**
   - `pwsh -File apps\brain\agent\pipo-probe.ps1 -Stop`. Wait 30 s: the page shows `LAPTOP OFFLINE`.
   - Change `sched-e2e`'s model to `gateway/nvidia-lightning`. **Pass:** the badge shows
     `QUEUED · APPLIES WHEN THE LAPTOP IS BACK`.
   - Start the probe. **Pass:** within about 10 s (first tick runs at once) the badge clears, and
     `openclaw automations get <id> --json` shows the new model.
8. **Windows task.**
   - Toggle "PipoAI Hermes learn-nightly" OFF, then ON. **Pass:** `Get-ScheduledTask` shows the state
     follow, and the row's next run reappears.
   - **Don't press Run now on brain-update unless the user agrees:** it starts a real brain build.
9. **Clean up.**
   - Delete `sched-e2e` and `sched-e2e-2` from the page. **Pass:** they're gone from
     `openclaw automations list --all --json`, and `~\.pipoai-brain\sched\meta.json` no longer
     lists them.
10. **Regression.** These must all behave as before:
    - The Settings page (buttons still work)
    - The Model page (live frames)
    - The Memory page (live recalls)
    - max replying in Discord with `gateway/nemotron`

---

## Phase 7: Docs, deploy, tracker

1. This plan lives at `.plans\SCHEDULEDTASKS.md`. Add a line `Status: done (<date>, branch
   feat/scheduled-tasks)` under its title, and note any flag spellings you had to change.
2. In `agents\openclaw\README.md`, add a short "Scheduled jobs" section: use model `gateway/sched` for
   parallel jobs, and manage them at `/brain/scheduled`.
3. Commit: `docs: scheduled tasks (CORE-123/124/129)`.
4. Deploying (Vercel) and pushing are outward actions: **ask the user before pushing or deploying.** No
   new environment variables are needed on Vercel (`BRAIN_INGEST_SECRET`, `PUSHER_*` and
   `BLOB_READ_WRITE_TOKEN` already exist).
5. **Ask the user before** commenting on or moving Velo issues CORE-123, CORE-124 and CORE-129.

## Known limits (tell the user; don't "fix" without asking)

- **Busy slot.** Only slot 1 of the fast model is used for scheduled jobs. When Hermes or a brain build
  is using slot 1, or a big model is loaded, scheduled jobs go to the cloud. That is by design: max's
  slot 0 is never touched.
- **Context size.** A scheduled prompt bigger than the free local context (~20k tokens) goes to the
  cloud.
- **Gateway down.** If the LiteLLM gateway is down, Auto jobs fall back to `llamacpp/qwen3.5-4b` through
  OpenClaw, and then they *do* queue like today.
- **Priority** only orders OpenClaw cron jobs that fire in the same minute, via 10-second offsets (up
  to 50 s). It doesn't pause a job that's already running.
- **Sync interval.** With the page closed, the laptop syncs every 5 minutes. Queued edits apply within 5
  minutes of the laptop being awake, or at once when the page is open. This keeps Vercel Blob and
  function usage low. Check the Vercel usage page after a day.
- **Edit race.** Two edits sent in the same instant as a sync could race on `sched-ops.json`. The route
  re-reads before writing, so the window is tiny, and the page shows if an edit was lost (its pending
  badge never clears).
