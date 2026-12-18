# Plan: CORE-139: Make the local model available to other devices (phone + other laptop)

Part A of the CORE-122 plan set (`.plans/REMOTEACCESS.md`, `PIPBRAIN.md`, `DECISION.md`, `HARNESS.md`, `FREEGPUS.md`). Order: A → B → C → D; E any time.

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

PipoAI's models are only reachable from the laptop itself:
- The LiteLLM gateway listens on `127.0.0.1:4000` (`gateway/gateway.ps1`, `$gwHost`).
- Pipopiler's llama-server listens on `127.0.0.1:8080` (`Pipopiler/scripts/config.ps1`, `Host`).

The user wants to use them from **their phone and another laptop/PC**, with any OpenAI-compatible
app.

**User decisions (2026-12-18):**
- **Access:** a **public HTTPS URL plus a key per device**, through Tailscale Funnel. Tailscale is
  installed at `C:\Program Files\Tailscale`. It is currently *stopped*, and Funnel is already enabled
  for `ideapadgaming3.taila2f5f8.ts.net`.
- **What is exposed:** **everything in the gateway**, plus a new local-first model `pipo`. `pipo` uses
  the laptop's Qwen when it's free and the cloud when it's busy, the same way scheduled jobs do
  (CORE-123/124).
- **Devices:** the user's phone and another laptop/PC. Not friends, and no web chat page.

**Outcome:** on the phone, set the base URL to `https://ideapadgaming3.taila2f5f8.ts.net:8443/v1`, the
key to `sk-pipo-phone-…` and the model to `pipo` (or `nemotron`, `free`…), and chat.
- max's own slot (slot 0) and its prompt cache are never touched.
- The gateway master key never leaves the laptop.
- Every remote call shows on the Model page as `phone (remote)`.

## Approach

```
phone / laptop ──HTTPS──► Tailscale Funnel :8443 ──► remote_door.py 127.0.0.1:4100 ──► LiteLLM 127.0.0.1:4000
                          (public URL, TLS)          checks device key, allowlists     │  "pipo" → local_gate :8083 → Qwen slot 1
                                                     path/model/params, rate limits,   │          busy → "sched-cloud" (Nemotron/Groq/…)
                                                     swaps in the master key           └  other groups → cloud as today
```

**Why a custom door, and not LiteLLM's own virtual keys:** virtual keys need Postgres, and spend
logs are off on purpose. A ~250-line stdlib proxy, built like `gateway/local_gate.py`:
- keeps the master key off every device;
- lets one device be revoked without touching the others;
- blocks LiteLLM's admin routes (`/key/*`, `/model/*`, `/ui`…) from the internet;
- strips request fields that could redirect LiteLLM (`api_base`, `api_key`…).

## Ground rules specific to Part A (on top of the shared ones)

1. Work on branch `feat/remote-access`, created from `main`.
2. Every commit message ends with the line
   `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
3. **Never print, log or commit a secret.** That covers device keys, `GATEWAY_MASTER_KEY`, and anything
   in `.env.local` or `~/.pipoai-brain/`. Never paste a key into chat. The **user** creates the real
   device keys themselves (step 4.3).
4. **Do not change any of these:**
   - Pipopiler's config (`Pipopiler/scripts/config.ps1`)
   - max's `id_slot: 0`
   - `agents.defaults.model`
   - the Discord mention gate
   - the existing Funnel/serve handler on port **443** (another tool uses it)
5. **Do not commit** `out/gigs/RESEARCH.md`. It's the user's.
6. Python: use only the standard library in `remote_door.py`. Run it with the gateway venv,
   `gateway\.venv\Scripts\python.exe`.
7. From the Bash tool, start the gateway only through `pwsh -File gateway\gateway.ps1`. Running it
   directly crashes on a cp1252 banner.
8. If a step's **Pass** check fails, stop. Write what you saw in PROGRESS.md (gitignored) and tell the
   user. Do not improvise a different design.

## Step 0: Save the plan

This is done by the save step at the top: `.plans/REMOTEACCESS.md` already exists. Start at Phase 1.

## Phase 1: The `pipo` model group (local first, cloud if busy)

### 1.1 `gateway/litellm.config.yaml`

Add the block below **directly after the `sched` deployment**, the one ending with
`cooldown_time: 0`, and before `sched-cloud`:

```yaml
  # --- "pipo": for your other devices (CORE-139). Same local gate as "sched" (Qwen on slot 1,
  # never max's slot 0); busy / down / prompt too big -> "sched-cloud" via router_settings.fallbacks.
  - model_name: pipo
    litellm_params:
      model: openai/qwen3.5-4b
      api_base: http://127.0.0.1:8083/v1
      api_key: pipopiler-local
      max_parallel_requests: 1
      timeout: 900
    model_info:
      cooldown_time: 0
