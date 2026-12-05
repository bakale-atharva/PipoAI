# Experiment 6: smaller quantizations

**Status:** planned (after experiment 5).

**Question:** do smaller quantizations of the code and hard models keep enough quality to be worth the speed?

## Why
Generation is limited by how many bytes are read from the SSD for each token. A smaller quantization means fewer bytes per token, so fewer reads. For example, Q3 instead of Q4_K_M is roughly 20% fewer bytes.

## Plan
1. Pick a candidate smaller GGUF for each model, from a trusted repo with a published SHA256.
2. Speed: [`../profile-run.ps1`](../profile-run.ps1), 3 runs each, compared with the current quantization.
3. Quality: the same set of real tasks on both versions (coding questions for code; reasoning and tool calls for hard), checked side by side.
4. Switch only if the quality loss is small and the speed gain is bigger than the noise floor.

Downloading a model needs your OK first (file, source and size).

## Results
Not run yet.
