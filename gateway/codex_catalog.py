"""Build gateway/codex/pipo-models.json: a Codex model catalog listing PipoAI's remote models.

Codex (CLI and the ChatGPT app's Codex) fills its model picker from its own catalog format, not from
/v1/models, so a custom provider shows OpenAI's models. Point Codex at this file instead:

    model_catalog_json = "/Users/<you>/.codex/pipo-models.json"      # in ~/.codex/config.toml

Each entry copies Codex's own metadata for TEMPLATE (its agent instructions and tool setup) and swaps in
our name, context window and reasoning options. Regenerate after a Codex update or when the door's
model list changes:  gateway\\.venv\\Scripts\\python.exe gateway\\codex_catalog.py
"""
import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

TEMPLATE = "gpt-5.5"
OUT = Path(__file__).resolve().parent / "codex" / "pipo-models.json"
LOW_MED_HIGH = [
    {"effort": "low", "description": "Fast responses with lighter reasoning"},
    {"effort": "medium", "description": "Balances speed and reasoning depth"},
    {"effort": "high", "description": "Greater reasoning depth for complex problems"},
]
# slug, display name, description, context window, reasoning levels (None = no reasoning control)
MODELS = [
    ("nemotron", "Nemotron", "Nemotron 3.5 Lightning with thinking (NVIDIA cloud)", 131072, LOW_MED_HIGH),
    ("nvidia-lightning", "Nemotron Lightning", "Nemotron 3.5 Lightning, thinking off: fastest", 131072, None),
    ("local-code", "Local Coder", "Qwen3-Coder-30B on the laptop; ~50 s to load, swaps out the fast model", 32768, None),
    ("local-hard", "Local Hard", "Qwen3.6-35B on the laptop; slow, swaps out the fast model", 65536, None),
    ("pipo", "Pipo", "Laptop's fast Qwen when free, cloud when busy", 32768, None),
    ("nvidia-bolt", "Nemotron Bolt", "NVIDIA's small fast model", 32768, None),
    ("free", "Free pool", "Free cloud models", 32768, None),
    ("free-small", "Free pool (small)", "Smaller free cloud models", 32768, None),
    ("freellm", "FreeLLM", "FreeLLM router", 32768, None),
    ("browser", "Browser pool", "Free cloud models used for browsing", 32768, None),
]
# Only fields Codex needs; OpenAI-only extras (speed tiers, upgrade prompts, hosted search) are dropped.
DROP = {"additional_speed_tiers", "service_tiers", "availability_nux", "upgrade", "comp_hash"}


def codex_catalog():
    exe = shutil.which("codex") or shutil.which("codex.cmd")
    if not exe:
        sys.exit("codex is not on PATH")
    out = subprocess.run([exe, "debug", "models"], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    return json.loads(out[out.index("{"):])


def main():
    tpl = next((m for m in codex_catalog()["models"] if m.get("slug") == TEMPLATE), None)
    if tpl is None:
        sys.exit(f"Codex's catalog has no {TEMPLATE!r}; set TEMPLATE to one it lists")
    models = []
    for prio, (slug, name, desc, ctx, levels) in enumerate(MODELS):
        m = {k: v for k, v in copy.deepcopy(tpl).items() if k not in DROP}
        m.update(slug=slug, display_name=name, description=desc, priority=prio, visibility="list",
                 supported_in_api=True, context_window=ctx, max_context_window=ctx,
                 supported_reasoning_levels=levels or [], default_reasoning_level="low" if levels else None,
                 supports_reasoning_effort_updates=bool(levels), default_reasoning_summary="none",
                 support_verbosity=False, default_verbosity=None, supports_search_tool=False,
                 supports_image_detail_original=False, input_modalities=["text"],
                 apply_patch_tool_type=None, experimental_supported_tools=[])
        models.append(m)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"models": models}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(models)} models, {OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