```

Then, in `router_settings`, change these two lines:

```yaml
  fallbacks: [{"sched": ["sched-cloud"]}, {"pipo": ["sched-cloud"]}]
  context_window_fallbacks: [{"sched": ["sched-cloud"]}, {"pipo": ["sched-cloud"]}]
```

### 1.2 `gateway/local_gate.py`

1. Two wording changes:
   - Docstring line 1: `"sched"` → `"sched" and "pipo"`.
   - In `do_POST`, change `"another scheduled job holds the local slot"` to
     `"another request holds the local slot"`.
2. Change no other behaviour.

### 1.3 Restart and check

```powershell
pwsh -File gateway\gateway.ps1 -Stop
pwsh -File gateway\gateway.ps1
```

**Pass:** the "ready" line lists `pipo`.

Then run this from `gateway\`. It is a throwaway check; do not commit it.

```powershell
.\.venv\Scripts\python.exe -c "import json,os,urllib.request as u;k=open(os.path.expanduser('~/.pipoai-brain/gateway.key')).read().strip() if not os.environ.get('GATEWAY_MASTER_KEY') else os.environ['GATEWAY_MASTER_KEY'];r=u.Request('http://127.0.0.1:4000/v1/chat/completions',json.dumps({'model':'pipo','messages':[{'role':'user','content':'Say OK'}],'max_tokens':5}).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+k});print(json.load(u.urlopen(r,timeout=300))['model'])"
```

- If the master key is set in `.env.local` instead, this check can't read it. Run it from a PowerShell
  session where `gateway.ps1` has set `$env:GATEWAY_MASTER_KEY`. Don't print the key.
- **Pass:** it prints a model name, either `qwen3.5-4b` (local) or a cloud model (fallback).
- `gateway/logs/local-gate.log` shows either a `200 local slot 1` line or a `429`/`503` refusal for that
  request.

**Commit:** `gateway: "pipo" model - local Qwen first, cloud if busy (CORE-139)`

## Phase 2: `gateway/remote_door.py`, the key-checking front door

A new file, stdlib only, modelled on `local_gate.py`. It uses the same `ThreadingHTTPServer`, the
same `_reply` helper and the same chunked streaming loop as `Gate._forward`; copy those patterns.

### 2.1 Constants (top of the file)

```python
UPSTREAM = ["127.0.0.1", 4000]                      # LiteLLM
KEYS = Path.home() / ".pipoai-brain" / "remote-keys.json"
LOG = Path(__file__).resolve().parent / "logs" / "remote-door.log"
ALLOWED_MODELS = {"pipo", "free", "free-small", "nemotron", "nvidia-lightning", "nvidia-bolt",
                  "freellm", "browser"}             # not "sched"/"sched-cloud": scheduled jobs' own routes
ALLOWED_PARAMS = {"model", "messages", "prompt", "stream", "stream_options", "temperature", "top_p",
                  "max_tokens", "max_completion_tokens", "stop", "presence_penalty", "frequency_penalty",
                  "seed", "tools", "tool_choice", "parallel_tool_calls", "response_format",
                  "logprobs", "top_logprobs"}
