r"""OpenClaw `web` MCP server: Firecrawl scrape -> browser-use with nomic router & element filter.

Tools:
  web__read(url, goal)      read/extract information from a page (scrape first or browse by classifier)
  web__do(task, start_url)  carry out an interactive web task with browser-use

Rules:
  - Free-API gateway only (`127.0.0.1:4000/v1`, models `free` and `free-small`).
  - No stealth plugins or bot-detection evasion; CAPTCHA/anti-bot challenges stop and return "blocked".
  - Element filter: wraps `browser_use.ax.AxHelpers.state` to rank interactive controls by nomic-embed
    (`:8081`) similarity to the goal/task and keep the top ~40 when > 40 controls exist, falling back
    cleanly to browser-use's built-in `max=3000` limit if `:8081` is offline.

Run (stdio, as OpenClaw starts it):  <web/.venv python> web_server.py
Test CLI:                             <web/.venv python> web_server.py --read URL --goal "..."
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from classifier import classify_route, cosine, embed_texts, record_outcome

# Same privacy guard as research__fanout (stdlib only, no MCP import at module level): a goal or task
# goes to the free-API gateway, so private details (amounts, emails, account numbers, paths, denylist
# names) are refused here too. The URL itself is not checked: page and issue IDs look like account numbers.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from research_server import check_privacy, log_refusal  # noqa: E402


def privacy_refusal(text: str) -> str | None:
    if not (text or "").strip():
        return None
    reason = check_privacy(text)
    if reason:
        log_refusal(f"web:{reason}", 0)
        return (f"refused ({reason}): web goals and tasks go to free APIs, so they must not contain "
                "private details. Rephrase without them.")
    return None

REPO = Path(r"D:\PipoAI")
ENV_LOCAL = REPO / ".env.local"
GATEWAY_KEY_FILE = Path.home() / ".pipoai-brain" / "gateway.key"
GATEWAY_URL = os.environ.get("PIPO_GATEWAY_URL", "http://127.0.0.1:4000/v1")

LOW_CREDIT_THRESHOLD = 10
MIN_MARKDOWN_CHARS = 120
MAX_ELEMENTS = 40

CAPTCHA_RE = re.compile(
    r"(verify you are human|are you a robot|i[' ]?m not a robot|recaptcha|hcaptcha|"
    r"cf-turnstile|cloudflare.*challenge|attention required!\s*\|\s*cloudflare|"
    r"just a moment\.\.\.|checking your browser before accessing|bot detection|captcha)",
    re.IGNORECASE,
)
LOGIN_WALL_RE = re.compile(
    r"(sign in to continue|log in to view|please log in|create an account to read|"
    r"subscribe to continue reading|enable javascript and cookies to continue)",
    re.IGNORECASE,
)

_CREDIT_CACHE: dict[str, Any] = {"ts": 0.0, "remaining": None}


def load_env_local() -> dict[str, str]:
    out: dict[str, str] = {}
    if not ENV_LOCAL.exists():
        return out
    for line in ENV_LOCAL.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return out


def get_key(name: str, env_vars: dict[str, str]) -> str:
    return (os.environ.get(name) or env_vars.get(name) or "").strip()


def get_gateway_key(env_vars: dict[str, str]) -> str:
    k = get_key("GATEWAY_MASTER_KEY", env_vars)
    if k:
        return k
    try:
        if GATEWAY_KEY_FILE.exists():
            return GATEWAY_KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def check_firecrawl_credits(api_key: str) -> int | None:
    """Check remaining Firecrawl credits (cached 5 min). Returns None if unknown."""
    if not api_key:
        return 0
    now = time.time()
    if now - _CREDIT_CACHE["ts"] < 300 and _CREDIT_CACHE["remaining"] is not None:
        return _CREDIT_CACHE["remaining"]
    try:
        from firecrawl import Firecrawl

        fc = Firecrawl(api_key=api_key)
        usage = fc.v1.get_credit_usage()
        rem = getattr(usage, "remaining_credits", None)
        if rem is None and isinstance(usage, dict):
            rem = usage.get("remaining_credits") or usage.get("remainingCredits")
        if rem is not None:
            _CREDIT_CACHE["ts"] = now
            _CREDIT_CACHE["remaining"] = int(rem)
            return int(rem)
    except Exception:
        pass
    return None


def scrape_firecrawl(url: str, api_key: str) -> tuple[bool, str, str]:
    """Attempt Firecrawl markdown scrape. Returns (ok, markdown_or_reason, title)."""
    if not api_key:
        return False, "no-firecrawl-key", ""
    rem = check_firecrawl_credits(api_key)
    if rem is not None and rem <= LOW_CREDIT_THRESHOLD:
        return False, f"low-credits({rem})", ""
    try:
        from firecrawl import Firecrawl

        fc = Firecrawl(api_key=api_key)
        res = fc.v1.scrape_url(url, formats=["markdown"], only_main_content=True, timeout=30000)
        md = getattr(res, "markdown", None) or (res.get("markdown") if isinstance(res, dict) else "") or ""
        meta = getattr(res, "metadata", None) or (res.get("metadata") if isinstance(res, dict) else {}) or {}
        title = meta.get("title", "") if isinstance(meta, dict) else getattr(meta, "title", "") or ""
        status = meta.get("statusCode", 200) if isinstance(meta, dict) else getattr(meta, "statusCode", 200) or 200
        if int(status) >= 400:
            return False, f"http-{status}", title
        if CAPTCHA_RE.search(md):
            return False, "blocked: captcha/anti-bot challenge", title
        if len(md.strip()) < MIN_MARKDOWN_CHARS:
            return False, "empty-markdown", title
        if LOGIN_WALL_RE.search(md) and len(md.strip()) < 800:
            return False, "login-wall", title
        return True, md.strip(), title
    except Exception as exc:
        msg = str(exc)
        if "402" in msg or "credit" in msg.lower() or "payment" in msg.lower():
            _CREDIT_CACHE["ts"] = time.time()
            _CREDIT_CACHE["remaining"] = 0
            return False, "out-of-credits", ""
        return False, f"firecrawl-error:{type(exc).__name__}", ""


# --- Element filter hook for browser-use 1.0.9 AxHelpers.state --------------------------------
CONTROL_LINE_RE = re.compile(r"^\[(\d+)\]\s+([a-z]+)\b(.*)$")


def filter_ax_text(printed_text: str, goal: str, max_elements: int = MAX_ELEMENTS) -> tuple[str, dict[str, Any]]:
    """Keep all text/heading lines and rank interactive `[id]` lines by nomic similarity to `goal`."""
    lines = printed_text.splitlines()
    controls: list[tuple[int, str]] = []
    for idx, line in enumerate(lines):
        if CONTROL_LINE_RE.match(line.strip()):
            controls.append((idx, line))
    stats = {"total_controls": len(controls), "kept_controls": len(controls), "used_nomic": False}
    if len(controls) <= max_elements or not goal.strip():
        return printed_text, stats

    vecs = embed_texts([goal] + [c[1] for c in controls], timeout=3.0)
    if vecs is None:
        return printed_text, stats

    g_vec = vecs[0]
    scored = sorted(
        ((cosine(g_vec, vecs[i + 1]), idx) for i, (idx, _) in enumerate(controls)),
        key=lambda x: x[0],
        reverse=True,
    )
    keep_indices = {idx for _, idx in scored[:max_elements]}
    kept_lines = [
        line for idx, line in enumerate(lines)
        if not CONTROL_LINE_RE.match(line.strip()) or idx in keep_indices
    ]
    stats["kept_controls"] = len(keep_indices)
    stats["used_nomic"] = True
    return "\n".join(kept_lines), stats


@contextmanager
def patch_ax_element_filter(goal: str, enabled: bool = True, max_elements: int = MAX_ELEMENTS):
    """Temporarily wrap `browser_use.ax.AxHelpers.state` to filter interactive elements by nomic similarity."""
    if not enabled:
        yield
        return
    from browser_use import ax as bu_ax

    orig_state = bu_ax.AxHelpers.state

    def filtered_state(self, max: int = 3000):  # noqa: A002
        res = orig_state(self, max=max)
        try:
            text = str(res)
            new_text, _ = filter_ax_text(text, goal, max_elements=max_elements)
            if isinstance(res, bu_ax.Printed):
                return bu_ax.Printed(new_text)
            return new_text
        except Exception:
            return res

    bu_ax.AxHelpers.state = filtered_state
    try:
        yield
    finally:
        bu_ax.AxHelpers.state = orig_state


def check_page_for_captcha(url: str, timeout_ms: int = 15000) -> tuple[bool, str]:
    """Quick pre-check via Playwright (and lightweight HTTP fallback) without any stealth evasion."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                title = page.title() or ""
                body = page.inner_text("body")[:4000] if page.locator("body").count() else ""
                html_head = page.content()[:8000]
                if CAPTCHA_RE.search(title) or CAPTCHA_RE.search(body) or CAPTCHA_RE.search(html_head):
                    return True, f"blocked: captcha/anti-bot challenge detected on {url}"
                return False, ""
            finally:
                browser.close()
    except Exception:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 PipoAI-web/1.0"})
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read(32_000).decode("utf-8", errors="replace")
            if CAPTCHA_RE.search(raw):
                return True, f"blocked: captcha/anti-bot challenge detected on {url}"
        except Exception:
            pass
        return False, ""


