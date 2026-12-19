# Remote Access to PipoAI Gateway (`remote_door` + Tailscale Funnel)

Use PipoAI's gateway models from your phone or another laptop/PC over HTTPS with per-device API keys, while keeping the gateway master key and `max`'s local slot (slot 0) protected on this laptop.

> **Requirement:** The laptop must be on, awake, and connected to Tailscale (`tray icon > Connect`, or `tailscale up`). If the laptop sleeps or Tailscale disconnects, remote requests fail.

## Turn remote access on / off

```powershell
pwsh -File gateway\remote.ps1 -On      # expose 127.0.0.1:4100 via Tailscale Funnel :8443
pwsh -File gateway\remote.ps1 -Off     # close Funnel :8443 (does not touch :443)
pwsh -File gateway\remote.ps1 -Status  # show :8443 funnel status, door (:4100), and gateway (:4000)
```

`gateway\gateway.ps1` automatically starts `gateway/remote_door.py` on `127.0.0.1:4100` alongside LiteLLM (`127.0.0.1:4000`) and `local_gate.py` (`127.0.0.1:8083`).

## Manage device keys

Keys are random (`sk-pipo-<device>-...`), stored only as SHA-256 hashes in `~/.pipoai-brain/remote-keys.json`, and shown **once** when created.

```powershell
pwsh -File gateway\remote.ps1 -Add phone       # prints the key once in your terminal
pwsh -File gateway\remote.ps1 -List            # lists device names, created timestamps, revoked status
pwsh -File gateway\remote.ps1 -Revoke phone    # revokes immediately (no restart needed)
```

> **Lost or compromised device:** Revoke a lost phone's key at once with `pwsh -File gateway\remote.ps1 -Revoke phone`.

## App setup (any device: Android, iOS, macOS, Windows, Linux)

Devices do **not** need Tailscale: Funnel makes the URL public HTTPS. In any OpenAI-compatible app
(native or in a browser), use "Custom / OpenAI-compatible provider" and set:

- **Base URL:** `https://ideapadgaming3.taila2f5f8.ts.net:8443/v1` (or the exact URL printed by `remote.ps1 -On`).
  Some apps want it without `/v1`; if `/v1/models` fails, try `https://ideapadgaming3.taila2f5f8.ts.net:8443`.
- **API Key:** the `sk-pipo-...` key printed by `-Add`. Make one key per device (`-Add phone`, `-Add mac`, ...)
  so one can be revoked alone.
- **Model:** leave it empty (or `default`) for **`nvidia-lightning`**, the default: Nemotron Lightning with
  thinking off, fast and listed first. Or pick any allowed model below. If the app can't list models, type the name.

Works from browser-based apps too (web chat UIs, PWAs, extensions): the door answers CORS preflights.
Accepted key headers: `Authorization: Bearer <key>` (any case), `X-Api-Key`, or `Api-Key`.

Quick check from any terminal (macOS/Linux/Windows; `curl` ships with all three):

```
curl https://ideapadgaming3.taila2f5f8.ts.net:8443/v1/models -H "Authorization: Bearer <key>"
```

If a network blocks port 8443 (some office or school Wi-Fi), switch to mobile data.

## Allowed models

- **`pipo`** — local-first: routes through `local_gate.py` to Qwen3.5-4B on slot 1 when the fast model is loaded, slot 1 is free, and the prompt fits the local budget (~12k tokens); otherwise falls back to `sched-cloud` (Nemotron, Groq, Gemini, FreeLLM).
- **`nvidia-lightning`** (default) — Nemotron 3.5 Lightning, thinking off: quick answers
- **`nemotron`** — the same model with thinking on (streams `reasoning_content` before the answer); **`nvidia-bolt`** — NVIDIA's small fast model
- **`free`**, **`free-small`**, **`freellm`**, **`browser`** — free cloud model pools
- **`local-code`** (Qwen3-Coder-30B-A3B) and **`local-hard`** (Qwen3.6-35B-A3B) — the laptop's big local
  models. Pipopiler holds one model at a time, so the first call loads it from the SSD (~50 s before the
  first token) and unloads the fast model; `pipo` and scheduled jobs go to the cloud until it's back.
  Reload it with `Invoke-RestMethod http://127.0.0.1:8080/models/load -Method Post -ContentType 'application/json' -Body '{"model":"qwen3.5-4b"}'`.

`sched` and `sched-cloud` (the scheduled jobs' own routes) are not exposed remotely.

## Codex (on a Mac or any other device)

Works for the Codex CLI and the Codex panel in the ChatGPT app. Codex only speaks the Responses API
(`/v1/responses`), which the door passes through. Its model picker reads Codex's own catalog format, not
`/v1/models`, so the door also serves a catalog of our models at `/v1/codex/models` (built by
`gateway/codex_catalog.py` into `gateway/codex/pipo-models.json`).

1. Download the model list once (and again whenever models change):
   ```bash
   curl -o ~/.codex/pipo-models.json https://ideapadgaming3.taila2f5f8.ts.net:8443/v1/codex/models -H "Authorization: Bearer <key>"
   ```
2. `~/.codex/config.toml` (GUI apps don't read `~/.zshrc`, so the key goes in the file; `chmod 600` it):
   ```toml
   model_provider = "pipo"
   model = "nemotron"
   model_catalog_json = "/Users/<you>/.codex/pipo-models.json"

   [model_providers.pipo]
   name = "PipoAI"
   base_url = "https://ideapadgaming3.taila2f5f8.ts.net:8443/v1"
   experimental_bearer_token = "<key>"
   wire_api = "responses"
   stream_idle_timeout_ms = 300000   # local-code can take ~50 s to load before the first token
   ```
3. Quit and reopen the app (or start `codex`). The picker shows only PipoAI's models.

Any model name the door doesn't know (an app's own, e.g. `gpt-5.6-sol`) goes to the default,
`nvidia-lightning`, instead of failing. Only `sched`/`sched-cloud` are refused.

## Limits

- **Rate limit:** 120 requests per minute per device key (a coding agent calls every few seconds)
- **Concurrency:** 6 in-flight requests at a time per device key
- A refused request's limit is named in `gateway/logs/remote-door.log`, e.g. `(too many concurrent requests)  429`
- **Request size:** 4 MB maximum body
- **Brute-force guard:** >10 failed key checks per minute **from one IP** blocks that IP for a minute (other devices are unaffected)
- **Allowed routes:** `GET /v1/models` (`/models`), `POST /v1/chat/completions` (`/chat/completions`), `POST /v1/completions` (`/completions`), `POST /v1/responses` (`/responses`); all admin/UI/other routes return `404`
- **Activity:** remote calls appear on `/brain/model` as `<device> (remote)` (e.g. `phone (remote)`).