MAX_BODY = 4 * 1024 * 1024                          # 4 MB (room for an image or two)
PER_KEY_RPM = 30
PER_KEY_CONCURRENT = 2
BAD_AUTH_LIMIT = 10                                 # failed key checks per minute, all clients together
```

### 2.2 Keys file

Format, written by the `add` command:
```json
{"devices": {"phone": {"sha256": "<hex of sha256(key)>", "created": "2026-12-18T12:00:00", "revoked": false}}}
```

- **Key format:** `sk-pipo-<device>-<secrets.token_hex(24)>`.
- **Device names:** match `^[a-z0-9-]{1,20}$`. Reject anything else.
- **Only the hash is stored.**
- **`load_keys()`:** re-reads the file when its `mtime` changes, so a revoke takes effect on the next
  request without a restart. A missing file means no devices.
- **Checking a key:** `sha = sha256(key).hexdigest()`. Loop over the devices and use
  `hmac.compare_digest(sha, d["sha256"])`. Skip revoked devices. On a match, return the device name;
  otherwise `None`.

### 2.3 CLI (`argparse` subcommands)

- `python remote_door.py serve [--port 4100] [--upstream-port 4000] [--keys PATH]`
  - Binds to **127.0.0.1 only**.
  - Reads the master key from `os.environ["GATEWAY_MASTER_KEY"]`. If it's missing, exit with code 2.
- `python remote_door.py add NAME [--keys PATH]`
  - Creates the key and saves its hash.
  - Prints the key **once**, with this text:
    `Key for NAME (shown once, copy it now):` on one line, then the key alone on the next.
  - If the name already exists and isn't revoked, refuse.
- `python remote_door.py list [--keys PATH]`: prints the name, created date and `revoked`. It never
  prints hashes.
- `python remote_door.py revoke NAME [--keys PATH]`: sets `revoked: true`.

### 2.4 Request handling (class `Door(BaseHTTPRequestHandler)`, `protocol_version = "HTTP/1.1"`)

Check in this order. Every refusal is a JSON body: `{"error": {"message": ..., "type": ...}}`.

1. **Route.** Only these are allowed:
   - `GET /v1/models` or `/models`
   - `POST /v1/chat/completions` or `/chat/completions`
   - `POST /v1/completions` or `/completions`

   Ignore any query string when matching. Anything else gets **404**, which also covers `/key/…`,
   `/ui` and `/health`.
2. **Brute-force guard.** If more than `BAD_AUTH_LIMIT` failed key checks happened in the last 60 s,
   answer **429** `"too many bad keys, wait a minute"`.
3. **Auth.** Read the key from `Authorization: Bearer <key>`. If it's missing or wrong, answer **401**
   and count one failed check.
4. **Rate limit.** Keep a per-device deque of request times. If there were more than `PER_KEY_RPM` in
   the last 60 s, answer **429**.
5. **Concurrency.** Keep a per-device counter, guarded by a lock. If `PER_KEY_CONCURRENT` requests are
   already in flight, answer **429**. Release the slot in a `finally`.
6. **GET models.**
   - Call upstream `/v1/models` with the master key.
   - Keep only the entries whose `id` is in `ALLOWED_MODELS`.
   - Return `{"object": "list", "data": [...]}`.
7. **POST.**
   - **Size:** if `Content-Length` is missing or over `MAX_BODY`, answer **413**.
   - **Parse:** if the body isn't valid JSON, answer **400**.
   - **Model:** if `model` isn't in `ALLOWED_MODELS`, answer **403** with
     `"model not allowed; use one of: ..."`, giving the sorted list.
   - **Clean body:** build a new dict that has only the keys in `ALLOWED_PARAMS`. Then set
     `"user": device`, which LiteLLM passes along for logging.
   - **Forward** to upstream at the same path, with these headers:
     - `Content-Type: application/json`
     - `Authorization: Bearer <master key>`
     - `User-Agent: pipo-remote/<device>`

     Do **not** copy any client header.
   - **Return the reply:** stream it back exactly like `Gate._forward` does when `stream` is true
     (chunked); otherwise send it whole. Pass the upstream status code and its JSON error body through
     unchanged.
   - **Timeouts:** connection timeout 30 s. Once the first byte arrives, set
     `sock.settimeout(3600)`, as in `local_gate.py`.
8. **Log** one line per request to `LOG`, and nothing else:
   `time  device-or-"-"  METHOD path  model  status  ms`.
   Never log a body, a key or a header.

### 2.5 Tests: `gateway/test_remote_door.py` (`unittest`, stdlib)

**Setup:**
- Start a **fake upstream**: a `ThreadingHTTPServer` on port 0. It records each request's path, headers
  and JSON body.
  - `GET /v1/models` returns `pipo`, `nemotron`, `sched`, `sched-cloud`.
  - `POST` returns `{"ok": true}`. When `stream` is true, it returns two SSE chunks instead.
- Start the door **in a thread** on port 0, pointed at the fake upstream.
  - Use a temp keys file. Create device `t1` through the module's own add function, holding the key
    in a variable and never printing it.
  - Set `os.environ["GATEWAY_MASTER_KEY"] = "test-master"`.
- Expose `make_server(port, upstream_port, keys_path)` in `remote_door.py` so the test can do this.

**Cases** (one test each):

| # | Request | Expect |
|---|---------|--------|
| 1 | no `Authorization` | 401 |
| 2 | wrong key | 401 |
| 3 | good key, `GET /v1/models` | 200; ids exactly `{pipo, nemotron}` |
| 4 | good key, model `sched` | 403 |
| 5 | good key, `GET /key/list` and `POST /v1/embeddings` | 404 both |
| 6 | good key, body with `api_base`, `api_key`, `metadata`, `mock_response` | upstream body has none of them; has `user: "t1"`; upstream `Authorization` is `Bearer test-master`; upstream `User-Agent` is `pipo-remote/t1` |
| 7 | `stream: true` | client gets both SSE chunks in order |
| 8 | 31 requests in a row (set `PER_KEY_RPM` low in the test, e.g. 3, and send 4) | last one 429 |
| 9 | body over `MAX_BODY` (patch to 100 bytes in the test) | 413 |
| 10 | revoke `t1`, then retry | 401 (mtime reload works; sleep 0.05 s or bump mtime with `os.utime`) |
| 11 | 11 bad keys, then a good key | 429 on the good one |

**Run:** `cd gateway; .\.venv\Scripts\python.exe -m unittest test_remote_door -v; cd ..`

**Pass:** all tests OK. Also check that `gateway/logs/remote-door.log` (or the temp log the test sets)
has no `test-master` and no `sk-pipo-` in it.

**Commit:** `gateway: remote_door - per-device keys in front of the gateway (CORE-139)`

## Phase 3: Start/stop wiring and the `remote.ps1` switch

### 3.1 `gateway/gateway.ps1`

1. Add `$doorPort = 4100` and `$doorLog = Join-Path $logsDir 'remote-door.out.log'` next to
   `$gatePort`.
2. **Start the door:** right after the "Already healthy?" block, before its `exit 0`, and also after the
   "ready" line, i.e. on both success paths. Put the start code in a function `Start-Door` and call it
   in both places.
   - Copy the local-gate start block (lines 80–89).
   - If nothing is listening on `127.0.0.1:$doorPort` and the venv python exists, start
     `remote_door.py serve --port $doorPort` hidden via `cmd.exe /c`, with output to `$doorLog`.
   - The door inherits `$env:GATEWAY_MASTER_KEY`, which is already set at line 76.
3. **Stop the door:** in `Stop-Gateway`, also stop whatever listens on `127.0.0.1:$doorPort`, the same
   way as the `$gatePort` lines (34–35).

### 3.2 New `gateway/remote.ps1` (the on/off switch for the public URL)

```
# Usage: pwsh -File gateway\remote.ps1 [-On] [-Off] [-Status] [-Add NAME] [-Revoke NAME] [-List]
```

- **`-On`**
  1. Run `tailscale status`. If it prints "Tailscale is stopped" or logged-out text, throw
     `"Start Tailscale first (tray icon > Connect, or 'tailscale up')"`.
  2. Run `tailscale funnel status` and look at the output. If something other than our door already
     uses `:8443`, throw and say so. **Never** touch `:443`.
  3. Run `tailscale funnel --bg --https=8443 http://127.0.0.1:4100`.
  4. Print `Remote access ON: https://<host>:8443/v1`. Get `<host>` from
     `tailscale status --json | ConvertFrom-Json` → `.Self.DNSName`, with the trailing dot trimmed.
