r"""max's gig finder: one MCP server, three small tools, compact answers.

Web pages cost max thousands of tokens of HTML and the big sites block automated requests
(Upwork, Guru and Reddit answer 403; Glassdoor, Forbes and HubSpot serve bot walls). These sources
publish feeds or APIs meant for automated reading, so they answer from this laptop:

  freelancer  Freelancer.com project RSS          remoteok   RemoteOK API (link back to RemoteOK)
  wwr         We Work Remotely RSS (3 dev feeds)   remotive   Remotive API (software-dev)
  jobicy      Jobicy API                          himalayas  Himalayas API
  hn          Hacker News "Seeking freelancer" and "Who is hiring" threads (Algolia API)

Tools (each answer is a few hundred tokens, never raw HTML):
  find(keywords, sources, days, limit)  matching gigs as one line each, newest saved ones hidden
  details(ref)                          one gig's full text (from the cache, ~1,500 chars)
  save(ref, why)                        append the gig to D:\PipoAI\out\gigs\RESEARCH.md, never shown again

Feeds are cached for 30 min in ~\.pipoai-brain\gigs. No model calls, no cookies, no logins.

Run (stdio, as OpenClaw starts it):  <graphify venv python> gigs_server.py
Test without MCP:                     python gigs_server.py --find "react, next.js" [--sources hn,remoteok]
"""
import argparse
import html
import json
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

HOME = Path.home() / ".pipoai-brain" / "gigs"
CACHE = HOME / "cache"
SEEN = HOME / "saved.json"            # url -> saved date
OUT = Path(r"D:\PipoAI\out\gigs\RESEARCH.md")
UA = "PipoAI-gig-finder/1.0 (personal freelance search; contact via owner)"
TTL = 30 * 60

TAGS = re.compile(r"<[^>]+>")
SPACE = re.compile(r"\s+")


def clean(s, n=None):
    s = SPACE.sub(" ", html.unescape(TAGS.sub(" ", s or ""))).strip()
    return s if n is None or len(s) <= n else s[: n - 1].rstrip() + "…"


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read().decode("utf-8", errors="replace")


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat() if dt else ""


def from_ts(v):
    try:
        return datetime.fromtimestamp(float(v), timezone.utc)
    except (TypeError, ValueError):
        return None


def from_text(v):
    if not v:
        return None
    try:
        return parsedate_to_datetime(v)
    except (TypeError, ValueError):
        pass
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def money(lo, hi, unit=""):
    lo, hi = (int(x) if str(x).replace(".", "").isdigit() and float(x) > 0 else None for x in (lo, hi))
    if lo and hi:
        return f"${lo:,}-{hi:,}{unit}"
    return f"${(lo or hi):,}{unit}" if (lo or hi) else ""


def gig(source, title, url, date, text, pay="", who="", tags=()):
    return {"source": source, "title": clean(title, 140), "url": url, "date": iso(date), "pay": pay,
            "who": clean(who, 60), "tags": [clean(t, 30) for t in tags if t][:8], "text": clean(text, 4000)}


# ---- sources -------------------------------------------------------------------------------

def rss(source, url):
    out = []
    for it in ET.fromstring(get(url)).iter("item"):
        title, desc = it.findtext("title") or "", it.findtext("description") or ""
        who = ""
        if source == "wwr" and ":" in title:
            who, title = title.split(":", 1)
        pay = ""
        m = re.search(r"Budget</b>:?\s*([^<]+)", desc) or re.search(r"\(Budget: ([^)]+)\)", desc + title)
        if m:
            pay = clean(m.group(1).split(", Jobs")[0], 40)
        out.append(gig(source, title, it.findtext("link") or "", from_text(it.findtext("pubDate")), desc, pay, who,
                       [c.text for c in it.findall("category")]))
    return out


def src_freelancer():
    return rss("freelancer", "https://www.freelancer.com/rss.xml")


def src_wwr():
    out = []
    for cat in ("remote-full-stack-programming-jobs", "remote-front-end-programming-jobs", "remote-back-end-programming-jobs"):
        out += rss("wwr", f"https://weworkremotely.com/categories/{cat}.rss")
    return out


def src_remoteok():
    data = json.loads(get("https://remoteok.com/api"))
    return [gig("remoteok", j.get("position"), j.get("url"), from_ts(j.get("epoch")) or from_text(j.get("date")),
                j.get("description"), money(j.get("salary_min"), j.get("salary_max"), "/yr"), j.get("company"), j.get("tags") or [])
            for j in data if isinstance(j, dict) and j.get("position")]


