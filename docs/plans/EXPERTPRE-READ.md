# Plan: experiment 5, router-aware expert pre-read

## Context
Experiments 1–4 showed the hard model (Qwen3.6-35B-A3B, now 48k + q4_0 KV) is limited by the SSD, not the CPU:
- While generating, the SSD is 100% busy and the CPU sits at ~43%.
- Windows loads the experts on demand in ~38 KB page faults. This drive tops out at ~720 MB/s for small random reads, but gives 1.6–1.8 GB/s for reads of 1 MB or more (experiment 2).

**The fix:** right after llama.cpp's router picks a layer's 8 experts, ask Windows to load exactly those experts' weight blocks in large pieces.

You decided:
- **Version 1 is same-layer only**, with no next-layer guessing.
- **Success bar:** any gain clearly above the run-to-run spread, with identical output tokens and prompt speed no worse.
- **Toolchain:** Visual Studio 2026 Build Tools, which you install yourself.

## Facts this plan rests on (checked)
- **The CPU backend is a separate file that the server loads at startup.** Our b12973 build loads `ggml-cpu-icelake.dll`: all three running servers (router, model child, embeddings) have it loaded.
- **The expert maths runs in `ggml_compute_forward_mul_mat_id`** in `ggml/src/ggml-cpu/ggml-cpu.c`, at b12973.
  - Inside its `if (ith == 0)` block, thread 0 groups rows by expert into `matrix_row_counts[n_as]`.
  - Expert `e`'s weights are one contiguous block at `(char*)src0->data + e*nb02`, `nb02` bytes long (~0.6 MB per expert per tensor).
  - With `--no-repack` and `n-cpu-moe 99`, `src0->data` points into the memory-mapped GGUF.
- **How the official CPU files are built** (release.yml, `windows-cpu` job):
  - Toolchain: VS 2026 `vcvarsall`, LLVM clang through `cmake/x64-windows-llvm.cmake`, Ninja Multi-Config.
  - Flags: `-DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON -DGGML_OPENMP=ON -DGGML_OPENMP_FETCH=ON`.
- **The prompt pass probably won't be affected.** For big batches llama.cpp usually runs the expert maths on the GPU, so the CPU hook mostly fires during generation, which is the slow part.
- **`start.ps1` launches servers through `Win32_Process.Create` (WMI),** so they don't inherit the caller's environment variables. The on/off switch has to be set inside the `cmd.exe /c` command line (`set PIPO_PREREAD=1&& ...`).

## Steps