- **`-Off`:** run `tailscale funnel --https=8443 off`, then print `Remote access OFF`.
- **`-Status`:** print three things:
  - the `:8443` part of `tailscale funnel status`;
  - whether the door is listening on 4100;
  - whether the gateway is up on 4000.
- **`-Add` / `-Revoke` / `-List`:** call `remote_door.py add|revoke|list` with the venv python.
  `-Add` shows the key in the user's terminal; that's intended. Never capture it into a variable that
  gets logged.

### 3.3 Check

1. Restart the gateway: run `gateway.ps1 -Stop`, then `gateway.ps1`.
2. **Pass:** `Get-NetTCPConnection -State Listen | ? LocalPort -eq 4100` shows `127.0.0.1` only.
3. Run `pwsh -File gateway\remote.ps1 -Status`. It should report door up and gateway up.
4. Run the local smoke test. Use a throwaway device made in one script, without printing the key:

   ```powershell
   $k = & gateway\.venv\Scripts\python.exe gateway\remote_door.py add selftest | Select-Object -Last 1
   $h = @{ Authorization = "Bearer $k" }
   (Invoke-RestMethod http://127.0.0.1:4100/v1/models -Headers $h).data.id -join ', '
   $b = '{"model":"pipo","messages":[{"role":"user","content":"Say OK"}],"max_tokens":5}'
   (Invoke-RestMethod http://127.0.0.1:4100/v1/chat/completions -Method Post -Headers $h -ContentType 'application/json' -Body $b).model
   try { Invoke-RestMethod http://127.0.0.1:4100/v1/models } catch { $_.Exception.Response.StatusCode.value__ }
   & gateway\.venv\Scripts\python.exe gateway\remote_door.py revoke selftest
   Remove-Variable k, h
   ```