async def run_browser_use(task_prompt: str, goal_for_filter: str, gateway_key: str, max_steps: int = 8, timeout_s: float = 90.0) -> tuple[bool, str]:
    """Run browser-use 1.0.9 Agent in ultrafast mode via gateway `free`, with no captcha evasion."""
    if not gateway_key:
        return False, "error: gateway master key missing; cannot run browser-use without free-API gateway"

    from browser_use import Agent, Browser, ChatOpenAI

    # "browser" group: Nemotron first (thinking off), other free models as fallback (gateway/litellm.config.yaml)
    llm = ChatOpenAI(model="browser", base_url=GATEWAY_URL, api_key=gateway_key, temperature=0.1)
    # browser-use 1.0: name the browser once ("chromium" already means local); local=True too raises ValueError
    # (no captcha_solver= either: only the cloud browser has one, and a local one never solves CAPTCHAs)
    browser = Browser("chromium", headless=True)
    extra_sys = (
        "You are assisting with a bounded web extraction/interaction task. "
        "NEVER attempt to solve, click, or bypass a CAPTCHA, Turnstile, or 'verify you are human' gate; "
        "if one appears, immediately finish with the exact word 'BLOCKED' and explain why. "
        "Keep answers concise and grounded strictly in observed page text."
    )
    agent = Agent(
        task=task_prompt,
        llm=llm,
        browser=browser,
        mode="ultrafast",
        extend_system_message=extra_sys,
        web_search=False,
        judge=False,
        max_context_chars=16000,
    )
    with patch_ax_element_filter(goal_for_filter, enabled=True, max_elements=MAX_ELEMENTS):
        history = await agent.run(max_steps=max_steps, timeout=timeout_s)
    final = str(history.final_result() or "").strip()
    if CAPTCHA_RE.search(final) or final.upper().startswith("BLOCKED"):
        return False, f"blocked: {final}"
    return bool(final), final or "(no output from browser-use)"


