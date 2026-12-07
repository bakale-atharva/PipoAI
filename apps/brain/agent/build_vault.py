"""Build the brain's vault: a redacted, sorted copy of everything max and Hermes remember.

Graphify turns this folder into the memory graph (brain-build.ps1). The vault is machine-local
(~/.pipoai-brain/vault) and never committed.

    vault/
      max/core/          max's workspace files (USER, IDENTITY, SOUL, AGENTS, DREAMS)
      max/memory/        max's daily notes
      max/dreaming/      max's dreaming passes (light, rem)
      hermes/            Hermes's own memory (MEMORY.md, USER.md)
      skills/            skills Hermes wrote for max (published or not)
      conversations/     digests of max's conversations (from export-max-transcripts.ps1)

Each file gets a short frontmatter (agent, kind, source, date). Anything that looks like a secret
is replaced by [REDACTED]. A file is rewritten only when its content changed, so Graphify's
incremental run re-extracts only what changed. Files whose source is gone are removed.

Usage: python build_vault.py [--vault DIR] [--check]   (--check: print what would change, write nothing)
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

HOME = Path.home()
# Source directories for building the vault
WS = HOME / ".openclaw" / "workspace"  # OpenClaw workspace with AGENTS.md, USER.md, SOUL.md
HERMES = Path(os.environ.get("HERMES_HOME") or (HOME / ".hermes"))

# Same rule as hermes-publish.ps1 (key = value with a long value), plus common token shapes.
SECRET_PATTERNS = [
    re.compile(r"(?i)\b(api[_-]?key|token|password|passwd|secret|client[_-]?secret)\s*[:=]\s*(['\"]?)[^\s'\"]{8,}\2"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),                       # OpenAI / Anthropic style keys
    re.compile(r"\b(ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{20,}"),  # GitHub
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),                # Slack
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                          # AWS access key id
    re.compile(r"\b[MNO][A-Za-z\d_-]{23,27}\.[A-Za-z\d_-]{6}\.[A-Za-z\d_-]{27,}"),  # Discord bot token
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
]


def redact(text: str) -> tuple[str, int]:
    n = 0
    for pat in SECRET_PATTERNS:
        text, k = pat.subn("[REDACTED]", text)
        n += k
    return text, n


def strip_frontmatter(text: str) -> tuple[dict, str]:
    """Split off an existing YAML frontmatter (skills have one); keep name/description."""
    meta = {}
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            for line in text[3:end].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    if k.strip() in ("name", "description"):
                        meta[k.strip()] = v.strip()
            text = text[end + 4:].lstrip("\n")
    return meta, text


def sources():
    """Yield (vault-relative path, source path, agent, kind, extra frontmatter)."""
    for f in sorted(WS.glob("*.md")):
        yield f"max/core/{f.name}", f, "max", "core", {}
    mem = WS / "memory"
    for f in sorted(mem.glob("*.md")):
        yield f"max/memory/{f.name}", f, "max", "daily-note", {}
    for phase in ("light", "rem"):
        for f in sorted((mem / "dreaming" / phase).glob("*.md")):
            yield f"max/dreaming/{phase}-{f.name}", f, "max", f"dreaming-{phase}", {}
    for f in sorted((HERMES / "memories").glob("*.md")):
        yield f"hermes/{f.name}", f, "hermes", "memory", {}
    published = set()
    pub_file = WS / "skills" / "learned" / "published.json"
    if pub_file.exists():
        try:
            data = json.loads(pub_file.read_text(encoding="utf-8-sig"))
            items = data if isinstance(data, list) else data.get("skills", data.keys() if isinstance(data, dict) else [])
            for it in items:
                published.add(it["name"] if isinstance(it, dict) else str(it))
        except (ValueError, KeyError, TypeError):
            pass
    for f in sorted((HERMES / "skills" / "pipoai-max").glob("*/SKILL.md")):
        name = f.parent.name
        yield f"skills/{name}.md", f, "hermes", "skill", {"published_to_max": "yes" if name in published else "no"}
    inbox = HERMES / "pipoai" / "inbox" / "openclaw"
    for f in sorted(inbox.rglob("*.md")):
        yield f"conversations/{f.name}", f, "max", "conversation", {}


def render(src: Path, agent: str, kind: str, extra: dict) -> tuple[str, int]:
    raw = src.read_text(encoding="utf-8", errors="replace")
    meta, body = strip_frontmatter(raw)
    body, n = redact(body)
    if not body.strip():
        return "", 0
    date = datetime.fromtimestamp(src.stat().st_mtime).strftime("%Y-%m-%d")
    m = re.match(r"(\d{4})-?(\d{2})-?(\d{2})", src.stem)   # dated file names win over mtime
    if m:
        date = "-".join(m.groups())
    try:
        shown = "~/" + src.relative_to(HOME).as_posix()
    except ValueError:
        shown = src.name
    fm = {"agent": agent, "kind": kind, "source": shown, "date": date, **meta, **extra}
    head = "---\n" + "".join(f"{k}: {v}\n" for k, v in fm.items()) + "---\n\n"
    return head + body.rstrip() + "\n", n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--vault", default=str(HOME / ".pipoai-brain" / "vault"))
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    vault = Path(a.vault)
    wanted, written, same, redacted = set(), 0, 0, 0
    for rel, src, agent, kind, extra in sources():
        text, n = render(src, agent, kind, extra)
        if not text:
            continue
        wanted.add(rel)
        redacted += n
        dst = vault / rel
        if dst.exists() and dst.read_text(encoding="utf-8") == text:
            same += 1
            continue
        written += 1
        print(f"  {'would write' if a.check else 'write'} {rel}" + (f"  ({n} redacted)" if n else ""))
        if not a.check:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(text, encoding="utf-8", newline="\n")
    removed = 0
    if vault.exists():
        for f in vault.rglob("*.md"):
            rel = f.relative_to(vault).as_posix()
            if rel not in wanted:
                removed += 1
                print(f"  {'would remove' if a.check else 'remove'} {rel}")
                if not a.check:
                    f.unlink()
    print(f"vault: {len(wanted)} files ({written} changed, {same} unchanged, {removed} removed, "
          f"{redacted} secrets redacted) -> {vault}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
