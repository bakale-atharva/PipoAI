r"""max's memory tool: one MCP tool, `recall`, over the brain (vault text + Graphify graph).

Graphify's own MCP server answers with node labels and links only ("NODE Pipopiler",
"A --cites--> B"), which tells a small model little and costs ~2k tokens. A memory needs the
notes themselves, so `recall` returns the relevant *text* with its source, capped by a budget:

  1. The vault (~\.pipoai-brain\vault) is split into sections (by markdown heading, long ones in
     ~1,200-char pieces). Each section is ranked by BM25 against the question's words.
  2. The graph re-ranks: nodes whose label matches the question point at their source files and
     their 1-hop neighbours' files; sections from those files get a boost, and sections that
     mention a matched node's label get more.
  3. The best sections are returned until the token budget is used, then a line of related
     graph nodes (so max can ask a sharper follow-up).

No model call, no network: everything is in memory and re-read only when graph.json or a vault
file changes. A lookup takes a few milliseconds. Every call is logged to ~\.pipoai-brain\recall.log.

Run (stdio, as OpenClaw/Hermes start it):  <graphify venv python> recall_server.py
Test without MCP:                           python recall_server.py --ask "what models do I run?"
"""
import argparse
import json
import math
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

BRAIN = Path.home() / ".pipoai-brain"
VAULT = BRAIN / "vault"
GRAPH = BRAIN / "graphify-out" / "graph.json"
LOG = BRAIN / "recall.log"
EVENTS = BRAIN / "recall-events.jsonl"   # file + section of each hit, for the live memory page (no question text)

STOP = set("""a an the and or but if of to in on at by for with from into about as is are was were be been
being do does did done have has had i me my mine you your yours we our us he she it its they them their this
that these those what which who whom whose when where why how any all some no not can could should would will
just than then there here so too very s t also tell know please give show get got want need like one more most
""".split())
# question words too vague to report as "not in memory"
GENERIC = set("max atharva user setup thing stuff info detail about remember memory note said say talk did".split())
WORD = re.compile(r"[a-z0-9][a-z0-9._+-]*[a-z0-9]|[a-z0-9]")


def words(text: str) -> list[str]:
    out = []
    for w in WORD.findall(text.lower()):
        if w in STOP:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def split_sections(rel: str, raw: str) -> list[dict]:
    meta, body = {}, raw
    if raw.startswith("---"):
        end = raw.find("\n---", 3)
        if end != -1:
            for line in raw[3:end].splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            body = raw[end + 4:]
    secs, heading, buf = [], "", []

    def flush():
        text = "\n".join(buf).strip()
        if not text:
            return
        # long sections in ~1,200-char pieces on paragraph boundaries
        piece = ""
        for para in re.split(r"\n\s*\n", text):
            if piece and len(piece) + len(para) > 1200:
                secs.append((heading, piece.strip()))
                piece = ""
            piece += para + "\n\n"
        if piece.strip():
            secs.append((heading, piece.strip()))

    for line in body.splitlines():
        if re.match(r"#{1,4} ", line):
            flush()
            heading, buf = line.lstrip("#").strip(), []
        else:
            buf.append(line)
    flush()
    return [{"file": rel, "heading": h, "text": t, "date": meta.get("date", ""),
             "agent": meta.get("agent", ""), "kind": meta.get("kind", "")} for h, t in secs]


