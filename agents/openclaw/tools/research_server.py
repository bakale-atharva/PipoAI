r"""Parallel public web research MCP server (`research__fanout`).

Runs up to 6 public sub-questions concurrently:
  1. Privacy guard (refuses emails, phone/account numbers, currency amounts, file paths,
     or names in D:\PipoAI\out\research-denylist.txt; logs refusals).
  2. Web search (Parallel MCP `https://search.parallel.ai/mcp`, or Firecrawl `/v1/search`
     when `FIRECRAWL_API_KEY` is set and Parallel fails).
  3. Optional page reading (`depth="read"`) via Part 2's web reader (`web/web_server.py --read`).
  4. Compact sourced summary per question via the local free-API gateway (`127.0.0.1:4000/v1`,
     model `"free"`). Local Qwen (`max`) handles planning and final synthesis.

Run (stdio, as OpenClaw starts it):  <graphify venv python> research_server.py
Test without MCP:                     python research_server.py --fanout "q1" "q2" "q3"
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Literal

REPO = Path(r"D:\PipoAI")
ENV_LOCAL = REPO / ".env.local"
DENYLIST_FILE = REPO / "out" / "research-denylist.txt"
REFUSAL_LOG = Path.home() / ".pipoai-brain" / "research-refusals.log"
GATEWAY_KEY_FILE = Path.home() / ".pipoai-brain" / "gateway.key"
WEB_PYTHON = REPO / "agents" / "openclaw" / "tools" / "web" / ".venv" / "Scripts" / "python.exe"
WEB_SERVER = REPO / "agents" / "openclaw" / "tools" / "web" / "web_server.py"

GATEWAY_URL = os.environ.get("PIPO_GATEWAY_URL", "http://127.0.0.1:4000/v1")
PARALLEL_MCP_URL = "https://search.parallel.ai/mcp"
MAX_QUESTIONS = 6

# --- Privacy guard patterns (public queries only) -------------------------------------------
PRIVACY_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("email address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("file path", re.compile(r"(?:[A-Za-z]:\\[^\s]+|(?:^|\s)(?:~[\\/]|/(?:Users|home|etc|var|tmp|mnt|opt)/)[^\s]+)")),
    ("currency amount", re.compile(
        # symbol or unit before the number ("$5", "Rs 5,00,000", "INR 500"), unit after it ("500 rupees"),
        # or Indian digit grouping on its own ("5,00,000")
        r"(?:[\$\u20b9\u20ac\u00a3]\s*\d[\d,]*(?:\.\d+)?"
        r"|\b(?:INR|USD|EUR|GBP|Rs\.?)\s*\d[\d,]*(?:\.\d+)?"
        r"|\b\d[\d,]*(?:\.\d+)?\s*(?:INR|USD|EUR|GBP|Rs\.?|rupees?|dollars?|lakhs?|crores?|k\b|L\b)"
        r"|\b\d{1,2}(?:,\d{2})+,\d{3}\b)",
        re.IGNORECASE,
    )),
    ("phone or account number", re.compile(
        r"(?:\+\d{1,3}[\s.-]?\d(?:[\s.-]?\d){7,13}|\(\d{3}\)[\s.-]?\d{3}[\s.-]?\d{4}|\b\d{3}[\s.-]\d{3}[\s.-]\d{4}\b|\b\d{5}[\s.-]\d{5}\b|\b\d{7,}\b)"
    )),
]


def load_env_local() -> dict[str, str]:
    """Read key=value pairs from .env.local without printing values."""
    out: dict[str, str] = {}
    if not ENV_LOCAL.exists():
        return out
    for line in ENV_LOCAL.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return out


def get_gateway_key(env_vars: dict[str, str]) -> str:
    if os.environ.get("GATEWAY_MASTER_KEY"):
        return os.environ["GATEWAY_MASTER_KEY"].strip()
    if env_vars.get("GATEWAY_MASTER_KEY"):
        return env_vars["GATEWAY_MASTER_KEY"].strip()
    try:
        if GATEWAY_KEY_FILE.exists():
            return GATEWAY_KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def load_denylist() -> list[str]:
    if not DENYLIST_FILE.exists():
        return []
    terms = []
    for raw in DENYLIST_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            terms.append(line)
    return terms


def check_privacy(question: str, denylist: list[str] | None = None) -> str | None:
    """Return refusal reason if question looks private/sensitive, else None."""
    q = (question or "").strip()
    if not q:
        return "empty question"
    for reason, pat in PRIVACY_RULES:
        if pat.search(q):
            return reason
    for term in (denylist if denylist is not None else load_denylist()):
        if re.search(r"(?i)(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])", q):
            return "denylist match"
    return None


def log_refusal(reason: str, index: int) -> None:
    """Record a refusal without writing any sensitive matched text."""
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  REFUSED q[{index}] reason={reason}\n"
    for target in (REFUSAL_LOG, REPO / "out" / "research-refusals.log"):
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "a", encoding="utf-8") as f:
                f.write(line)
            return
        except OSError:
            continue


# --- Search & Read backends -----------------------------------------------------------------

def _http_json(url: str, payload: dict, headers: dict[str, str] | None = None, timeout: int = 30) -> tuple[dict, dict]:
    data = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    # Streamable HTTP MCP may return SSE (`data: {...}\n\n`) or plain JSON
    if raw.lstrip().startswith("data:") or "\ndata:" in raw:
        last_json = {}
        for line in raw.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk and chunk != "[DONE]":
                    try:
                        last_json = json.loads(chunk)
                    except ValueError:
                        pass
        return last_json, resp_hdrs
    return json.loads(raw), resp_hdrs


def search_parallel(question: str) -> list[dict]:
    """Query Parallel's free streamable-http MCP endpoint."""
    init_res, hdrs = _http_json(
        PARALLEL_MCP_URL,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "pipo-research", "version": "0.1"}},
        },
        timeout=20,
    )
    _ = init_res
    sess_hdrs = {}
    if hdrs.get("mcp-session-id"):
        sess_hdrs["Mcp-Session-Id"] = hdrs["mcp-session-id"]

    tools_res, _ = _http_json(PARALLEL_MCP_URL, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, sess_hdrs, timeout=20)
    tools = (tools_res.get("result") or {}).get("tools") or []
    search_tool = next((t["name"] for t in tools if "search" in t.get("name", "").lower()), None)
    if not search_tool:
        raise RuntimeError("Parallel MCP returned no search tool")

    # Inspect schema properties to pass the expected query argument name
    tool_obj = next(t for t in tools if t["name"] == search_tool)
    props = ((tool_obj.get("inputSchema") or {}).get("properties") or {})
    if "objective" in props:
        args = {"objective": question}
        if "search_queries" in props:
            args["search_queries"] = [question]
    elif "queries" in props:
        args = {"queries": [question]}
    else:
        key = "query" if "query" in props else next(iter(props), "query")
        args = {key: question}

    call_res, _ = _http_json(
        PARALLEL_MCP_URL,
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": search_tool, "arguments": args}},
        sess_hdrs,
        timeout=35,
    )
    content = (call_res.get("result") or {}).get("content") or []
    text = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    return parse_search_results(text)


