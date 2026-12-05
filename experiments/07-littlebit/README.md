# Experiment 7: LittleBit sub-1-bit models

**Status:** planned (after experiment 6).

**Question:** can a LittleBit model (0.1–0.55 bits per weight) run here through a patched llama.cpp, and is it fast and good enough to beat the fast or hard model on some tasks?

## Background
LittleBit (NeurIPS 2025, [arXiv 2506.13771](https://arxiv.org/abs/2506.13771)) and LittleBit-2 (ICML 2026, [arXiv 2603.00042](https://arxiv.org/abs/2603.00042)) are from Samsung Research. Code: [SamsungLabs/LittleBit](https://github.com/SamsungLabs/LittleBit).
- **How it works:** each weight matrix is approximated as the product of two thin matrices whose values are only +1 or −1. Small 16-bit scales are kept for rows, columns and each latent dimension, plus a second residual path that corrects the first one's errors. LittleBit-2 adds an SVD start and a rotation (joint ITQ) that pushes values away from zero before binarizing.
- **Size:** for comparison, our current Q4 files use about 4.5 bits per weight. At 0.55 bits, a 27B model is about 2 GB.
- **License:** CC BY-NC (non-commercial). Personal use only.
- **Making new ones needs GPU training.** That's not possible on an RTX 3050, so we can only use checkpoints others have published.

Source of the idea: Better Stack short "Samsung Found a Way to Store AI in 0.1 Bits Per Weight" (2026-11-19).

## Why it matters here
Generation speed here depends on how many bytes are read per token. Experiments 1–5 showed the SSD is the limit. A model small enough to live entirely in the 4 GB of VRAM never touches the SSD at all.

## What exists (checked 2026-12-05)
- **Unofficial llama.cpp patches:** [luben93/littlebit-llamacpp](https://github.com/luben93/littlebit-llamacpp), from [llama.cpp discussion #32671](https://github.com/ggml-org/llama.cpp/discussions/32671). Not merged into llama.cpp. GPU (CUDA) support not checked yet.
- **Published checkpoints, all community uploads:**
  - `LittleBitLLM/littlebit-qwen3-8b-0.55bpw` (safetensors)
  - `LittleBitLLM/littlebit-qwen3-4b-gguf`
  - `Haverbex/Qwen3.8-27B-LittleBit-0.55bit`
- **No MoE checkpoints:** nothing for Qwen3.6-35B-A3B or Qwen3-Coder-30B-A3B, so it can't replace the hard or code model directly.

## Plan
1. **Read before running:** read the community patch in full before building anything. It's third-party code, so it gets reviewed first.
2. **Build:** build it beside the official server folder, the same way as experiment 5 (`work/`, git-ignored). The official folder stays untouched.
3. **Download:** get the 4B GGUF first to prove the runtime works. Then get the 27B (about 2 GB, fits in VRAM). Each download needs your OK first (file, source and size).
4. **Speed:** prompt and generation tok/s, 3 runs each, compared with the fast model (Qwen3.5-4B) and the hard model.
5. **Quality:** the same real tasks as experiment 6, plus OpenClaw's tool-call gate (the fast tier needed 6/6).
6. **Decide:** add it as a tier only if it clearly beats an existing one on speed at acceptable quality.

## Risks
- **Unreviewed code:** the patch is a third-party fork; reading it is step 1.
- **Quality loss:** 0.55 bits loses quality even in the papers, and these are smaller dense models.
- **Maintenance:** like experiment 5, every llama.cpp upgrade needs the patch re-applied.

## Results
Not run yet.
