# Plan: CORE-130: Free Kaggle/Colab GPUs: test if they're worth it

Part E of the CORE-122 plan set (`.plans/REMOTEACCESS.md`, `PIPBRAIN.md`, `DECISION.md`, `HARNESS.md`, `FREEGPUS.md`). Order: A → B → C → D; E any time.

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

Kaggle and Google Colab lend a free GPU for a few hours at a time: an NVIDIA T4 with 16 GB, sometimes a
P100 on Kaggle. The laptop has 4 GB of VRAM, so the hard model (Qwen3.6-35B-A3B, 12.3 GB) streams from
the SSD at only about 1.8–3.4 tok/s (`Pipopiler/scripts/config.ps1` notes, experiment 6).

**The user's choice:** **first test whether it's worth it.**
- Measure on each site.
- Write a yes/no report.
- Change nothing in PipoAI yet.

**The user runs the notebooks;** they need the user's own Kaggle and Google sign-ins. The executor
prepares everything else.

## Steps (branch `research/free-gpus`, folder `experiments/08-free-gpus/`)

### E1. Desk research → `experiments/08-free-gpus/RESEARCH.md`

Use web search. Cite a source URL for every number. Cover, for **Kaggle** and **Colab (free tier)**:
- the GPU type;
- the weekly or daily quota;
- the maximum session length;
- the idle timeout;
- whether the internet is reachable from the notebook;
- disk space;
- whether a model download of about 13 GB is practical (speed and disk);
- **the terms on running a server or tunnel from the notebook**. Colab's free tier restricts some
  remote uses: quote the current rule and its URL.

End with a table that has one row per site.

Also note that **Nemotron 3.5 Decision can't run on a T4** (it needs Ampere or newer), so Part C uses the
hosted API.

### E2. Two notebooks

Create `experiments/08-free-gpus/kaggle_bench.ipynb` and `colab_bench.ipynb`. They're the same, apart
from the setup cell. **Every cell has a Markdown note that explains it in plain words.**

1. **Check the GPU:** run `nvidia-smi` and print the name and memory.
2. **Get llama.cpp:** download the official Linux CUDA build of the **same release** PipoAI uses,
   `b12973` (`Pipopiler/scripts/config.ps1`, `LlamaBuild`), from the ggml-org/llama.cpp GitHub
   releases. If there's no Linux CUDA binary, build it from source with `-DGGML_CUDA=ON`; time the build.
3. **Get the models,** with `huggingface_hub` `hf_hub_download`, using the same repos and files as
   `config.ps1`:
   - hard: `unsloth/Qwen3.6-35B-A3B-GGUF` / `Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf`;
   - code: `unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF` / `Qwen3-Coder-30B-A3B-Instruct-UD-IQ3_XXS.gguf`.

   Print how long each download took.
4. **Benchmark:** `llama-bench -m <file> -ngl 99 -p 512 -n 128` for each model. Record the prompt and
   generation tok/s.
5. **Quality check:** run the experiment-6 question set, the same 6 reasoning and 4 tool-call prompts.
   Copy them from `experiments/06-smaller-quants/`; check the folder for the exact prompt file. Run them
   through `llama-server` on the notebook's localhost and record pass or fail the same way experiment 6
   did.
6. **Results cell:** write `results-<site>.json` with:
   - the GPU;
   - the setup minutes;
   - the download minutes;
   - tok/s per model;
   - the pass counts;
   - the session limits observed.

   Tell the user to download it.

Don't put any secret or token in a notebook. If a Hugging Face token is needed, the notebook reads it
from Kaggle Secrets or Colab's `userdata`, and the instructions say so.

### E3. The user runs them

Give the user a short guide in `experiments/08-free-gpus/README.md`:
- **Kaggle:** create a notebook, turn on GPU T4, turn the internet on, upload the `.ipynb`, Run All.
- **Colab:** open the `.ipynb`, set the runtime to T4 GPU, Run All.
- Then save the two `results-*.json` files into the folder.

### E4. Report: `experiments/08-free-gpus/REPORT.md`

1. A table: laptop vs Kaggle vs Colab, with tok/s (prompt and generation) per model, setup plus
   download minutes, and usable hours per week.
2. **Verdict:** worth it or not, and for what.
3. **Rule of thumb:** worth it only if generation is at least 5× the laptop's **and** setup plus
   download is 15 minutes or less **and** the terms allow serving it to PipoAI.
4. **If worth it,** sketch the next step in a short paragraph (no build): a gateway group pointed at a
   tunnel from the notebook, available only while a session runs.

Commit the folder and open a PR. Ask before updating Velo CORE-130.