def parse_search_results(raw_text: str) -> list[dict]:
    """Normalize JSON or markdown search output into [{title, url, snippet}]."""
    raw_text = raw_text.strip()
    if not raw_text:
        return []
    try:
        parsed = json.loads(raw_text)
        items = parsed if isinstance(parsed, list) else parsed.get("results") or parsed.get("data") or []
        out = []
        for it in items:
            if isinstance(it, dict) and it.get("url"):
                out.append({
                    "title": str(it.get("title") or it["url"])[:140],
                    "url": str(it["url"]),
                    "snippet": str(it.get("snippet") or it.get("description") or it.get("excerpts") or "")[:600],
                })
        if out:
            return out[:5]
    except ValueError:
        pass

    # Fallback: extract markdown links or bare URLs with surrounding text
    out = []
    seen = set()
    for m in re.finditer(r"\[([^\]]{2,140})\]\((https?://[^\s)]+)\)", raw_text):
        title, url = m.group(1), m.group(2)
        if url not in seen:
            seen.add(url)
            out.append({"title": title, "url": url, "snippet": raw_text[m.end(): m.end() + 300].strip()})
    if not out:
        for m in re.finditer(r"https?://[^\s)\]>\"']+", raw_text):
            url = m.group(0).rstrip(".,;:")
            if url not in seen:
                seen.add(url)
                out.append({"title": url, "url": url, "snippet": raw_text[max(0, m.start() - 120): m.end() + 240].strip()})
    return out[:5]