def read_page(url: str, goal: str = "") -> dict[str, Any]:
    """Read a web page via classifier (scrape -> Firecrawl, fallback/interactive -> browser-use)."""
    refused = privacy_refusal(goal)
    if refused:
        return {"ok": False, "route": "-", "reason": "privacy", "url": url, "error": refused}
    env_vars = load_env_local()
    fc_key = get_key("FIRECRAWL_API_KEY", env_vars)
    gw_key = get_gateway_key(env_vars)

    route, reason = classify_route(url, goal, mode="read")
    if route == "scrape":
        ok, content, title = scrape_firecrawl(url, fc_key)
        if ok:
            return {"ok": True, "route": "scrape", "reason": reason, "url": url, "title": title, "text": content[:12000]}
        if content.startswith("blocked:"):
            return {"ok": False, "route": "scrape", "reason": reason, "url": url, "error": content}
        # Fallback to browser-use on empty markdown, login wall, HTTP error, or low/out of credits
        fallback_why = content
        route = "browse"
    else:
        fallback_why = reason

    blocked, msg = check_page_for_captcha(url)
    if blocked:
        return {"ok": False, "route": "browse", "reason": fallback_why, "url": url, "error": "blocked"}

    task = f"Go to {url}. Extract the main content relevant to: {goal or 'summarize the page clearly'}."
    try:
        ok, text = asyncio.run(run_browser_use(task, goal or url, gw_key, max_steps=6, timeout_s=75.0))
        if ok and fallback_why and not fallback_why.startswith("rule:"):
            record_outcome(url, goal, "browse", source=f"fallback:{fallback_why}")
        if not ok and text.startswith("blocked"):
            return {"ok": False, "route": "browse", "reason": fallback_why, "url": url, "error": "blocked", "detail": text}
        return {"ok": ok, "route": "browse", "reason": fallback_why, "url": url, "title": "", "text": text[:12000]}
    except Exception as exc:
        return {"ok": False, "route": "browse", "reason": fallback_why, "url": url, "error": f"{type(exc).__name__}: {exc}"}


