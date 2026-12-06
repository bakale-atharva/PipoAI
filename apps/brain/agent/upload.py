r"""Send the memory graph to the Brain web app (POST BRAIN_URL/api/ingest), signed with an HMAC.

Reads ~\.pipoai-brain\graphify-out\graph.json, trims it to the BrainGraph shape the page uses
(brain/src/lib/types.ts), adds each vault file's frontmatter date, and posts
{graph, summary: {built_at, tier, report}}. Signature, as ingest/route.ts verifies it:
  X-Brain-Timestamp: unix seconds
  X-Brain-Signature: sha256=hex(HMAC-SHA256(BRAIN_INGEST_SECRET, "<timestamp>.<body>"))
Keys come from the environment (brain-build.ps1 fills them with Read-PipoEnv); never printed.
Stdlib only.  Usage: python upload.py [--tier fast|hard] [--built-at STAMP]
"""
import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BRAIN = Path.home() / ".pipoai-brain"
VAULT = BRAIN / "vault"
OUT = BRAIN / "graphify-out"
NODE_KEYS = ("id", "label", "source_file", "community", "community_name", "file_type")
LINK_KEYS = ("source", "target", "relation", "confidence", "confidence_score")
MAX_BYTES = 4 * 1024 * 1024


def file_dates() -> dict:
    out = {}
    for f in VAULT.rglob("*.md") if VAULT.exists() else []:
        try:
            head = f.read_text(encoding="utf-8", errors="replace")[:2000]
        except OSError:
            continue
        if not head.startswith("---"):
            continue
        for line in head[3:head.find("\n---", 3)].splitlines():
            if line.startswith("date:"):
                d = line.split(":", 1)[1].strip().strip("'\"")[:10]
                if len(d) == 10:
                    out[f.relative_to(VAULT).as_posix()] = d
                break
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tier", default="fast")
    ap.add_argument("--built-at", default=time.strftime("%Y%m%d-%H%M"))
    a = ap.parse_args()
    url, secret = os.environ.get("BRAIN_URL", "").rstrip("/"), os.environ.get("BRAIN_INGEST_SECRET", "")
    if not url or not secret:
        print("upload skipped: BRAIN_URL or BRAIN_INGEST_SECRET is not set")
        return 0
    if len(secret) < 32:
        print("upload skipped: BRAIN_INGEST_SECRET must be 32+ characters")
        return 1
    g = json.loads((OUT / "graph.json").read_text(encoding="utf-8"))
    nodes = [{k: n[k] for k in NODE_KEYS if n.get(k) is not None} for n in g.get("nodes", [])]
    for n in nodes:
        if "source_file" in n:
            n["source_file"] = n["source_file"].replace("\\", "/")
    links = [{k: e[k] for k in LINK_KEYS if e.get(k) is not None} for e in (g.get("links") or g.get("edges") or [])]
    rep = OUT / "GRAPH_REPORT.md"
    report = rep.read_text(encoding="utf-8", errors="replace")[:20000] if rep.exists() else ""
    body = json.dumps({"graph": {"nodes": nodes, "links": links, "file_dates": file_dates()},
                       "summary": {"built_at": a.built_at, "tier": a.tier, "report": report}},
                      separators=(",", ":")).encode()
    if len(body) > MAX_BYTES:
        print(f"upload failed: {len(body)} bytes is over the 4 MB limit")
        return 1
    ts = str(int(time.time()))
    sig = hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    req = urllib.request.Request(f"{url}/api/ingest", data=body, method="POST", headers={
        "Content-Type": "application/json", "X-Brain-Timestamp": ts, "X-Brain-Signature": f"sha256={sig}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            print(f"uploaded: {r.read().decode()[:200]}")
            return 0
    except urllib.error.HTTPError as e:
        print(f"upload failed: HTTP {e.code} {e.read().decode(errors='replace')[:200]}")
    except OSError as e:
        print(f"upload failed: {e}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
