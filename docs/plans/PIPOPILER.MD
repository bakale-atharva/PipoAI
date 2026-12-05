# Plan: Pipopiler — stream a ~30B MoE model from the D: SSD for OpenClaw

## Context
The current setup barely works: qwen3.5-4b at 64k context with lean mode takes about 60 s per reply.

**Hardware**
- 7.8 GB RAM and an RTX 3050 with 4 GB VRAM.
- An i5-11320H with 8 threads (4 physical cores with Hyper-Threading).
- One Samsung NVMe drive. D: has 154 GB free; C: has only 4 GB.

**Goal:** a much smarter model for OpenClaw that stays local-only (a ~30B MoE with ~3B active params). Only the hot parts live in RAM/VRAM; the rest is paged from the SSD on demand.

**How it works**
- llama.cpp memory-maps the GGUF file. Windows pages weights in from D: as they're touched and evicts cold ones (mlock stays off).
- An MoE model touches only ~3B params per token, so each token reads ~1.5–2 GB, not the whole ~17 GB file.
- Dense layers and the KV cache go on the GPU. Experts stay mmapped and stream from the SSD.
- The computed KV cache of OpenClaw's ~25k-token fixed prompt is saved to D:, so a new session doesn't recompute it.

**Expected results**
- Generation: about 1–4 tok/s.
- First prompt of a fresh session: a few minutes. Later sessions are faster once the cache is restored.

You're away from the machine, so I do every step myself, including all downloads, and report the results at the end.

## Project home and layout
- **Repo:** git is initialised at `D:\PipoAI` and published as the **public** GitHub repo `PipoAI` (`gh` is logged in with the repo scope).
- **Description:** *"Local-only LLM infrastructure: streams MoE model weights from an NVMe SSD (llama.cpp mmap + expert offload + persistent KV cache) to run ~30B models on an 8 GB RAM / 4 GB VRAM laptop, served to OpenClaw."*
```
D:\PipoAI\
  .gitignore            # Pipopiler/models/, Pipopiler/kvcache/, Pipopiler/bin/, Pipopiler/logs/, *.gguf, *.bin
  README.md             # what PipoAI is; links to Pipopiler
  Pipopiler\
    README.md           # how it works, hardware, benchmark table, tuning notes, revert steps
    config.ps1          # single source of truth: model path, port 8080, ctx, NCpuMoe, threads, KV type
    download-model.ps1  # resumable download + SHA256 check into models\
    start.ps1           # launches llama-server with the streaming flags, logs to logs\
    stop.ps1
    warm-cache.ps1      # save/restore slot 0 to/from kvcache\
    bench.ps1           # timed prompt-eval + generation, disk-read + RAM/VRAM sampling
    openclaw-apply.ps1  # patches ~\.openclaw\openclaw.json in place (no secrets in repo)
    openclaw-revert.ps1 # sets model back to lmstudio/qwen3.5-4b
    install-autostart.ps1
    bin\  models\  kvcache\  logs\   (all git-ignored)
```
No secrets are committed. The gateway token and bot-token reference stay in `openclaw.json`, which is only edited in place.

## Phase 1: Repo scaffold and publish
1. Create the folders above. Write `.gitignore`, both READMEs (the purpose and plan, with the benchmark section as "TBD") and `config.ps1`.
2. Initialise git:
   - `git init -b main` in `D:\PipoAI`.
   - `git add .`, then `git commit` with the Co-Authored-By trailer.
3. Publish: `gh repo create PipoAI --public --source D:\PipoAI --remote origin --push --description "<description>"`.
4. Check:
   - `gh repo view --json visibility,description,url` shows the repo is PUBLIC and the description matches.
   - `git ls-files` lists only scripts and docs.

## Phase 2: Model download and runtime check
1. **Choose the model.** Search Hugging Face (web search or the HF API) for the current best MoE GGUF that meets all of these:
   - total params of about 30B or more, with about 3B active;
   - tool-calling and chat-template support;
   - a Q4_K_M file of at most about 20 GB.

   The Qwen3.5 / Qwen3-30B-A3B instruct family is the default, from lmstudio-community, unsloth or bartowski. Note the repo, file name, size and SHA256 from the HF API (`/api/models/<repo>/tree/main` gives the LFS oid).
2. **Download** (`download-model.ps1`):
   - Run `curl.exe -L -C - -o models\<file>.gguf https://huggingface.co/<repo>/resolve/main/<file>` in the background. It resumes after interruptions and needs about 18 GB on D:.
   - When it finishes, run `Get-FileHash -Algorithm SHA256` and compare the hash to the LFS oid. On a mismatch, delete the file and download again.
