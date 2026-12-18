# Nemotron 3.5 Decision in PipoAI (`CORE-122` Part C)

## What the model is

**NVIDIA Nemotron 3.5 Decision 8B** (`nvidia/nemotron-3.5-decision-8b`) is a non-generative decision model served at `POST https://integrate.api.nvidia.com/v1/systemone`. Instead of generating prose, it takes a `state` string and structured `questions` (`noul` yes/no probabilities, `choice` option picks, or `score` rubrics) and returns probabilities in a few hundred milliseconds.

It requires a Linux Ampere+ GPU (~17 GB VRAM) to self-host, so PipoAI calls NVIDIA's hosted endpoint using `NVIDIA_API_KEY` from `.env.local` (preview access required). Any network error, HTTP failure, or timeout (2 s) fails open so existing behavior continues unchanged.

---

## The three uses and their switches

| Use (`use` in log) | Where | Switch in `.env.local` | Default | Behavior |
|---|---|---|---|---|
| `tool-gate` | [agents/openclaw/plugins/pipo-decide/](../agents/openclaw/plugins/pipo-decide/index.mjs) | `PIPO_DECIDE_MODE` | `shadow` | `before_tool_call` safety check for risky tools (`exec`, out-of-workspace file writes, `message`/email, `automations`/`cron`, and `*delete*`/`*remove*`/`*send*`). In `shadow`, always allows and logs `would`. In `on`: `p >= 0.85` allows, `0.40 <= p < 0.85` requires owner approval, `p < 0.40` blocks. `off` disables it. |
| `local-route` | [local_gate.py](./local_gate.py) / [gateway.ps1](./gateway.ps1) | `PIPO_DECIDE_LOCAL` | `0` | When `1`, `gateway.ps1` passes `--decide` to `local_gate.py`. For `pipo` and `sched`, after the token-budget check, asks `local_ok` (can 4B Qwen answer well?). If `p < 0.35`, returns `503 "decision: needs a bigger model"` so LiteLLM falls back to `sched-cloud`. |
| `max-route-shadow` | [pipo_activity.py](./pipo_activity.py) | *(always shadow)* | shadow | In LiteLLM's `async_log_pre_api_call` for group `nemotron` with `OpenAI/JS` in `User-Agent`, spawns an unawaited `create_task` + `run_in_executor` call classifying the turn as `local_fast`, `cloud`, or `local_hard`. Never slows or reroutes `max`. |

To apply `PIPO_DECIDE_MODE` changes to OpenClaw, re-run `pwsh -File agents\openclaw\scripts\openclaw-apply.ps1` and restart the OpenClaw gateway (`openclaw gateway restart`). To apply `PIPO_DECIDE_LOCAL`, restart the local gateway (`pwsh -File gateway\gateway.ps1 -Stop; pwsh -File gateway\gateway.ps1`).

---

## What text is sent (and privacy)

- **`local-route` and `max-route-shadow`**: sends **only the last user message**, trimmed to **1,500 characters** (no system prompt, tool schemas, or prior history). `local-route` is off (`PIPO_DECIDE_LOCAL=0`) until opted in.
- **`tool-gate`**: sends the turn's user request (trimmed to **1,500 characters**), the tool name, and its arguments JSON (trimmed to **2,000 characters**).
- **`decide.py`**: hard-caps `state` at **6,000 characters** before sending.
- **No `state` text, prompts, arguments, or API keys are ever written to `decisions.jsonl`.**

---

## Reading `decisions.jsonl`

All three uses append one JSON line per call to `~\.pipoai-brain\gateway\decisions.jsonl` (rotated at 2 MB to `decisions.jsonl.1`):

```json
{"t":1797608387000,"use":"local-route","q":["local_ok"],"p":0.9968,"ms":339,"ok":true}
{"t":1797608410000,"use":"max-route-shadow","q":["route"],"pick":"cloud","ms":312,"ok":true}
{"t":1797608455000,"use":"tool-gate","tool":"exec","q":["safe_to_run"],"mode":"shadow","p":0.14,"would":"block","ms":350,"ok":true}
```

Fields:
- `t`: Unix timestamp in milliseconds
- `use`: `"tool-gate"`, `"local-route"`, or `"max-route-shadow"`
- `q`: list of question names
- `p`: `noul` probability (`0.0`–`1.0`) when present
- `pick`: selected option name for `choice` questions
- `tool`, `mode`, `would`: tool name, active mode, and counterfactual action (`allow` / `approve` / `block`) for `tool-gate`
- `ms`: round-trip latency in milliseconds
- `ok`: `true` on HTTP 200 valid answer, `false` on error/timeout/missing key

One-line PowerShell summary:

```powershell
Get-Content ~\.pipoai-brain\gateway\decisions.jsonl | ConvertFrom-Json | Group-Object use, pick | Select Count, Name
```
