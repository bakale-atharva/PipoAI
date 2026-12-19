# Experiment 8 Desk Research: Free Kaggle & Colab GPUs

**Goal:** Assess whether free-tier **Kaggle** or **Google Colab** GPU sessions are practical and policy-compliant for running PipoAI's local hard (`Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf`, 12.30 GiB) and code (`Qwen3-Coder-30B-A3B-Instruct-UD-IQ3_XXS.gguf`, 11.97 GiB) models instead of SSD-streaming on the 4 GB laptop.

> **Important constraint for Part C (`feat/decision`):** **NVIDIA Nemotron 3.5 Decision 8B** (`nvidia/nemotron-3.5-decision-8b`) **cannot run on a T4 GPU**. T4 is Turing architecture (compute capability 7.5, 16 GB VRAM), whereas Nemotron 3.5 Decision 8B requires an **Ampere (compute capability 8.0+) or newer** Linux GPU with ~17 GB VRAM (see [`.plans/DECISION.md`](../../.plans/DECISION.md#L65-L66)). Part C therefore always uses NVIDIA's hosted `/v1/systemone` API regardless of whether Kaggle or Colab is used for Qwen inference.

---

## 1. Kaggle (Free Tier)

* **GPU type:** **Dual NVIDIA Tesla T4 (`GPU T4 x2`)** with **16 GB VRAM per GPU** (15,360 MiB usable each). Kaggle previously offered a single NVIDIA Tesla P100 (16 GB), which has been phased out in favor of `GPU T4 x2` ([Kaggle Notebooks Docs](https://www.kaggle.com/docs/notebooks)). Requires a phone-verified Kaggle account ([Kaggle Efficient GPU Usage](https://www.kaggle.com/docs/efficient-gpu-usage)).
* **Weekly / daily quota:** **~30 hours per week** of GPU quota (can vary slightly with platform demand), resetting weekly on Saturday 00:00 UTC ([Kaggle Notebooks Docs](https://www.kaggle.com/docs/notebooks), [Kaggle Efficient GPU Usage](https://www.kaggle.com/docs/efficient-gpu-usage)).
* **Maximum session length:** **12 hours** per continuous CPU or GPU session, both interactive and background "Save & Run All" batch commits (9 hours for TPU) ([Kaggle Notebooks Docs](https://www.kaggle.com/docs/notebooks)).
* **Idle timeout:** **20–60 minutes** of inactivity in an interactive editor session before automatic shutdown (Kaggle docs cite 20 minutes without code modification/execution and up to 60 minutes for unattended interactive sessions) ([Kaggle Notebooks Docs](https://www.kaggle.com/docs/notebooks), [Kaggle Efficient GPU Usage](https://www.kaggle.com/docs/efficient-gpu-usage)).
* **Internet access:** **Yes**, toggleable via the notebook **Settings → Internet** switch; requires phone verification ([Kaggle Notebooks Docs](https://www.kaggle.com/docs/notebooks)).
* **Disk space:**
  * Persistent auto-saved output directory (`/kaggle/working`): **20 GB** ([Kaggle Notebooks Docs](https://www.kaggle.com/docs/notebooks)).
  * Ephemeral scratch space (`/tmp` / `/kaggle/temp`): typically **~57–73 GB** depending on the host container, wiped when the session stops ([Kaggle Notebooks Docs](https://www.kaggle.com/docs/notebooks)).
* **Practicality of a ~13 GB model download:**
  * **Models:** Hard is **12.30 GiB** (~13.2 GB) ([`unsloth/Qwen3.6-35B-A3B-GGUF`](https://huggingface.co/unsloth/Qwen3.6-35B-A3B-GGUF)); Code is **11.97 GiB** (~12.9 GB) ([`unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF`](https://huggingface.co/unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF)).
  * **Disk fit:** Downloading into `/kaggle/working` (20 GB cap) can hold at most one model and leaves little room for `llama.cpp` or outputs; downloading into `/tmp` avoids the 20 GB working limit. If `/tmp` has <35 GB free, benchmarking one model and deleting it before downloading the next ensures clean headroom.
  * **Speed:** Datacenter egress from Hugging Face CDN typically finishes a ~13 GB transfer in a few minutes, but because `/tmp` is wiped at session end, every fresh session must re-download the weights (unless stored as a private Kaggle Dataset/Model).
* **Terms on running a server or tunnel:**
  * Governed by Kaggle's [Terms of Use](https://www.kaggle.com/terms) and [Acceptable Use Policy](https://www.kaggle.com/aup).
  * Kaggle states that free GPU resources are for interactive ML/data-science notebooks and *"abuse or misuse of GPU resources may result in the suspension or termination of your Kaggle account"* ([Kaggle Terms of Use](https://www.kaggle.com/terms)). Running persistent reverse-proxy tunnels (ngrok, Cloudflare Tunnel, SSH) to expose a notebook as a live API backend for external apps is outside intended interactive notebook use and risks account suspension.

---

## 2. Google Colab (Free Tier)

* **GPU type:** **Single NVIDIA Tesla T4** (~15–16 GB VRAM, 15,360 MiB usable), allocated dynamically subject to availability and not guaranteed ([Google Colab FAQ](https://research.google.com/colaboratory/faq.html), [Google Colab](https://colab.google/)).
* **Weekly / daily quota:** **Unpublished dynamic quota** — Google states: *"Colab resources are not guaranteed and not unlimited, and usage limits sometimes fluctuate"* ([Google Colab FAQ](https://research.google.com/colaboratory/faq.html)). Continuous GPU runs typically hit a temporary GPU cooldown (hours to days) after several hours of heavy compute.
* **Maximum session length:** **12 hours** hard ceiling per continuous session, though free-tier sessions may be reclaimed earlier under high demand ([Google Colab FAQ](https://research.google.com/colaboratory/faq.html)).
* **Idle timeout:** **Not officially fixed** in the FAQ (*"Colab prioritizes users who are actively programming in a notebook"*); community observations typically hit inactivity disconnects around **30–90 minutes**, and background execution after closing the browser tab is not available on the free tier ([Google Colab FAQ](https://research.google.com/colaboratory/faq.html)).
* **Internet access:** **Yes**, outbound internet is enabled by default.
* **Disk space:** **~78–112 GB** total ephemeral VM disk on GPU runtimes (typically ~50–80 GB free after system packages); wiped completely when the runtime disconnects ([Google Colab FAQ](https://research.google.com/colaboratory/faq.html)). Standard free Google Drive is 15 GB, which can hold only one ~13 GB GGUF if cached there.
* **Practicality of a ~13 GB model download:**
  * **Disk fit:** Both models (~24.3 GiB combined) or one at a time easily fit in ephemeral `/tmp` / `/content` disk on a T4 VM.
  * **Speed:** Datacenter egress from Hugging Face CDN typically downloads ~13 GB in a few minutes, but must be repeated whenever a new runtime starts.
* **Terms on running a server or tunnel:**
  * **Explicitly restricted on the free tier.** From the official [Google Colab FAQ — "Which activities are restricted in Colab?"](https://research.google.com/colaboratory/faq.html):
    > *"The following are disallowed from all managed Colab runtimes: file hosting, media serving, or other web service offerings not related to interactive compute with Colab ... connecting to remote proxies ... using multiple accounts to work around access or resource usage restrictions"*
    >
    > *"The following are disallowed from managed Colab runtimes running free of charge, without a positive Colab compute unit balance, and may be terminated at any time without warning: remote control such as SSH shells, remote desktops; bypassing the notebook UI to interact primarily via a web UI ... running distributed computing workers"*
  * Paid Colab tiers ([Colab Paid Services Additional Terms](https://research.google.com/colaboratory/tos_v3.html)) lift the free-tier UI/SSH restrictions, though general anti-abuse rules still apply. On the **free tier**, tunneling `llama-server` out of a Colab notebook to serve PipoAI violates the interactive-compute policy and risks immediate termination without warning.

---

## 3. Google Colab (Free Tier) — `v5e-1` TPU Option

Google Colab's free tier also offers a **`v5e-1` TPU** runtime alongside the T4 GPU. It is **not suitable for PipoAI's hard or code models** for three independent reasons:

1. **Hardware & memory ([Cloud TPU v5e docs](https://cloud.google.com/tpu/docs/v5e)):**
   * A single `v5e-1` chip has **16 GiB HBM** (**~14.5–15 GiB user-allocatable** after `libtpu` runtime reservation) and **819 GB/s** HBM bandwidth (197 TFLOPs BF16 / 393 TOPs INT8).
   * It shares Colab's free-tier limits and Terms of Use: up to **12 hours** max session, unpublished dynamic quota, ~30–90 min idle timeout, ephemeral disk, and the same [Colab FAQ](https://research.google.com/colaboratory/faq.html) ban on web services, remote proxies, SSH, and bypassing the notebook UI.
2. **No TPU support in official `llama.cpp` `b12973`:**
   * Upstream [`ggml-org/llama.cpp`](https://github.com/ggml-org/llama.cpp/releases/tag/b12973) has no XLA/TPU backend.
   * The unofficial out-of-tree [`ggml-tpu`](https://github.com/xbill9/ggml-tpu) backend runs small dense `Q4_0`/`Q8_0` models fast (>100 tok/s), but explicitly lists under *"Not supported yet"*: **mixture-of-experts ops**, **quantized types other than `Q4_0` and `Q8_0`**, and FlashAttention (`-fa off` required). Both PipoAI models (`Qwen3.6-35B-A3B` and `Qwen3-Coder-30B-A3B-Instruct`) are **MoE** models using **`UD-IQ3_XXS`**, so neither can run on `ggml-tpu`.
   * Even if converted to `Q4_0` (~17–19 GiB) or JAX/XLA weights, a 30B–35B model exceeds `v5e-1`'s ~14.5–15 GiB usable HBM (and `ggml-tpu`'s `bf16` / `int8` modes expand weights further on device).
3. **Nemotron 3.5 Decision 8B:** Requires NVIDIA Ampere+ CUDA GPUs and cannot run on a TPU either.

*(Note: `v5e-1` is fast for small dense `Q4_0` or JAX models under ~10 GB, e.g., a 4B–8B dense model, but cannot host PipoAI's 30B–35B MoE models.)*

---

## 4. Prebuilt `llama.cpp` `b12973` Availability

PipoAI uses `llama.cpp` release **`b12973`** (`Pipopiler/scripts/config.ps1`). Official Linux x64 CUDA release assets exist on GitHub ([`ggml-org/llama.cpp` `b12973`](https://github.com/ggml-org/llama.cpp/releases/tag/b12973)):
* `llama-b12973-bin-ubuntu-cuda-12.8-x64.tar.gz` (~229.8 MB) + `cudart-llama-b12973-bin-ubuntu-cuda-12.8-x64.tar.gz` (~594.4 MB)
* `llama-b12973-bin-ubuntu-cuda-13.5-x64.tar.gz` (~233.7 MB) + `cudart-llama-b12973-bin-ubuntu-cuda-13.5-x64.tar.gz` (~444.1 MB)

The benchmark notebooks try the official `b12973` Ubuntu CUDA 12.8 tarball first and fall back to compiling tag `b12973` from source (`-DGGML_CUDA=ON`) if the container's NVIDIA driver or `glibc` version is incompatible with the prebuilt binary.

---

## 5. Comparison Table

| Site (Free Tier) | Accelerator | Weekly / Daily Quota | Max Session Length | Idle Timeout | Internet Reachable | Disk Space | ~13 GB Download Practical? | Server / Tunnel Terms |
|---|---|---|---|---|---|---|---|---|
| **Kaggle** | Dual NVIDIA T4 (`T4 x2`, 16 GB VRAM each; P100 retired) | ~30 hrs/week (resets Sat 00:00 UTC; phone verification required) | 12 hours (interactive or batch commit) | 20–60 min (interactive) | Yes (toggleable; phone verification required) | 20 GB persistent (`/kaggle/working`) + ~57–73 GB ephemeral (`/tmp`) | Yes in `/tmp` (not `/kaggle/working`); fast CDN egress, but re-downloaded each session | Intended for interactive ML notebooks only; persistent external API serving/tunneling risks account suspension ([Terms](https://www.kaggle.com/terms), [AUP](https://www.kaggle.com/aup)) |
| **Google Colab (Free, T4 GPU)** | 1× NVIDIA T4 (~15–16 GB VRAM; dynamic, not guaranteed) | Unpublished dynamic cap (rolling cooldowns after heavy GPU use) | 12 hours max (may reclaim earlier) | Unpublished (~30–90 min observed; no background tabs) | Yes (on by default) | ~78–112 GB ephemeral local VM disk (~50–80 GB free) | Yes in `/tmp` or `/content`; fast CDN egress, but wiped on disconnect | **Disallowed:** free runtimes prohibit *"web service offerings not related to interactive compute"*, *"remote proxies"*, *"SSH shells"*, and *"bypassing the notebook UI"* ([Colab FAQ](https://research.google.com/colaboratory/faq.html)) |
| **Google Colab (Free, `v5e-1` TPU)** | 1× Cloud TPU v5e (16 GiB HBM, ~14.5–15 GiB usable; 819 GB/s) ([v5e docs](https://cloud.google.com/tpu/docs/v5e)) | Unpublished dynamic cap (not guaranteed) | 12 hours max (may reclaim earlier) | Unpublished (~30–90 min observed; no background tabs) | Yes (on by default) | ~78–112 GB ephemeral local VM disk | **N/A for PipoAI:** `llama.cpp` has no TPU backend; [`ggml-tpu`](https://github.com/xbill9/ggml-tpu) lacks MoE & `IQ3_XXS` support and 30B–35B exceeds 15 GiB HBM | Same **disallowed** free-tier rules as Colab T4 ([Colab FAQ](https://research.google.com/colaboratory/faq.html)) |