5. **Pass:**
   - the model list includes `pipo` and no `sched`;
   - the chat returns a model name;
   - the unauthenticated call prints `401`.

**Commit:** `gateway: start remote_door with the gateway; remote.ps1 on/off switch (CORE-139)`

## Phase 4: Go public (needs the user)

1. Ask the user to **start Tailscale** (tray icon → Connect) and say when it's done.
2. Run `pwsh -File gateway\remote.ps1 -On`. **Pass:** it prints the `https://…:8443/v1` URL.
3. Ask the user to run, in their own terminal, `pwsh -File gateway\remote.ps1 -Add phone` and
   `-Add laptop2`. They copy each key straight into the device. **Don't ask them to paste the keys in
   chat.**
4. **Phone test (user):** turn Wi-Fi off and use mobile data, so the request comes over the internet.
   - In any OpenAI-compatible chat app, set the base URL to `https://ideapadgaming3.taila2f5f8.ts.net:8443/v1`,
     the key to the phone's key, and the model to `pipo`.
   - **Pass:** a reply arrives. Try `nemotron` too.
5. **Laptop test (user)** on the other PC:
   ```powershell
   curl.exe https://ideapadgaming3.taila2f5f8.ts.net:8443/v1/models -H "Authorization: Bearer <key>"
   ```
   **Pass:** a JSON list of models.
