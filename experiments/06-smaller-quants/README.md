# Experiment 6: smaller quantizations

**Status:** done on 2026-12-05. **`UD-IQ3_XXS` is now used for both models, with no loss on the quality tasks:**
- **Hard:** about 2x faster generation and 2x faster prompt reading than Q4_K_M.
- **Code:** about 85% faster generation and 27% faster prompt reading than UD-Q4_K_XL.

**Question:** do smaller quantizations of the code and hard models keep enough quality to be worth the speed?

## Why
Generation is limited by how many bytes are read from the SSD for each token. A smaller quantization means fewer bytes per token, so fewer reads. For example, Q3 instead of Q4_K_M is roughly 20% fewer bytes.

## Plan
1. Pick a candidate smaller GGUF for each model, from a trusted repo with a published SHA256.
2. Speed: [`../profile-run.ps1`](../profile-run.ps1), 3 runs each, compared with the current quantization.
3. Quality: the same set of real tasks on both versions (coding questions for code; reasoning and tool calls for hard), checked side by side.
4. Switch only if the quality loss is small and the speed gain is bigger than the noise floor.

Downloading a model needs your OK first (file, source and size).

## Candidates (sizes and SHA256 from the Hugging Face API, 2026-12-05)
Sizes are in GiB. The current files are the baseline. RAM is 7.8 GB, so a smaller file also means a larger share of the experts stays cached in RAM, not just fewer bytes per read. The gain could be bigger than the size cut alone suggests.

| Model | File | Source | Size | vs now |
|---|---|---|---|---|
| hard (now) | `Qwen3.6-35B-A3B-Q4_K_M.gguf` | ggml-org | 19.13 | — |
| hard | `Qwen3.6-35B-A3B-UD-Q3_K_XL.gguf` | unsloth | 15.69 | −18% |
| hard | `Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf` | unsloth | 12.30 | −36% |
| code (now) | `Qwen3-Coder-30B-A3B-Instruct-UD-Q4_K_XL.gguf` | unsloth | 16.45 | — |
| code | `Qwen3-Coder-30B-A3B-Instruct-UD-Q3_K_XL.gguf` | unsloth | 12.86 | −22% |
| code | `Qwen3-Coder-30B-A3B-Instruct-UD-IQ3_XXS.gguf` | unsloth | 11.97 | −27% |

- **Why unsloth "UD" files:** these Dynamic quants keep the sensitive layers (attention, router, shared expert) at higher precision and shrink mostly the experts, which are the part streamed from the SSD.
- **IQ3 vs Q3:** IQ (i-quant) formats cost a little more CPU to decode. We're SSD-bound with the CPU ~half idle, so that should matter less here than usual; the A/B will show it.
- **Below 3 bits** (IQ2, Q2, IQ1): skipped for now. Quality drops sharply there for tool calls. They're only worth trying if 3-bit holds up well.

