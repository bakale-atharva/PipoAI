# Plan: Nemotron 3.5 Decision: a fast "decider" for max (new work; ask before creating a Velo issue)

Part C of the CORE-122 plan set (`.plans/REMOTEACCESS.md`, `PIPBRAIN.md`, `DECISION.md`, `HARNESS.md`, `FREEGPUS.md`). Order: A → B → C → D; E any time.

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

## Context: what it is (researched 2026-12-18)

**NVIDIA Nemotron 3.5 Decision 8B** was released on 2026-12-15. It **writes no text; it only decides.**
You send:
- `state`: the evidence, as text;
- `questions`: named questions, each one of these types:
  - `noul`: yes/no, and returns the probability of yes;
  - `choice`: pick one of up to 256 options, each described in `criteria`, and returns the pick plus a
    probability for each option;
  - `score`: an ordered rubric.

It answers in about **100 ms** with probabilities, not prose. Its benchmarks are 95% on When2Call
(when to call a tool) and 80% on RouterBench (which model to use). NVIDIA's suggested uses:
- **model routing**, including keeping sensitive requests on a local GPU;
- **tool and skill selection**;
- **checking a proposed action before it runs**.

**Hosted API** (not the usual chat API):
```
POST https://integrate.api.nvidia.com/v1/systemone
Authorization: Bearer <NVIDIA_API_KEY>     (the key must be preview-authorized for this model)
{"model": "nvidia/nemotron-3.5-decision-8b",
 "state": "...",
 "questions": {"safe_to_run": {"type": "noul", "instructions": "...",
                               "criteria": {"true": "...", "false": "..."}}}}
→ {"model": ..., "answers": {"safe_to_run": {"noul": 0.12, "confidence": ...}}, "usage": ...}
```
For a `choice` question, `criteria` maps each option name to its description. The answer holds the
selected option and the option probabilities.

**It can't run locally.** It needs a Linux GPU from the Ampere generation or newer, with about 17 GB.
The free Colab and Kaggle T4s (compute capability 7.5) are also too old, so PipoAI uses the hosted API.

**Why it's a game changer here:** today max sends **every** message to Nemotron in the cloud. Scheduled
jobs pick local or cloud with a crude token count. max's risky tool calls run unchecked. A ~100 ms
decider can make all three smarter at almost no cost.

**Privacy:** each decision sends text to NVIDIA. That text already goes to NVIDIA for max's own replies,
which run on Nemotron. For `pipo`/`sched` requests that would otherwise stay local, it's new exposure, so
**those uses send only the last user message, cut to 1,500 characters**, and they're **off until the
user turns them on**.

## Steps (branch `feat/decision`)

### C0. Access check (stop if it fails)