class Brain:
    def __init__(self):
        self.stamp = None
        self.hits = []
        self.load()

    def _stamp(self):
        files = sorted(VAULT.rglob("*.md")) if VAULT.exists() else []
        return (GRAPH.stat().st_mtime if GRAPH.exists() else 0,
                tuple((str(f), f.stat().st_mtime) for f in files))

    def load(self):
        stamp = self._stamp()
        if stamp == self.stamp:
            return
        self.stamp = stamp
        # sections + BM25 index
        self.secs = []
        for f in sorted(VAULT.rglob("*.md")) if VAULT.exists() else []:
            rel = f.relative_to(VAULT).as_posix()
            self.secs.extend(split_sections(rel, f.read_text(encoding="utf-8", errors="replace")))
        self.tf = [Counter(words(s["heading"] + " " + s["text"])) for s in self.secs]
        self.len = [sum(c.values()) or 1 for c in self.tf]
        self.avg = (sum(self.len) / len(self.len)) if self.len else 1
        df = Counter(w for c in self.tf for w in c)
        n = len(self.secs) or 1
        self.idf = {w: math.log(1 + (n - d + 0.5) / (d + 0.5)) for w, d in df.items()}
        # graph
        self.nodes, self.adj = {}, defaultdict(set)
        if GRAPH.exists():
            g = json.loads(GRAPH.read_text(encoding="utf-8"))
            for nd in g.get("nodes", []):
                self.nodes[nd["id"]] = {"label": nd.get("label") or nd["id"], "file": nd.get("source_file") or "",
                                        "region": nd.get("community_name") or "", "w": set(words(nd.get("label") or ""))}
            for e in g.get("links") or g.get("edges") or []:
                self.adj[e["source"]].add(e["target"])
                self.adj[e["target"]].add(e["source"])

    def recall(self, question: str, token_budget: int = 1000) -> str:
        self.hits = []
        self.load()
        q = words(question)
        if not q or not self.secs:
            return "Nothing in memory matches that. Say you don't know rather than guessing."
        qset = set(q)
        # graph: matched nodes -> files (own + 1-hop neighbours)
        hits = sorted(((len(qset & nd["w"]) / max(1, len(nd["w"])), nid) for nid, nd in self.nodes.items()
                       if qset & nd["w"]), reverse=True)[:8]
        file_boost, labels = Counter(), []
        for score, nid in hits:
            nd = self.nodes[nid]
            labels.append(nd["label"])
            file_boost[nd["file"]] += 1.0 * score
            for nb in self.adj.get(nid, ()):
                file_boost[self.nodes.get(nb, {}).get("file", "")] += 0.3 * score
        # BM25 + graph boost
        scored = []
        for i, s in enumerate(self.secs):
            tf, L = self.tf[i], self.len[i]
            bm = sum(self.idf.get(w, 0) * tf[w] * 2.2 / (tf[w] + 1.2 * (0.25 + 0.75 * L / self.avg)) for w in qset if w in tf)
            if bm <= 0:
                continue
            low = s["text"].lower()
            label_hit = sum(1 for lb in labels if len(lb) > 3 and lb.lower() in low)
            scored.append((bm * (1 + 0.5 * min(file_boost.get(s["file"], 0), 2)) + 0.8 * label_hit, i))
        scored.sort(reverse=True)
        if not scored:
            return "Nothing in memory matches that. Say you don't know rather than guessing."
        budget, out, used, covered = token_budget * 4, [], 0, set()
        top = scored[0][0]
        for score, i in scored[:12]:
            if score < 0.35 * top:      # loosely related notes are where a small model invents
                break
            s = self.secs[i]
            covered |= qset & set(self.tf[i])
            where = s["file"] + (f" > {s['heading']}" if s["heading"] else "")
            block = f"[{len(out) + 1}] {where} ({s['date']}, {s['agent']} {s['kind']})\n{s['text']}"
            if used + len(block) > budget:
                if out:
                    break
                block = block[:budget] + " ..."
            out.append(block)
            self.hits.append({"file": s["file"], "section": s["heading"]})
            used += len(block)
        regions = sorted({self.nodes[n]["region"] for _, n in hits if self.nodes[n]["region"]})
        tail = ""
        if labels:
            tail = "\n\nRelated in your brain: " + ", ".join(labels[:6]) + (f" (regions: {', '.join(regions[:4])})" if regions else "")
        # Say plainly what memory does NOT cover, first, so the model doesn't fill the gap.
        missing = [w for w in dict.fromkeys(q) if w not in covered and w not in GENERIC]
        head = f"Memory for: {question}\n"
        if missing:
            head += (f"NOT IN MEMORY: none of these notes mention {', '.join(missing)}. "
                     f"For that part, answer \"I don't know\" (offer to find out); do not guess or fill in details.\n")
        return (head + "\n" + "\n\n".join(out) + tail +
                "\n\nUse only facts written in these notes. Anything they don't state, you don't know: say so.")


def log(question, ms, chars):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {ms:6.1f} ms  ~{chars // 4:5} tok  {question}\n")
    except OSError:
        pass


def log_event(ms, hits):
    """One JSON line per lookup for the probe to publish while the memory page is open: when, how
    long, and the file and section of each note returned. Never the question."""
    try:
        line = json.dumps({"t": round(time.time(), 3), "ms": round(ms, 1), "hits": hits[:40]}, separators=(",", ":"))
        with open(EVENTS, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        if EVENTS.stat().st_size > 2_000_000:          # keep it small: the last 2,000 lookups
            keep = EVENTS.read_text(encoding="utf-8").splitlines()[-2000:]
            EVENTS.write_text("\n".join(keep) + "\n", encoding="utf-8")
    except OSError:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ask")
    ap.add_argument("--budget", type=int, default=1000)
    a = ap.parse_args()
    brain = Brain()
    if a.ask:
        t = time.perf_counter()
        text = brain.recall(a.ask, a.budget)
        log_event((time.perf_counter() - t) * 1000, brain.hits)   # a real lookup: the memory page shows it too
        print(text)
        print(f"\n({(time.perf_counter() - t) * 1000:.1f} ms, ~{len(text) // 4} tokens)", file=sys.stderr)
        return

    try:                                   # mcp 2.x (Graphify's venv has 2.3)
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:                    # mcp 1.x
        from mcp.server.fastmcp import FastMCP as Server
    mcp = Server("brain", log_level="WARNING")

    @mcp.tool()
    def recall(question: str, token_budget: int = 1000) -> str:
        """Search your long-term memory (Atharva, his laptop and setup, PipoAI, your skills, past conversations). Returns the matching notes with their source."""
        t = time.perf_counter()
        text = brain.recall(question, max(200, min(int(token_budget), 3000)))
        ms = (time.perf_counter() - t) * 1000
        log(question, ms, len(text))
        log_event(ms, brain.hits)
        return text

    mcp.run()   # stdio


if __name__ == "__main__":
    main()