6. **Negative test** (executor, from the laptop):
   ```powershell
   curl.exe -s -o NUL -w "%{http_code}" https://ideapadgaming3.taila2f5f8.ts.net:8443/key/list
   ```
   **Pass:** `404`. Do the same against `/v1/models` with no key. **Pass:** `401`.

## Phase 5: Show remote calls on the Model page, and docs

### 5.1 `apps/brain/agent/pipo_probe.py`, `CloudTail._who` (around line 1205)

Add this as the **first** check in the function:

```python
if ua.startswith("pipo-remote/"):
    return (ua.split("/", 1)[1][:20] + " (remote)")[:32]
```

Then:
1. Run `py_compile` on the file.
2. Restart the probe:
   ```powershell
   pwsh -File apps\brain\agent\pipo-probe.ps1 -Stop
   pwsh -File apps\brain\agent\pipo-probe.ps1
   ```
3. **Pass:** with `/brain/model` open, a phone request shows a row with who = `phone (remote)`.
   Requests that ran locally show the LOCAL badge.

### 5.2 Docs

- **New `gateway/REMOTE.md`**, for the user:
  - how to turn it on and off: `remote.ps1 -On/-Off/-Status`;
  - how to add and revoke a device: `-Add/-Revoke/-List`;
  - what to type into a phone or laptop app: base URL, key, model;
  - the model list and what `pipo` means;
  - the limits: 30 requests/min, 2 at once per device, 4 MB bodies;
  - "the laptop must be on, with Tailscale connected";
  - "revoke a lost phone's key at once with `-Revoke phone`".
- **`gateway/gateway.ps1`:** in the header comment, add one line saying it also starts
  `remote_door.py` on `:4100`.
- **`agents/openclaw/README.md`:** after the "Cloud activity" paragraph, add one line pointing to
  `gateway/REMOTE.md`.
- **PROGRESS.md** (gitignored): add what was done and anything not verified.

**Commit:** `brain agent + docs: remote devices on the Model page; REMOTE.md (CORE-139)`

## Phase 6: Ship

1. Push the branch and open a PR. The body ends with
   `🤖 Generated with [Claude Code](https://claude.com/claude-code)`.
2. **Merge only when the user says so.**
3. Vercel isn't involved; nothing in `brain/` changes.
4. Ask the user before updating Velo CORE-139.

## Critical files

- **New:**
  - `gateway/remote_door.py`
  - `gateway/test_remote_door.py`
  - `gateway/remote.ps1`
  - `gateway/REMOTE.md`
  - `.plans/REMOTEACCESS.md`
- **Edit:**
  - `gateway/litellm.config.yaml` (the `pipo` group and fallbacks)
  - `gateway/local_gate.py` (wording only)
  - `gateway/gateway.ps1` (start and stop the door)
  - `apps/brain/agent/pipo_probe.py` (`_who`)
  - `agents/openclaw/README.md` (one line)
- **Reuse:**
  - `local_gate.py`: `Gate._reply`, the streaming loop in `Gate._forward`, `ThreadingHTTPServer` on
    loopback
  - `gateway.ps1`: the local-gate start block (lines 80–89) and the stop lines (34–35)
  - `pipo_activity.py`: already records `ua`, so nothing changes there

## Known limits (tell the user)

- **The laptop must be on, awake and connected to Tailscale.** If the laptop sleeps, devices get
  connection errors.
- **`pipo` is often the cloud.** It runs locally only when the fast model is loaded and slot 1 is free.
  Long prompts go to the cloud: anything over the gate's ~12k-token budget does.
- **The hard and code models aren't reachable remotely, on purpose.** Loading them would swap the
  model under max.
- **The URL is public.** Anyone who has the URL *and* a valid key can use your free-API quotas. Keys
  are 192-bit random and stored only as hashes, and a revoke takes effect at once.