def src_remotive():
    data = json.loads(get("https://remotive.com/api/remote-jobs?category=software-dev&limit=150"))
    return [gig("remotive", j.get("title"), j.get("url"), from_text(j.get("publication_date")), j.get("description"),
                clean(j.get("salary"), 40), j.get("company_name"), (j.get("tags") or []) + [j.get("job_type") or ""])
            for j in data.get("jobs", [])]


def src_jobicy():
    data = json.loads(get("https://jobicy.com/api/v2/remote-jobs?count=100&industry=dev"))
    return [gig("jobicy", j.get("jobTitle"), j.get("url"), from_text(j.get("pubDate")),
                j.get("jobDescription") or j.get("jobExcerpt"), money(j.get("annualSalaryMin"), j.get("annualSalaryMax"), "/yr"),
                j.get("companyName"), (j.get("jobType") or []) if isinstance(j.get("jobType"), list) else [j.get("jobType")])
            for j in data.get("jobs", [])]


def src_himalayas():
    out = []
    for off in (0, 20, 40):
        data = json.loads(get(f"https://himalayas.app/jobs/api?limit=20&offset={off}"))
        for j in data.get("jobs", []):
            out.append(gig("himalayas", j.get("title"), j.get("applicationLink") or j.get("guid"), from_ts(j.get("pubDate")),
                           j.get("description") or j.get("excerpt"), money(j.get("minSalary"), j.get("maxSalary"), "/yr"),
                           j.get("companyName"), (j.get("categories") or []) + [j.get("employmentType") or ""]))
    return out


def src_hn():
    out = []
    for query, keep in (('"Seeking freelancer"', lambda t: t.upper().startswith("SEEKING FREELANCER")),
                        ('"Who is hiring"', lambda t: re.search(r"(?i)\b(contract|freelance|part[- ]time)\b", t))):
        s = json.loads(get("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=1&query="
                           + urllib.request.quote(query)))
        if not s.get("hits"):
            continue
        thread = json.loads(get(f"https://hn.algolia.com/api/v1/items/{s['hits'][0]['objectID']}"))
        for c in thread.get("children", []):
            text = clean(c.get("text"))
            if not text or not keep(text):
                continue
            first = text.split("  ")[0]
            out.append(gig("hn", first[:140], f"https://news.ycombinator.com/item?id={c['id']}",
                           from_ts(c.get("created_at_i")), text, "", c.get("author") or ""))
    return out


SOURCES = {"freelancer": src_freelancer, "hn": src_hn, "remoteok": src_remoteok, "wwr": src_wwr,
           "remotive": src_remotive, "jobicy": src_jobicy, "himalayas": src_himalayas}


def load(name):
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{name}.json"
    if f.exists() and time.time() - f.stat().st_mtime < TTL:
        return json.loads(f.read_text(encoding="utf-8")), None
    try:
        items = SOURCES[name]()
        f.write_text(json.dumps(items), encoding="utf-8")
        return items, None
    except Exception as e:                       # keep serving the last good copy
        old = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
        return old, f"{type(e).__name__}: {str(e)[:80]}"