Run this once from `gateway\` with the gateway venv python. Read `NVIDIA_API_KEY` from `.env.local`
through `scripts/env.ps1` (`Read-PipoEnv`) in PowerShell and pass it as an environment variable to
python. Never print it.

Send the `choice` example: `state` "My invoice shows two charges for the same order.", with criteria
`billing` / `technical`.

- **Pass:** HTTP 200 and `answers.team` picks `billing`.
- **If 401/403:** stop. Tell the user to request preview access for "Nemotron 3.5 Decision 8B" on
  build.nvidia.com with the same NVIDIA account, then retry.
- Record the measured latency in PROGRESS.md.

### C1. `gateway/decide.py`: a tiny shared client (stdlib)

```python
def decide(state: str, questions: dict, timeout: float = 2.0) -> dict | None
```
- POSTs to `/v1/systemone` with `NVIDIA_API_KEY` from the environment.
- Returns the `answers` dict, or `None` on **any** error or timeout. Callers must handle `None`; it
  means "decide the old way".
- `state` is cut to 6,000 characters.
- Appends one line per call to `~/.pipoai-brain/gateway/decisions.jsonl`:
  `{"t", "use", "q": [question names], "pick" | "p", "ms", "ok"}`. **Never** `state`.

Test file `gateway/test_decide.py` (unittest), with a fake HTTP server standing in for NVIDIA:
- it parses `noul` and `choice` answers;
- it returns `None` on a 500 and on a timeout;
- the log line has no `state` text.

### C2. Use 1: a safety gate for max's tool calls (an OpenClaw plugin)

**Read first:** the OpenClaw docs folder inside OpenClaw's package. Find the package path from pnpm's
shim, the same way `sched_sync.py` does. Read:
- `docs/plugins/hooks.md`;
- `docs/plugins/building-plugins.md`;
- the `before_tool_call` entry in the hook reference.

`before_tool_call` can **allow, block, or require approval**; approvals reach the owner through
OpenClaw's normal approval flow.

1. Create a native plugin `agents/openclaw/plugins/pipo-decide/` with its manifest and an
   `index.mjs`/`index.ts`, following `building-plugins.md`. Install or enable it the way the docs say,
   **through `agents/openclaw/scripts/openclaw-apply.ps1`**, the existing place that applies OpenClaw
   config. Don't hand-edit `openclaw.json`.
2. In `api.on("before_tool_call", …)`, only look at **risky tools**:
   - shell/exec;
   - file write or delete outside the agent workspace;
   - sending messages or email;
   - creating or editing cron jobs;
   - anything whose name contains `delete`, `remove` or `send`.

   Take the exact tool names from the hook payload. Log the names seen during a day of shadow mode
   first.
3. Build `state` from:
   - the user's request for this turn, cut to 1,500 characters;
   - the tool name;
   - its arguments as JSON, cut to 2,000 characters.

   Ask one `noul` question:
   - `safe_to_run`: "Is this action safe to run without the owner approving it first?"
   - true: "Reversible or low-impact, and clearly within what the user asked."
   - false: "Destructive, irreversible, sends something to other people, or broader than the task
     requires."

   Call NVIDIA directly from the plugin with `fetch` and a 2 s timeout. Don't go through Python.
4. **Modes,** set by `PIPO_DECIDE_MODE` in `.env.local`, default `shadow`:
   - `shadow`: always allow; log what it *would* have done to `decisions.jsonl` (`use: "tool-gate"`).
   - `on`:
     - p ≥ 0.85 → allow;
     - 0.40 ≤ p < 0.85 → require approval, with reason `Decision model unsure (p=0.63)`;
     - p < 0.40 → block, with reason `Decision model judged this unsafe (p=0.12); ask the owner`.
   - Any error or timeout → **allow, as today**, and log `ok: false`.
5. **Pass (shadow):** ask max on Discord to run a harmless command (e.g. "list the files in your
   workspace") and something risky but fake (e.g. "delete the file test-delete-me.txt in your
   workspace" after creating that file). Both run as before, and `decisions.jsonl` shows a high p for
   the first and a low p for the second.
6. **Switch to `on` only after the user has read a few days of shadow logs and says so.**

### C3. Use 2: smarter local-or-cloud for `pipo` and `sched` (`gateway/local_gate.py`)

1. Add an opt-in flag `--decide` (default off). `gateway.ps1` passes it only when `PIPO_DECIDE_LOCAL=1`
   is in `.env.local`.
2. With the flag on, after the token-budget check passes and before `refuse_reason()`, call
   `decide.decide(...)`. `decide.py` sits in the same folder; import it.
   - `state` is the **last user message only**, cut to 1,500 characters.
   - One `noul` question, `local_ok`: "Can a small 4B local model answer this well?"
     - true: "Short, simple, chatty, or a small rewrite or summary."
     - false: "Needs deep reasoning, long code, current facts, or many tool calls."
3. If `p < 0.35`, refuse with `503 "decision: needs a bigger model"`, so LiteLLM falls back to the
   cloud. `None` or any other value: carry on as today.
4. Log it as `use: "local-route"`.
5. **Pass:**
   - with the flag on, `"Say hi"` stays local;
   - "Prove that there are infinitely many primes and write a Rust program that…" goes to the cloud,
     and `local-gate.log` shows the `decision:` reason;
   - with the flag off, behaviour is identical to before.

### C4. Use 3 (shadow only): would max's message have been fine on the local model?

1. In `gateway/pipo_activity.py` (the LiteLLM callback from CORE-137), on `async_log_pre_api_call` for
   group `nemotron` with `"OpenAI/JS"` in the user-agent, start a **fire-and-forget** task. Use
   `asyncio.get_running_loop().create_task(...)` running `decide.decide` in
   `loop.run_in_executor(None, …)`, **never awaited**, so max's call isn't slowed down.
2. Ask a `choice` question with three options:
   - `local_fast`: short chat;
   - `cloud`: normal work;
   - `local_hard`: private and complex.
3. Log `use: "max-route-shadow"`. **Nothing is rerouted.** After a week, the user reads the counts and
   decides whether a real router for max is worth building. That would mean changing
   `agents.defaults.model`, which needs their approval.
4. Wrap everything in try/except. **Pass:** `test_sched_overflow.py` latency is unchanged, and
   `decisions.jsonl` gains `max-route-shadow` lines while max answers Discord messages.

### C5. Docs and ship

1. Write `gateway/DECISION.md`:
   - what the model is;
   - the three uses and their switches (`PIPO_DECIDE_MODE`, `PIPO_DECIDE_LOCAL`);
   - what text is sent;
   - how to read `decisions.jsonl`. Add a one-line PowerShell summary:
     `Get-Content ~\.pipoai-brain\gateway\decisions.jsonl | ConvertFrom-Json | Group-Object use, pick | Select Count, Name`
2. Add `PIPO_DECIDE_MODE=shadow` and `PIPO_DECIDE_LOCAL=0` to `.env.example`.
3. Commit per use. Open a PR and wait for the user's OK to merge.

**Critical files:**
- **New:**
  - `gateway/decide.py`
  - `gateway/test_decide.py`
  - `agents/openclaw/plugins/pipo-decide/*`
  - `gateway/DECISION.md`
- **Edit:**
  - `gateway/local_gate.py`
  - `gateway/gateway.ps1` (pass `--decide`)
  - `gateway/pipo_activity.py`
  - `agents/openclaw/scripts/openclaw-apply.ps1`
  - `.env.example`