### 0. You: install the toolchain
Download `vs_BuildTools.exe` (5.7 MB, https://aka.ms/vs/stable/vs_buildtools.exe), then run in an admin PowerShell:
```
& "$env:USERPROFILE\Downloads\vs_BuildTools.exe" --installPath D:\Programs\VSBuildTools --path cache=D:\Programs\VSCache --path shared=D:\Programs\VSShared --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended --add Microsoft.VisualStudio.Component.VC.Llvm.Clang --add Microsoft.VisualStudio.Component.VC.Llvm.ClangToolset --passive --wait
```
I then check that `vcvarsall.bat`, `clang`, `cmake` and `ninja` all work.

### 1. Get the source (git-ignored)
- `git clone --depth 1 --branch b12973 https://github.com/ggml-org/llama.cpp experiments/05-expert-preread/work/llama.cpp`
- Add `experiments/05-expert-preread/work/` to `.gitignore`.

### 2. The patch: `experiments/05-expert-preread/preread.patch`
In `ggml-cpu.c`, inside `ggml_compute_forward_mul_mat_id`'s `if (ith == 0)` block, after the grouping loop, Windows only (`#ifdef _WIN32`):
- **Switch:** `PIPO_PREREAD` is read once with `getenv`. The pre-read is on only when it's `1`.
- **Ranges:** collect `{src0->data + e*nb02, nb02}` for each expert with `matrix_row_counts[e] > 0`.
  - If more than 64 experts are used (big batches), use one range for the whole tensor instead (`nb02*n_as`).
- **Call:** `PrefetchVirtualMemory(GetCurrentProcess(), n, ranges, 0)`. It's asynchronous and its result is ignored, since it's only a hint. Compute threads that touch pages still being read wait for those large reads instead of starting new small ones.
- **Debug counter:** if `PIPO_PREREAD_LOG=1`, print the call count and bytes requested to stderr every 1000 calls, to prove the hook fires.

The patch is kept as a diff against b12973 and applied by the build script.

### 3. Build: `experiments/05-expert-preread/build.ps1`
1. `vcvarsall x64`, then put the VS LLVM bin folder on PATH.
2. Apply `preread.patch`.
3. CMake configure with the official flags above. Build only the `ggml-cpu-icelake` target, plus libomp if it builds separately.
4. Make a side-by-side server folder: copy `Pipopiler/bin/llama-b12973/` to `Pipopiler/bin/llama-b12973-preread/` (git-ignored like `bin/`), then drop in our `ggml-cpu-icelake.dll`.
   - Copy our `libomp.dll` too, only if the check in step 4 needs it.
   - This way no file a running server has loaded is ever overwritten. The official folder stays untouched.

### 4. Checks before any A/B
- **Sanity:** the patched folder with `PIPO_PREREAD=0` against the official folder should give the same generation speed (within noise) and identical output. This shows our build matches the official one.
- **Correctness:** at temperature 0, the same prompt with `PIPO_PREREAD=1` and `=0` must give identical text.
- **Hook fires:** with `PIPO_PREREAD_LOG=1`, the counter shows calls and bytes during generation.

### 5. A/B: `experiments/05-expert-preread/preread-ab.ps1`
Reuse `experiments/04-ram-headroom/ram-ab.ps1`: its temporary-router launch, `Stop-Router`, request loop and the `finally` block that restores the normal router.
- **Three arms:**
  - `official`: the official folder.
  - `preread-off`: the patched folder with `set PIPO_PREREAD=0&&`.
  - `preread-on`: the patched folder with `set PIPO_PREREAD=1&&`.
- **Order:** rotated, at least 3 rounds per arm. A router restart before each run means a cold model each time.
- **Each run:** a 2.7k-token prompt pass, then 96 tokens at temperature 0.
- **Recorded:** generation and prompt tok/s, SSD MB per token, average read size (`Disk Read Bytes/sec ÷ Disk Reads/sec`), page-ins/sec, lowest free RAM, and a hash of the output text.
- Rows go to `Pipopiler/logs/preread-ab.csv`.

### 6. Decide (your bar A), then wire it in only if it passes
**If it passes:**
- `Pipopiler/scripts/config.ps1`: `ServerExe` points to the `-preread` folder, plus a new `PreRead = $true`.
- `Pipopiler/scripts/start.ps1`: `Start-Detached` prepends `set PIPO_PREREAD=1&&` when `PreRead` is on. That covers both the router and the embeddings server; the hook never fires for the dense embeddings model.
- Restart the router and embeddings server, then run an end-to-end `openclaw agent` check.
- **Revert:** point `ServerExe` back and set `PreRead = $false`.

**If it fails:** nothing changes, and the result is written up as "no gain".

### 7. Docs, send, commit
- **Write the spec and results** in `experiments/05-expert-preread/README.md`: the design above, the numbers, the verdict, and how to rebuild for a newer llama.cpp version.
- **Update the docs:** the `experiments/README.md` status, the Pipopiler README if it's adopted, and ROUTER.md step 7.
- **Send the changed files to you, then commit and push.** Only the patch, scripts and docs are committed; the source tree and built files are not.

## Files
- **New, in `experiments/05-expert-preread/`:** `preread.patch`, `build.ps1`, `preread-ab.ps1`, README rewrite.
- **Edited:** `.gitignore` (`work/`).
- **Only if adopted:** `Pipopiler/scripts/config.ps1`, `Pipopiler/scripts/start.ps1`, `Pipopiler/README.md`.
- **Reused:** `ram-ab.ps1`'s router A/B pattern, and `profile-run.ps1`'s counter sampling.

## Verification
1. **Toolchain:** `clang --version`, `cmake --version` and `ninja --version` all work under vcvars.
2. **Build:** `ggml-cpu-icelake.dll` is built, and a server started from the `-preread` folder loads it (checked through the process's loaded modules).
3. **Sanity, correctness and hook checks** from step 4 all pass.
4. **A/B table:** filled in with per-round numbers and the spread. The verdict is judged by your bar: faster than the spread, identical output, prompt speed no worse.
5. **Afterwards:**
   - The normal router is back, the fast model and its prompt cache are restored, and max replies on Telegram/Discord.
   - If adopted: `openclaw agent --model llamacpp/qwen3.6-35b-a3b -m "Reply with just: pong"` works.

## Risks
- **libomp mismatch** between our build and the shipped `libomp.dll`. Step 4's sanity check catches it; if needed, the `-preread` folder gets our own libomp.
- **Windows reads the ranges in smaller pieces than hoped.** Step 5 measures the average read size directly, so we'd see it. That would be a "no gain" verdict, not a breakage.
- **Maintenance:** every llama.cpp upgrade needs a rebuild through `build.ps1`, or we drop back to the official folder.