def seen():
    try:
        return json.loads(SEEN.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ---- tools ---------------------------------------------------------------------------------

LAST = {}   # ref -> gig, from the latest find()


def find(keywords, sources="all", days=14, limit=15):
    kws = [k.strip().lower() for k in re.split(r"[,;\n]", keywords) if k.strip()]
    if not kws:
        return "Give keywords, e.g. \"react, next.js, landing page\"."
    names = list(SOURCES) if sources.strip().lower() in ("", "all") else \
        [s.strip().lower() for s in sources.split(",") if s.strip().lower() in SOURCES]
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
    done, notes, hits = seen(), [], []
    for name in names:
        items, err = load(name)
        if err:
            notes.append(f"{name}: unreachable ({err}){', using cached copy' if items else ''}")
        for g in items:
            d = from_text(g["date"])
            if (d and d < cutoff) or g["url"] in done:
                continue
            hay = f"{g['title']} {' '.join(g['tags'])} {g['text']}".lower()
            score = sum(3 if k in g["title"].lower() else 1 for k in kws if re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", hay))
            if score:
                hits.append((score, g["date"], g))
    hits.sort(key=lambda x: (x[0], x[1]), reverse=True)
    LAST.clear()
    lines = []
    for i, (score, _, g) in enumerate(hits[: max(1, min(int(limit), 40))], 1):
        ref = f"g{i}"
        LAST[ref] = g
        bits = [g["source"], g["who"], g["pay"], g["date"][:10]]
        lines.append(f"{ref}. {g['title']} — {' · '.join(b for b in bits if b)}\n    {g['url']}\n    {clean(g['text'], 160)}")
    head = f"{len(hits)} new matches for {', '.join(kws)} in the last {days} days ({len(done)} already saved are hidden)."
    if not lines:
        head += " None found: try other keywords, more days, or other sources."
    tail = ("\n\nNext: details(ref) to read one, save(ref, why) for each real fit. Refs last until the next find."
            + ("\nSource problems: " + "; ".join(notes) if notes else ""))
    return head + "\n\n" + "\n".join(lines) + tail


def details(ref):
    g = LAST.get(ref.strip()) or next((x for x in LAST.values() if x["url"] == ref.strip()), None)
    if not g:
        return f"No gig {ref!r} in the latest find() results; run find() again."
    return (f"{g['title']}\nSource: {g['source']}  Who: {g['who'] or '-'}  Pay: {g['pay'] or 'not stated'}  "
            f"Posted: {g['date'][:10] or '?'}\nTags: {', '.join(g['tags']) or '-'}\nLink: {g['url']}\n\n{clean(g['text'], 1500)}")


def save(ref, why):
    g = LAST.get(ref.strip()) or next((x for x in LAST.values() if x["url"] == ref.strip()), None)
    if not g:
        return f"No gig {ref!r} in the latest find() results; run find() again."
    done = seen()
    if g["url"] in done:
        return f"Already saved on {done[g['url']]}."
    OUT.parent.mkdir(parents=True, exist_ok=True)
    new = not OUT.exists()
    with open(OUT, "a", encoding="utf-8") as f:
        if new:
            f.write("# Freelance gigs found by max\n\nEach entry: a real posting max opened, with its link and why it fits.\n")
        f.write(f"\n## {g['title']}\n- Link: {g['url']}\n- Source: {g['source']}" + (f" · {g['who']}" if g["who"] else "")
                + f"\n- Pay: {g['pay'] or 'not stated'}\n- Posted: {g['date'][:10] or '?'} · saved {datetime.now():%Y-%m-%d %H:%M}"
                + f"\n- Why it fits: {clean(why, 400)}\n")
    done[g["url"]] = f"{datetime.now():%Y-%m-%d}"
    SEEN.parent.mkdir(parents=True, exist_ok=True)
    SEEN.write_text(json.dumps(done, indent=0), encoding="utf-8")
    return f"Saved to {OUT} ({len(done)} gigs saved in total)."


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--find")
    ap.add_argument("--sources", default="all")
    ap.add_argument("--days", type=int, default=14)
    a = ap.parse_args()
    if a.find:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        t = time.perf_counter()
        text = find(a.find, a.sources, a.days)
        print(text)
        print(f"\n({time.perf_counter() - t:.1f} s, ~{len(text) // 4} tokens)", file=sys.stderr)
        return

    try:                                   # mcp 2.x (Graphify's venv)
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:                    # mcp 1.x
        from mcp.server.fastmcp import FastMCP as Server
    mcp = Server("gigs", log_level="WARNING")

    @mcp.tool(name="find")
    def t_find(keywords: str, sources: str = "all", days: int = 14, limit: int = 15) -> str:
        """Find freelance gigs and remote contract jobs matching comma-separated keywords (skills, stack, kind of work).
        Sources: freelancer, hn, remoteok, wwr, remotive, jobicy, himalayas (or "all"). Returns one short line per gig
        with a ref (g1, g2...) and its link; gigs already saved are hidden. Use this instead of fetching job sites."""
        return find(keywords, sources, days, limit)

    @mcp.tool(name="details")
    def t_details(ref: str) -> str:
        """Full description of one gig from the latest find() (ref like g3, or its link)."""
        return details(ref)

    @mcp.tool(name="save")
    def t_save(ref: str, why: str) -> str:
        """Save a gig that really fits Atharva to D:\\PipoAI\\out\\gigs\\RESEARCH.md with why it fits. Saved gigs never show again."""
        return save(ref, why)

    mcp.run()   # stdio


if __name__ == "__main__":
    main()
