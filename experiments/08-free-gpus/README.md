# Experiment 8: Free Kaggle & Colab GPUs — Run Guide

Benchmarks PipoAI's **hard** (`Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf`) and **code** (`Qwen3-Coder-30B-A3B-Instruct-UD-IQ3_XXS.gguf`) models on free T4 GPUs using `llama.cpp` `b12973`.

See [`RESEARCH.md`](RESEARCH.md) for platform quotas, disk limits, and terms-of-service notes.

> **Status (2026-12-19): stopped by the owner after the desk research.** The notebooks were never run, so
> there are no `results-*.json` and no `REPORT.md`. See section 4 for what comes next.

---

## 1. Run on Kaggle (`kaggle_bench.ipynb`)

1. Sign in to Kaggle (phone verification is required for GPU + internet access).
2. Create a new notebook (**Create → New Notebook**).
3. In the right-hand **Notebook options** panel:
   - Set **Accelerator** to **GPU T4 x2** (or **GPU T4**).
   - Turn **Internet** **On**.
   - *(Optional)* Both model repos are public, so no token is normally required. If Hugging Face rate-limits downloads, add a Kaggle Secret named `HF_TOKEN` (**Add-ons → Secrets**). Never paste a token into the notebook itself.
4. Import the notebook (**File → Import Notebook → Upload** `experiments/08-free-gpus/kaggle_bench.ipynb`).
5. Click **Run All**.
6. When it finishes, download `/kaggle/working/results-kaggle.json` from the right-hand **Output** panel and save it to `experiments/08-free-gpus/results-kaggle.json`.

---

## 2. Run on Google Colab (`colab_bench.ipynb`)

1. Sign in to Google Colab and open `experiments/08-free-gpus/colab_bench.ipynb` (**File → Upload notebook**).
2. Select **Runtime → Change runtime type → T4 GPU**, then click **Save** (do **not** pick `v5e-1 TPU` — `llama.cpp` cannot run PipoAI's `UD-IQ3_XXS` MoE models on a TPU; see [`RESEARCH.md`](RESEARCH.md)).
   - *(Optional)* If Hugging Face rate-limits downloads, add `HF_TOKEN` under Colab **Secrets** (key icon in the left sidebar) and enable notebook access. Never paste a token into the notebook itself.
3. Click **Runtime → Run all**. Keep the browser tab open while it runs (free-tier Colab disconnects idle/background tabs).
4. When it finishes, open the left-hand **Files** sidebar, download `results-colab.json` from `/content/`, and save it to `experiments/08-free-gpus/results-colab.json`.

---

## 3. After both runs

Once `results-kaggle.json` and `results-colab.json` are saved in `experiments/08-free-gpus/`, generate `REPORT.md` comparing laptop vs. Kaggle vs. Colab against the rule of thumb in `.plans/FREEGPUS.md`.

---

## 4. Note for Antigravity: what comes after this benchmark (from the owner, 2026-12-19)

The free GPUs will **not** be used to run the laptop's current models faster. After this benchmark, the
plan is to run **better, more powerful local models** on them than the laptop can hold. Because Kaggle
gives only about **30 GPU hours a week**, they run **on demand, only when a task needs one**, never left on.
Don't build anything for this yet; wait for the owner's plan.