3. **Runtime:**
   - Run `llama-server.exe --help` on LM Studio's bundled build (`~\.lmstudio\extensions\backends\llama.cpp-win-x86_64-nvidia-cuda13-avx2-2.84.0\`). Check for `--n-cpu-moe`, `--slot-save-path`, `--cache-reuse` and `-fa`.
   - If any are missing, download the latest official llama.cpp Windows CUDA release zip (`llama-bXXXX-bin-win-cuda-*.zip` plus the matching cudart zip) from github.com/ggml-org/llama.cpp/releases into `bin\`. Extract it into its own folder and check `--version`.
   - Record the chosen exe path in `config.ps1`.

## Phase 3: Streaming server and tuning
1. **Free RAM:**
   - `lms unload qwen3.5-4b`. The 84 MB embedding model stays loaded.
   - Turn off JIT auto-load in LM Studio's server settings. If that file isn't writable safely, I'll note it as a manual step for you.
   - Confirm Ollama has nothing loaded.
   - Record free RAM before and after.
2. **`start.ps1`** builds this command from `config.ps1`:
   ```
   llama-server -m models\<file>.gguf --host 127.0.0.1 --port 8080
     -ngl 99 --n-cpu-moe <N>         # dense on GPU, experts mmapped from SSD
     -c 65536 -np 1 -fa on -ctk q8_0 -ctv q8_0
     -b 2048 -ub 2048 -t <T> -tb 8 --cache-reuse 256 --jinja
     --slot-save-path D:\PipoAI\Pipopiler\kvcache --metrics
     # mmap on (default); never --mlock / --no-mmap
   ```
   It writes stdout and stderr to `logs\server-<date>.log` and waits for `/health` to report ok.
3. **Tuning loop** (`bench.ps1`, a fixed ~2k-token prompt plus 128 generated tokens):
   - Start with N = the total layer count, so all experts are on CPU. Lower N in steps of 4 while `nvidia-smi` shows less than about 3.6 GB VRAM used. If VRAM is short, switch the KV cache to q4_0.
   - Test threads T = 4, 6 and 8 and keep the fastest for generation.
   - For each config, log prompt tok/s and gen tok/s from the server timings, the peak of `\PhysicalDisk(_Total)\Disk Read Bytes/sec`, free RAM and VRAM.
4. Write the winning values to `config.ps1` and the results table to `Pipopiler\README.md`. Commit and push.
5. **Gate:** if generation is under about 1 tok/s, try the Q3_K_M quant or a smaller-active MoE before Phase 4.

## Phase 4: OpenClaw integration
1. **`openclaw-apply.ps1`:**
   - Reads `~\.openclaw\openclaw.json` (JSON parse, no regex).
   - Adds `models.providers.llamacpp`: `{baseUrl: "http://127.0.0.1:8080/v1", api: "openai-completions", apiKey: "local", models: [{id, name, reasoning, input:["text"], contextWindow: 65536, contextTokens: 56000, maxTokens: 4096, compat:{supportsTools:true}, cost 0}]}`.
   - Adds `agents.defaults.models["llamacpp/<id>"] = {agentRuntime:{id:"openclaw"}}`.
   - Sets `agents.defaults.model = "llamacpp/<id>"` and `agents.defaults.timeoutSeconds = 1800`.
   - Keeps `localModelLean: true`. The lmstudio provider and memory embeddings stay unchanged.
   - Saves the file. Then it validates the config with openclaw's config validate and restarts the gateway with `openclaw gateway restart`.
2. **Smoke test:** `openclaw agent --session-id diag-moe -m "Reply with just: pong" --timeout 1800`. Record the time.
3. **Tool test:** a message that needs one tool call (for example "what files are in your workspace?"). This confirms the chat template handles tools.
4. **Telegram:** I can't send Telegram messages for you. I'll check the gateway log for errors and leave `/new` plus a test message as your step.

## Phase 5: Prompt-cache persistence and autostart
1. After the Phase 4 smoke test fills slot 0, `warm-cache.ps1 -Save` runs `POST /slots/0?action=save {"filename":"openclaw-prefix.bin"}`.
2. `warm-cache.ps1 -Restore` runs `POST /slots/0?action=restore` after boot. Measure: a second fresh session with and without the restore, and record both times in the README.
3. `install-autostart.ps1` puts a `.cmd` in the Startup folder (the same mechanism the OpenClaw gateway uses). It runs `start.ps1`, waits for health, then runs `warm-cache.ps1 -Restore`.
4. Final commit and push: the scripts, the tuned config and the README with real numbers.

## Phase 6 (optional, decided from Phase 3–5 numbers): knowledge graph
A knowledge graph doesn't make the weights stream faster. Its value is keeping the prompt small, because facts get retrieved on demand instead of riding along in history. That matters here since prompt eval is the slowest part.
- OpenClaw's built-in memory search (nomic embeddings) comes first.
- Add a graph (a local SQLite or graph-memory MCP server under `Pipopiler\memory\`, exposed as a tool) only if sessions routinely grow past about 30k tokens.

## Verification (end to end)
- **Speed:** the `bench.ps1` table shows generation at 1 tok/s or more, with disk reads rising during generation (proof of streaming) and free RAM above about 300 MB.
- **Agent:** `openclaw agent` returns "pong", and the tool-call test succeeds.
- **Cache:** with the slot restored, a fresh session's first reply is measurably faster.
- **Repo:**
  - `gh repo view` shows the repo as PUBLIC, with the correct description.
  - `git ls-files` contains no `.gguf` file and no tokens.
  - `git grep -i token` shows no secrets.

## Fallbacks and revert
- **Slow generation:** use Q3_K_M or a smaller-active MoE. **Slow prompt eval:** lower `contextTokens`.
- **Revert:** `openclaw-revert.ps1` sets the model back to `lmstudio/qwen3.5-4b`, then `lms load qwen3.5-4b` and restart the gateway.
