"""Scrape-vs-browse router classifier: fast deterministic rules + nomic-embed kNN over route_examples.jsonl."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

WEB_DIR = Path(__file__).resolve().parent
EXAMPLES_FILE = WEB_DIR / "route_examples.jsonl"   # hand-written seed examples (committed)
# What the router learns from real use: max's goals and tasks, so it stays out of git (.gitignore)
LEARNED_FILE = WEB_DIR / "route_learned.jsonl"
EMBED_CACHE_FILE = WEB_DIR / ".embed_cache.json"
EMBED_URL = os.environ.get("PIPO_EMBED_URL", "http://127.0.0.1:8081/v1/embeddings")
EMBED_MODEL = "nomic-embed-text-v1.5"

STATIC_EXTENSIONS = (".md", ".txt", ".json", ".yaml", ".yml", ".xml", ".csv", ".pdf", ".rst", ".toml")
STATIC_DOMAINS = (
    "docs.python.org",
    "raw.githubusercontent.com",
    "en.wikipedia.org",
    "wikipedia.org",
    "developer.mozilla.org",
    "arxiv.org",
    "pypi.org",
    "npmjs.com",
    "www.npmjs.com",
    "doc.rust-lang.org",
    "kubernetes.io",
    "www.rfc-editor.org",
    "docs.pydantic.dev",
    "fastapi.tiangolo.com",
    "www.postgresql.org",
    "nextjs.org",
    "www.typescriptlang.org",
    "docs.astral.sh",
    "docs.litellm.ai",
    "docs.firecrawl.dev",
    "huggingface.co",
)
INTERACTIVE_VERBS = re.compile(
    r"\b(click|fill|type|submit|log\s*in|login|sign\s*in|search\s+box|select|dropdown|"
    r"toggle|tab|accordion|paginate|scroll|checkbox|button|filter\s+input|enter\s+text|modal)\b",
    re.IGNORECASE,
)


def embed_texts(texts: list[str], timeout: float = 4.0) -> list[list[float]] | None:
    """Embed texts using Pipopiler's local nomic-embed server (:8081). Returns None if unreachable."""
    if not texts:
        return []
    payload = json.dumps({"model": EMBED_MODEL, "input": texts}).encode("utf-8")
    req = urllib.request.Request(
        EMBED_URL,
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": "Bearer pipopiler-local"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        rows = sorted(data.get("data", []), key=lambda x: x.get("index", 0))
        vecs = [r["embedding"] for r in rows if "embedding" in r]
        return vecs if len(vecs) == len(texts) else None
    except Exception:
        return None


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na > 0 and nb > 0 else 0.0


def _load_examples() -> list[dict]:
    out = []
    for path in (EXAMPLES_FILE, LEARNED_FILE):
        if path.exists():
            out.extend(_read_examples(path))
    return out


def _read_examples(path: Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if obj.get("text") and obj.get("route") in ("scrape", "browse"):
                out.append(obj)
        except ValueError:
            continue
    return out


def _load_embed_cache() -> dict[str, list[float]]:
    if not EMBED_CACHE_FILE.exists():
        return {}
    try:
        return json.loads(EMBED_CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_embed_cache(cache: dict[str, list[float]]) -> None:
    try:
        EMBED_CACHE_FILE.write_text(json.dumps(cache), encoding="utf-8")
    except OSError:
        pass


def _text_hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def _knn_route(query_text: str, k: int = 5) -> tuple[str, str]:
    examples = _load_examples()
    if not examples:
        return "scrape", "knn:no-examples-default-scrape"

    cache = _load_embed_cache()
    missing = [ex["text"] for ex in examples if _text_hash(ex["text"]) not in cache]
    q_vec_list = embed_texts([query_text] + missing) if missing else embed_texts([query_text])

    if q_vec_list is not None:
        q_vec = q_vec_list[0]
        if missing:
            for txt, vec in zip(missing, q_vec_list[1:]):
                cache[_text_hash(txt)] = vec
            _save_embed_cache(cache)
        scored = []
        for ex in examples:
            vec = cache.get(_text_hash(ex["text"]))
            if vec:
                scored.append((cosine(q_vec, vec), ex["route"]))
        if scored:
            scored.sort(key=lambda x: x[0], reverse=True)
            top = scored[:k]
            votes = {"scrape": 0.0, "browse": 0.0}
            for sim, route in top:
                votes[route] += max(sim, 0.01)
            winner = "browse" if votes["browse"] > votes["scrape"] else "scrape"
            return winner, f"nomic-knn(top1={top[0][0]:.2f},votes=s:{votes['scrape']:.2f}/b:{votes['browse']:.2f})"

    # Lexical fallback if :8081 is offline
    q_words = set(re.findall(r"[a-z0-9]{2,}", query_text.lower()))
    scored_lex = []
    for ex in examples:
        e_words = set(re.findall(r"[a-z0-9]{2,}", ex["text"].lower()))
        union = len(q_words | e_words)
        sim = len(q_words & e_words) / union if union else 0.0
        scored_lex.append((sim, ex["route"]))
    scored_lex.sort(key=lambda x: x[0], reverse=True)
    top = scored_lex[:k]
    b_cnt = sum(1 for _, r in top if r == "browse")
    winner = "browse" if b_cnt > len(top) / 2 else "scrape"
    return winner, f"lexical-knn(k={len(top)},browse={b_cnt})"


def classify_route(url: str, goal_or_task: str = "", mode: str = "read") -> tuple[str, str]:
    """Decide 'scrape' vs 'browse'. Rules first, then nomic-embed kNN over route_examples.jsonl."""
    text = f"{goal_or_task or ''} {url}".strip()
    if mode == "do" or INTERACTIVE_VERBS.search(goal_or_task or ""):
        return "browse", "rule:interactive-task"

    parsed = urlparse(url)
    host = (parsed.netloc or "").lower().split(":")[0]
    path = (parsed.path or "").lower()
    if any(path.endswith(ext) for ext in STATIC_EXTENSIONS):
        return "scrape", "rule:static-extension"
    if host in STATIC_DOMAINS or host.startswith("docs."):
        return "scrape", f"rule:static-domain({host})"

    return _knn_route(text)


def record_outcome(url: str, goal_or_task: str, route: str, source: str = "fallback") -> None:
    """Append a fallback outcome to route_examples.jsonl so the classifier learns."""
    if route not in ("scrape", "browse"):
        return
    entry_text = f"{(goal_or_task or 'read page').strip()} {url}".strip()
    existing = _load_examples()
    if any(ex["text"] == entry_text and ex["route"] == route for ex in existing):
        return
    rec = {"text": entry_text, "route": route, "source": source}
    with open(LEARNED_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