def search_firecrawl(question: str, api_key: str) -> list[dict]:
    res, _ = _http_json(
        "https://api.firecrawl.dev/v1/search",
        {"query": question, "limit": 4},
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=30,
    )
    items = res.get("data") or []
    return [
        {"title": str(it.get("title") or it.get("url", ""))[:140], "url": str(it.get("url", "")), "snippet": str(it.get("description") or it.get("markdown") or "")[:600]}
        for it in items if isinstance(it, dict) and it.get("url")
    ][:5]


def read_page(url: str, goal: str) -> str:
    """Read one page using Part 2's web reader (Firecrawl -> browser-use), with safe timeout."""
    if WEB_PYTHON.exists() and WEB_SERVER.exists():
        try:
            proc = subprocess.run(
                [str(WEB_PYTHON), str(WEB_SERVER), "--read", url, "--goal", goal, "--json"],
                capture_output=True,
                text=True,
                timeout=60,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout.strip().splitlines()[-1])
                if data.get("ok") and data.get("text"):
                    return str(data["text"])[:4000]
        except Exception:
            pass
    # Lightweight fallback if Part 2 venv isn't built or failed
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "PipoAI-research/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            html_txt = r.read(200_000).decode("utf-8", errors="replace")
        text = re.sub(r"(?is)<(script|style|noscript).*?>.*?</\1>", " ", html_txt)
        text = re.sub(r"<[^>]+>", " ", text)
        return re.sub(r"\s+", " ", text).strip()[:3000]
    except Exception:
        return ""


def summarize_question(question: str, evidence: list[dict], gateway_key: str) -> str:
    """Summarize gathered search/page evidence via local gateway `free` model."""
    sources_txt = "\n\n".join(
        f"[{i}] {e['title']}\nURL: {e['url']}\n{e.get('content') or e.get('snippet') or ''}"
        for i, e in enumerate(evidence, 1)
    )
    if not gateway_key:
        lines = [f"- {e['title']}: {e.get('snippet', '')[:180]} ({e['url']})" for e in evidence[:3]]
        return "Gateway master key missing; raw search hits:\n" + "\n".join(lines)

    payload = {
        "model": "free",
        "temperature": 0.2,
        "max_tokens": 1500,
        "reasoning_effort": "low",
        "messages": [
            {
                "role": "system",
                "content": (
                    "Output ONLY 3-5 concise bullets (<=180 words total) answering the question from the evidence. "
                    "Cite source URLs inline. Only state facts present in the evidence; no thinking preamble."
                ),
            },
            {"role": "user", "content": f"Question: {question}\n\nEvidence:\n{sources_txt[:10000]}"},
        ],
    }
    try:
        res, _ = _http_json(
            f"{GATEWAY_URL.rstrip('/')}/chat/completions",
            payload,
            headers={"Authorization": f"Bearer {gateway_key}"},
            timeout=45,
        )
        choices = res.get("choices") or []
        if choices:
            msg = choices[0].get("message") or {}
            txt = (msg.get("content") or "").strip()
            if txt:
                return txt
            # Never emit raw reasoning_content; fall back cleanly to top evidence snippets
            lines = [f"- {e['title']}: {e.get('snippet', '')[:180]} ({e['url']})" for e in evidence[:3]]
            return "\n".join(lines)
    except Exception as exc:
        lines = [f"- {e['title']}: {e.get('snippet', '')[:180]} ({e['url']})" for e in evidence[:3]]
        return f"(Gateway summary unavailable: {type(exc).__name__}; raw hits)\n" + "\n".join(lines)
    return "No summary produced."


