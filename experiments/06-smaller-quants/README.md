# Experiment 6: smaller quantizations

**Status:** in progress since 2026-12-05. Candidates picked; waiting on your OK to download.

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

## Results
Not run yet.
