"""Tiny stdlib client for NVIDIA Nemotron 3.5 Decision 8B (/v1/systemone).

Returns the `answers` dict from NVIDIA's structured decision endpoint, or `None` on any error or
timeout so callers cleanly fall back to their existing behavior. Never logs `state` text.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = "https://integrate.api.nvidia.com/v1/systemone"
MODEL = "nvidia/nemotron-3.5-decision-8b"
MAX_STATE_CHARS = 6000
LOG_FILE = Path.home() / ".pipoai-brain" / "gateway" / "decisions.jsonl"
_MAX_LOG_BYTES = 2 * 1024 * 1024
_LOG_LOCK = threading.Lock()


def _append_log(record: dict) -> None:
    try:
        line = json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n"
        with _LOG_LOCK:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            try:
                if LOG_FILE.stat().st_size > _MAX_LOG_BYTES:
                    os.replace(LOG_FILE, LOG_FILE.with_name("decisions.jsonl.1"))
            except FileNotFoundError:
                pass
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass


def _extract_outcome(answers: dict, q_names: list[str]) -> dict:
    """Pull `pick` (choice) or `p` (noul) from the first answered question for logging."""
    for name in q_names:
        ans = answers.get(name)
        if not isinstance(ans, dict):
            continue
        if "noul" in ans and ans["noul"] is not None:
            return {"p": round(float(ans["noul"]), 4)}
        if "choice" in ans and ans["choice"] is not None:
            return {"pick": str(ans["choice"])}
    return {}


def decide(state: str, questions: dict, timeout: float = 2.0, use: str = "") -> dict | None:
    """Query Nemotron 3.5 Decision 8B and return `answers`, or `None` on any error/timeout."""
    t0 = time.perf_counter()
    q_names = list(questions.keys()) if isinstance(questions, dict) else []
    rec: dict = {"t": int(time.time() * 1000), "use": use, "q": q_names, "ms": 0, "ok": False}

    try:
        api_key = os.environ.get("NVIDIA_API_KEY", "").strip()
        if not api_key or not isinstance(questions, dict) or not q_names:
            rec["ms"] = int((time.perf_counter() - t0) * 1000)
            _append_log(rec)
            return None

        trimmed_state = (state or "")[:MAX_STATE_CHARS]
        payload = json.dumps(
            {"model": MODEL, "state": trimmed_state, "questions": questions},
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            URL,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                rec["ms"] = int((time.perf_counter() - t0) * 1000)
                _append_log(rec)
                return None
            data = json.loads(resp.read().decode("utf-8"))

        answers = data.get("answers") if isinstance(data, dict) else None
        if not isinstance(answers, dict):
            rec["ms"] = int((time.perf_counter() - t0) * 1000)
            _append_log(rec)
            return None

        rec["ms"] = int((time.perf_counter() - t0) * 1000)
        rec["ok"] = True
        rec.update(_extract_outcome(answers, q_names))
        _append_log(rec)
        return answers
    except urllib.error.HTTPError as e:
        e.close()
        rec["ms"] = int((time.perf_counter() - t0) * 1000)
        _append_log(rec)
        return None
    except Exception:
        rec["ms"] = int((time.perf_counter() - t0) * 1000)
        _append_log(rec)
        return None