def run_one(index: int, question: str, depth: str, denylist: list[str], env_vars: dict[str, str]) -> str:
    reason = check_privacy(question, denylist)
    if reason:
        log_refusal(reason, index)
        return f"### Q{index}: [REFUSED — privacy guard]\nRefused ({reason}). Only public web questions may be sent to external search or free APIs."

    firecrawl_key = os.environ.get("FIRECRAWL_API_KEY") or env_vars.get("FIRECRAWL_API_KEY", "")
    hits: list[dict] = []
    errors: list[str] = []
    try:
        hits = search_parallel(question)
    except Exception as exc:
        errors.append(f"parallel: {type(exc).__name__}: {str(exc)[:80]}")
    if not hits and firecrawl_key:
        try:
            hits = search_firecrawl(question, firecrawl_key)
        except Exception as exc:
            errors.append(f"firecrawl: {type(exc).__name__}: {str(exc)[:80]}")
    if not hits:
        err_note = f" ({'; '.join(errors)})" if errors else ""
        return f"### Q{index}: {question}\nNo public search results found{err_note}."

    if depth == "read":
        top = hits[:2]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            pages = list(pool.map(lambda h: read_page(h["url"], question), top))
        for h, body in zip(top, pages):
            if body:
                h["content"] = body

    gw_key = get_gateway_key(env_vars)
    summary = summarize_question(question, hits[:4], gw_key)
    srcs = "\n".join(f"- {h['title']} — {h['url']}" for h in hits[:4])
    return f"### Q{index}: {question}\n{summary}\nSources:\n{srcs}"


def fanout(questions: list[str], depth: Literal["quick", "read"] = "quick") -> str:
    """Research up to 6 public web questions concurrently and return sourced summaries."""
    clean_qs = [str(q).strip() for q in (questions or []) if str(q).strip()][:MAX_QUESTIONS]
    if not clean_qs:
        return "Provide 1 to 6 public web questions."
    d = "read" if str(depth).strip().lower() == "read" else "quick"
    denylist = load_denylist()
    env_vars = load_env_local()

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(clean_qs)) as pool:
        futures = [pool.submit(run_one, i, q, d, denylist, env_vars) for i, q in enumerate(clean_qs, 1)]
        blocks = [f.result() for f in futures]
    return "\n\n".join(blocks)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fanout", nargs="+", help="Run public research fan-out from CLI")
    ap.add_argument("--depth", choices=["quick", "read"], default="quick")
    a = ap.parse_args()
    if a.fanout:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        t0 = time.perf_counter()
        print(fanout(a.fanout, a.depth))
        print(f"\n({time.perf_counter() - t0:.1f}s)", file=sys.stderr)
        return 0

    try:
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:
        from mcp.server.fastmcp import FastMCP as Server

    mcp = Server("research", log_level="WARNING")

    @mcp.tool(name="fanout")
    def t_fanout(questions: list[str], depth: str = "quick") -> str:
        """Research up to 6 public web questions concurrently (search -> optional page read -> free-API summary).
        PUBLIC WEB QUESTIONS ONLY: never pass memory, finances, Networth.os data, names, paths, emails, or chat details.
        depth: "quick" (search snippets) or "read" (also reads top pages)."""
        return fanout(questions, "read" if depth == "read" else "quick")

    mcp.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
