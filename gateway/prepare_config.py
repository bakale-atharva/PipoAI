"""Prepare LiteLLM runtime config by keeping only deployments whose API keys are set
and picking the latest Nemotron 3.x/3.5 instruct model from NVIDIA's /v1/models.
"""
import argparse
import json
import os
import re
import shutil
import sys
import urllib.request
from pathlib import Path

import yaml


def pick_nemotron_model(api_key: str, default_model: str) -> str:
    """Query NVIDIA NIM /v1/models and pick the best Nemotron 3.x/3.5 instruct model."""
    req = urllib.request.Request(
        "https://integrate.api.nvidia.com/v1/models",
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return default_model

    ids = [m.get("id", "") for m in data.get("data", []) if isinstance(m, dict)]
    # Prefer Nemotron 3.5 / 3.x instruct models (e.g. nvidia/nemotron-3-super-*, llama-3.3-nemotron-super-*)
    candidates = [
        mid for mid in ids
        if "nemotron" in mid.lower()
        and any(tok in mid.lower() for tok in ("3.5", "3-", "3_"))
        and not any(bad in mid.lower() for bad in ("embed", "reward", "parse", "safety", "omni"))
    ]
    if not candidates:
        candidates = [
            mid for mid in ids
            if "nemotron" in mid.lower() and "instruct" in mid.lower()
            and not any(bad in mid.lower() for bad in ("embed", "reward", "safety"))
        ]
    if not candidates:
        return default_model

    def rank(mid: str) -> tuple:
        low = mid.lower()
        v35 = 1 if "3.5" in low else 0
        v3 = 1 if re.search(r"nemotron[-_]?3", low) else 0
        text_only = 0 if "-vl-" in low else 1
        sup = 1 if ("super" in low or "ultra" in low or "lightning" in low) else 0
        inst = 1 if "instruct" in low else 0
        nums = [int(n) for n in re.findall(r"(\d+)b", low)]
        size = max(nums) if nums else 0
        return (v35, v3, text_only, sup, inst, size, mid)

    best = max(candidates, key=rank)
    return best if best.startswith("nvidia_nim/") else f"nvidia_nim/{best}"


def build_runtime_config(src: Path, dst: Path, skip_nvidia_probe: bool = False) -> int:
    cfg = yaml.safe_load(src.read_text(encoding="utf-8"))
    models = cfg.get("model_list") or []
    kept = []
    nvidia_key = os.environ.get("NVIDIA_API_KEY", "").strip()
    picked_nemotron = None

    for entry in models:
        params = entry.get("litellm_params") or {}
        missing_env = False
        for field in ("api_key", "api_base"):
            ref = str(params.get(field, ""))
            if ref.startswith("os.environ/"):
                env_name = ref.split("/", 1)[1]
                if not os.environ.get(env_name, "").strip():
                    missing_env = True
                    break
        if missing_env:
            continue
        if entry.get("model_name") == "nemotron" and nvidia_key:
            if picked_nemotron is None:
                picked_nemotron = params.get("model") if skip_nvidia_probe else pick_nemotron_model(nvidia_key, params.get("model", ""))
            params = dict(params, model=picked_nemotron)
            entry = dict(entry, litellm_params=params)
        kept.append(entry)

    if not kept:
        return 2

    cfg["model_list"] = kept
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    # LiteLLM imports litellm_settings.callbacks modules from the directory of the config it started with.
    for mod in ("pipo_activity.py", "decide.py"):
        cb = src.parent / mod
        if cb.exists():
            shutil.copy2(cb, dst.parent / mod)
    names = sorted({e.get("model_name", "") for e in kept})
    print(f"gateway config: {len(kept)} deployment(s), groups: {', '.join(names)}", flush=True)
    if picked_nemotron:
        print(f"nemotron model: {picked_nemotron}", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, type=Path)
    ap.add_argument("--dst", required=True, type=Path)
    ap.add_argument("--no-probe", action="store_true")
    a = ap.parse_args()
    return build_runtime_config(a.src, a.dst, skip_nvidia_probe=a.no_probe)


if __name__ == "__main__":
    sys.exit(main())
