# Experiment 7: LittleBit sub-1-bit models

**Status:** reviewed on 2026-12-05. **Parked: the llama.cpp patch is small and safe, but no published checkpoint is worth running here.** Nothing was built or downloaded. Revisit when a properly trained, larger checkpoint is published (see [Review](#review-2026-12-05)).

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

## Review (2026-12-05)
Step 1 of the plan: read the code and the checkpoints before building or downloading anything.

### The patch: safe, small, works on our backends
[`patches/littlebit-q1_0.diff`](https://github.com/luben93/littlebit-llamacpp/blob/main/patches/littlebit-q1_0.diff) in luben93/littlebit-llamacpp (MIT) is about 76 lines across three files (`llama-model.h`, `llama-model.cpp`, `llama-graph.cpp`):
- **Loader:** when a layer's `<name>.weight` is missing but `<name>.lb_u` exists, it loads `lb_u` / `lb_v` / `lb_g` (plus `_r` for the residual path) instead. It checks ranks and shapes, and refuses unknown `littlebit.format_version` values.
- **Graph:** in `build_lora_mm`, a factorised layer becomes one element-wise multiply plus two matrix multiplies per path.
- **No new kernels:** both matrix multiplies use llama.cpp's existing 1-bit `Q1_0` type, which already has CPU and CUDA kernels.
- **Nothing risky:** no network access, file writes or process launches. It only touches the model loading path.
- **Fit for our build:** it's written against llama.cpp `9183a55` (2026-11-14), close to our b12973, so it should apply with little or no fixing. Only the Qwen3 architecture has been tested.
- **Independent checks:** two other implementations (GeniusDevam/littlebit-gguf, ScarionWorkspace/littlebit-gguf) give identical perplexity on the same file.

### The checkpoints: none is usable
| Checkpoint | What it really is | Verdict |
|---|---|---|
| `LittleBitLLM/littlebit-qwen3-8b-0.55bpw` | The patch author's own test model, 1.3–1.5 GB as GGUF. WikiText-2 perplexity **22.3**, against 8.8 for normal Qwen3-8B Q4_K_M. A normal **Qwen3-1.7B Q4_K_M** of the same file size scores **15.0** and generates 2x faster. The model card reports ARC-Challenge below chance. The author calls it "a demonstration of the format, not a usable model". | worse than a tiny normal model |
| `LittleBitLLM/littlebit-qwen3-4b-gguf` | Its files are 2.3 GB (Q4_K_M) to 4 GB (Q8_0), the size of an ordinary 4B quant, so no sub-1-bit saving. | no gain over our fast Qwen3.5-4B (2.6 GB) |
| `Haverbex/Qwen3.8-27B-LittleBit-0.55bit` | 22.5 GB of safetensors with a custom Python loader; no GGUF and no packed kernel. Only the MLP layers are compressed, with **zero training steps**. Its own card says it answers "A" to all 346 test questions, and its perplexity went from 8.7 to **32,013**. The base model is an "uncensored" fine-tune, and the card warns that the absence of a backdoor is unverified. | broken; not for us |

### Verdict
- **The method's promise needs training we can't do:** a big model trained into a tiny file that fits in 4 GB of VRAM. Every published checkpoint either skipped that training or got too little of it.
- **Today, normal quants win:** a standard quantization of a smaller model beats a LittleBit file of the same size on quality and speed. Experiment 6 just showed lower-bit normal quants work well here.
- **Parked:** no build and no download.
- **Revisit if** Samsung or another group publishes a fully trained LittleBit checkpoint of a 14B+ model (ideally MoE) whose quality is close to a normal Q4. The patch can then be built the same way as experiment 5.
