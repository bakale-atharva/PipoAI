# PipoAI

PipoAI is infrastructure for running LLMs on a single consumer laptop, with no cloud models.

## Components

| Component | What it does |
|---|---|
| [Pipopiler](Pipopiler/README.md) | Streams mixture-of-experts (MoE) model weights from an NVMe SSD, so a ~30B model runs on 8 GB RAM and 4 GB VRAM. It serves the model to [OpenClaw](https://docs.openclaw.ai) through an OpenAI-compatible endpoint. |

## Plan

The full implementation plan, in phases, is in [.claude/plans/PIPOPILER.MD](.claude/plans/PIPOPILER.MD).