def do_task(task: str, start_url: str) -> dict[str, Any]:
    """Perform an interactive web task using browser-use (no bot-detection evasion)."""
    refused = privacy_refusal(task)
    if refused:
        return {"ok": False, "url": start_url, "error": refused}
    env_vars = load_env_local()
    gw_key = get_gateway_key(env_vars)
    blocked, msg = check_page_for_captcha(start_url)
    if blocked:
        return {"ok": False, "url": start_url, "error": "blocked", "detail": msg}

    prompt = f"Start at {start_url} and complete this task: {task}"
    try:
        ok, text = asyncio.run(run_browser_use(prompt, task, gw_key, max_steps=10, timeout_s=110.0))
        if ok:
            record_outcome(start_url, task, "browse", source="do-task")
        if not ok and text.startswith("blocked"):
            return {"ok": False, "url": start_url, "error": "blocked", "detail": text}
        return {"ok": ok, "url": start_url, "text": text[:12000]}
    except Exception as exc:
        return {"ok": False, "url": start_url, "error": f"{type(exc).__name__}: {exc}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--read", help="URL to read")
    ap.add_argument("--goal", default="", help="Reading goal")
    ap.add_argument("--do", dest="do_task_str", help="Interactive task to execute")
    ap.add_argument("--start-url", default="", help="Starting URL for --do")
    ap.add_argument("--classify", help="Only classify URL (+ --goal / --mode)")
    ap.add_argument("--mode", choices=["read", "do"], default="read")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    if a.classify:
        route, why = classify_route(a.classify, a.goal, mode=a.mode)
        print(json.dumps({"route": route, "reason": why}) if a.json else f"{route} ({why})")
        return 0
    if a.read:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        res = read_page(a.read, a.goal)
        print(json.dumps(res, ensure_ascii=False) if a.json else (res.get("text") or res.get("error", "")))
        return 0 if res.get("ok") else 1
    if a.do_task_str:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        res = do_task(a.do_task_str, a.start_url)
        print(json.dumps(res, ensure_ascii=False) if a.json else (res.get("text") or res.get("error", "")))
        return 0 if res.get("ok") else 1

    try:
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:
        from mcp.server.fastmcp import FastMCP as Server

    mcp = Server("web", log_level="WARNING")

    @mcp.tool(name="read")
    def t_read(url: str, goal: str = "") -> str:
        """Read a web page cleanly (Firecrawl markdown first, or browser-use when interactive/needed).
        Returns concise page text or 'blocked' if gated by a CAPTCHA/anti-bot check."""
        res = read_page(url, goal)
        if res.get("ok"):
            hdr = f"[{res.get('route')}: {res.get('url')}]"
            return f"{hdr}\n{res.get('text', '')}"
        return res.get("error") or "blocked"

    @mcp.tool(name="do")
    def t_do(task: str, start_url: str) -> str:
        """Execute a multi-step interactive browser task starting at start_url. Stops with 'blocked' on CAPTCHAs."""
        res = do_task(task, start_url)
        return res.get("text") if res.get("ok") else (res.get("error") or "blocked")

    mcp.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