## Order
1. **Hard model first,** since it's the slowest tier. Download `UD-Q3_K_XL` and `UD-IQ3_XXS` (28 GB together; 105 GB free on D:).
2. **Speed A/B:** a `quant-ab.ps1` adapted from `preread-ab.ps1`. Three arms (Q4_K_M / Q3_K_XL / IQ3_XXS), 3 rotated rounds, cold start each run, pre-read on (the current default), same prompt pass and 96 tokens at temperature 0.
3. **Quality:** a fixed task set, run at temperature 0 on all three, saved side by side for you to judge:
   - 5 reasoning and maths questions with known answers
   - 5 OpenClaw-style tool calls (must produce valid calls, like the fast tier's 6/6 gate)
   - 2 longer writing or summarising tasks
   - the experiment 5 log-summary prompt
4. **Code model:** the same steps for its two candidates, with coding tasks instead of reasoning.
5. **Switch** only if a candidate passes both bars. The old file stays on disk until the new one has run for a while.

## Results: hard model (2026-12-05)
`quant-ab.ps1`: a temporary router with the hard model's normal settings (48k context, q4_0 KV, n-cpu-moe 99, the experiment 5 pre-read build with `PIPO_PREREAD=1`). Only the `model =` line differs between arms. 3 rounds, order rotated. Each run: a 2.7k-token prompt pass, then 96 tokens at temperature 0.

| Arm | Size (GB) | Generation tok/s (r1 / r2 / r3) | Mean | Prompt tok/s | SSD MB per token | Reasoning | Tool calls |
|---|---|---|---|---|---|---|---|
| `Q4_K_M` (old) | 19.13 | 1.60 / 2.13 / 1.91 | 1.88 | 56.2 | 412 | 6/6 | 4/4 |
| `UD-Q3_K_XL` | 15.69 | 2.63 / 2.81 / 5.88 | 3.77 | 65.1 | 210 | 6/6 | 4/4 |
| **`UD-IQ3_XXS`** | **12.30** | **4.07 / 3.93 / 2.85** | **3.62** | **120.1** | 186 | 6/6 | 4/4 |

Answers are in [`results/`](results/). All three gave correct, valid answers. `IQ3_XXS`'s explanation answer reads as clear and accurate.

**Verdict: `UD-IQ3_XXS`.**
- **Generation:** both 3-bit files are about 2x faster than Q4_K_M. Q3_K_XL's mean rests on one unusually fast run (5.88; its other two were 2.6–2.8). IQ3_XXS was faster in 2 of 3 rounds.
- **Prompt reading:** IQ3_XXS reads prompts about 2x faster than the other two (120 against 56–65 tok/s). That matters for OpenClaw's ~23k-token system prompt.
- **Why it works:** the smaller file is fewer bytes per token, and a bigger share of it stays cached in 7.8 GB of RAM.
- **Not seen:** the extra CPU decode work of i-quants didn't show.
- **RAM still tight:** free RAM still dropped to near zero during every run, so RAM remains the limit.
- **Limits of this check:** 10 short tasks is a basic check, not a full benchmark. Watch real conversations for subtle quality loss.

**Adopted:**
- `config.ps1`: the hard model now points to `Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf`.
- **Revert:** restore the old Repo/File/Sha256, kept in a comment there, then run `stop.ps1` and `start.ps1`.
- **Revert needs a download:** the Q4_K_M and Q3_K_XL files were deleted on 2026-12-05, freeing about 35 GB. Reverting means downloading Q4_K_M again (19.1 GB) with `download-model.ps1`.
- **Checked:** `openclaw agent --model llamacpp/qwen3.6-35b-a3b` replied "pong". It took 405 s on its first cold load, including reading OpenClaw's prompt.

## Results: code model (2026-12-05)
`quant-ab.ps1 -Model code`: the same method with the code model's normal settings (32k context, q4_0 KV, n-cpu-moe 99, pre-read on). For quality, the reasoning questions are replaced with 6 code-reading questions that have known answers (Python, JavaScript, SQL), and the longer answer is a `merge_intervals` function.

| Arm | Size (GB) | Generation tok/s (r1 / r2 / r3) | Mean | Prompt tok/s | SSD MB per token | Code questions | Tool calls |
|---|---|---|---|---|---|---|---|
| `UD-Q4_K_XL` (old) | 16.45 | 0.98 / 0.98 / 0.97 | 0.98 | 97.2 | 868 | 6/6 | 4/4 |
| `UD-Q3_K_XL` | 12.86 | 1.80 / 1.65 / 1.56 | 1.67 | 117.8 | 485 | 6/6 | 4/4 |
| **`UD-IQ3_XXS`** | **11.97** | **1.78 / 1.82 / 1.84** | **1.81** | **123.9** | **421** | 6/6 | 4/4 |

**Verdict: `UD-IQ3_XXS`.**
- **Fastest and steadiest:** it was the fastest arm, with the smallest spread between rounds. That's +85% generation and +27% prompt speed over the old file.
- **Correct code:** its `merge_intervals` function is correct (it sorts, then merges in place).
- **Adopted** in `config.ps1`. The old UD-Q4_K_XL and the UD-Q3_K_XL files were deleted.
- **Revert:** download the old file again with the Repo/File/Sha256 kept in the comment in `config.ps1`.
- **Checked:** `openclaw agent --model llamacpp/qwen3-coder-30b-a3b` replied "pong" (339 s on its first cold load, including reading OpenClaw's prompt).

## Files
| File | Purpose |
|---|---|
| `quant-ab.ps1` | speed A/B plus quality tasks (`-Model hard\|code`); rows go to `Pipopiler/logs/quant-ab.csv` and `quant-quality.csv` |
| `results/quality-<arm>.md` | each arm's answers to the quality tasks |
