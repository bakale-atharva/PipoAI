"""Cloud activity log for the Model page (CORE-137).

LiteLLM custom callback: appends one JSON line when each model call starts and one when it ends to
~/.pipoai-brain/gateway/activity.jsonl. apps/brain/agent/pipo_probe.py tails that file.

Privacy: lines carry NO prompt, reply, key, full api_base or exception message. Only the model group,
deployment model name, provider, a local flag, a trimmed user-agent, timings, token counts and, on
failure, the exception class name plus HTTP status.

Never raises, never blocks: every hook is wrapped in try/except and does no network I/O.
The module is loaded via litellm_settings.callbacks; prepare_config.py copies it next to the runtime
config (gateway/logs/) because LiteLLM resolves it relative to the config file it was started with.
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

from litellm.integrations.custom_logger import CustomLogger

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
try:
    import decide
except Exception:
    decide = None

_DIR = Path.home() / ".pipoai-brain" / "gateway"
_FILE = _DIR / "activity.jsonl"
_MAX_BYTES = 2 * 1024 * 1024
_LOCK = threading.Lock()
_MAX_ROUTE_QUESTIONS = {
    "route": {
        "type": "choice",
        "instructions": "Which model tier is best for this user message?",
        "criteria": {
            "local_fast": "Short chat, quick greeting, simple factual question, or tiny rewrite.",
            "cloud": "Normal work: multi-step tasks, tool calls, coding, web research, or reasoning.",
            "local_hard": "Private or sensitive personal request that is also complex.",
        },
    }
}


def _last_user_message(messages) -> str:
    """Return only the last user message text, trimmed to 1,500 chars."""
    if not isinstance(messages, list):
        return ""
    for m in reversed(messages):
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        content = m.get("content")
        if isinstance(content, str):
            return content[:1500]
        if isinstance(content, list):
            parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
            return "".join(parts)[:1500]
        return ""
    return ""


def _write(rec: dict) -> None:
    try:
        line = json.dumps(rec, separators=(",", ":")) + "\n"
        with _LOCK:
            _DIR.mkdir(parents=True, exist_ok=True)
            try:
                if _FILE.stat().st_size > _MAX_BYTES:
                    os.replace(_FILE, _DIR / "activity.jsonl.1")
            except FileNotFoundError:
                pass
            with open(_FILE, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception:
        pass


def _is_local(api_base) -> bool:
    b = str(api_base or "")
    return b.startswith("http://127.0.0.1") or b.startswith("http://localhost")


def _ms(t) -> int:
    try:
        return int(float(t) * 1000)
    except Exception:
        return int(time.time() * 1000)


def _epoch(t):
    """datetime or float -> epoch seconds (float) or None."""
    try:
        if t is None:
            return None
        if hasattr(t, "timestamp"):
            return t.timestamp()
        return float(t)
    except Exception:
        return None


def _int(v):
    try:
        return int(v) if v is not None else None
    except Exception:
        return None


class PipoActivity(CustomLogger):
    def __init__(self):
        super().__init__()
        self._started = set()
        self._decided = set()   # hashes of max's user messages already sent to the shadow router

    # ---- start ----
    def _start(self, model, kwargs):
        cid = kwargs.get("litellm_call_id")
        if not cid or cid in self._started:
            return False, None, ""
        if len(self._started) > 5000:
            self._started.clear()
        self._started.add(cid)
        lp = kwargs.get("litellm_params") or {}
        md = lp.get("metadata") or {}
        hdrs = (lp.get("proxy_server_request") or {}).get("headers") or {}
        api_base = lp.get("api_base") or kwargs.get("api_base")
        group = md.get("model_group")
        ua = str(hdrs.get("user-agent") or "")
        _write({
            "e": "start",
            "id": cid,
            "t": int(time.time() * 1000),
            "group": group,
            "model": model or kwargs.get("model"),
            "provider": kwargs.get("custom_llm_provider") or lp.get("custom_llm_provider"),
            "local": _is_local(api_base),
            "ua": ua[:60],
        })
        return True, group, ua

    def _maybe_shadow(self, is_new, group, ua, messages, kwargs):
        """max's messages (group nemotron, OpenAI JS client): ask the Decision model in a background
        thread whether it could have stayed local. Logged only; never awaited, never reroutes."""
        if not (is_new and group == "nemotron" and "OpenAI/JS" in ua and decide is not None):
            return
        msg = _last_user_message(messages if messages is not None else kwargs.get("messages"))
        # one reply makes many model calls (one per tool step) with the same last user
        # message: decide once per new message, not once per call
        key = hash(msg)
        if not msg.strip() or key in self._decided:
            return
        if len(self._decided) > 500:
            self._decided.clear()
        self._decided.add(key)
        threading.Thread(
            target=decide.decide, args=(msg, _MAX_ROUTE_QUESTIONS),
            kwargs={"use": "max-route-shadow"}, daemon=True,
        ).start()

    # LiteLLM's proxy calls the sync hook first, and whichever hook sees a call first marks it
    # started, so both hooks must be able to start the shadow decision.
    def log_pre_api_call(self, model, messages, kwargs):
        try:
            self._maybe_shadow(*self._start(model, kwargs), messages, kwargs)
        except Exception:
            pass

    async def async_log_pre_api_call(self, model, messages, kwargs):
        try:
            self._maybe_shadow(*self._start(model, kwargs), messages, kwargs)
        except Exception:
            pass

    # ---- end ----
    def _end(self, kwargs, start_time, end_time, ok):
        cid = kwargs.get("litellm_call_id")
        if not cid:
            return
        self._started.discard(cid)
        slo = kwargs.get("standard_logging_object") or {}
        lp = kwargs.get("litellm_params") or {}
        md = lp.get("metadata") or {}
        api_base = slo.get("api_base") or lp.get("api_base") or kwargs.get("api_base")
        st, et = _epoch(start_time), _epoch(end_time)
        ms = None
        if st is not None and et is not None:
            ms = int((et - st) * 1000)
        elif slo.get("response_time") is not None:
            ms = _ms(slo.get("response_time"))
        ttft = None
        cst = _epoch(slo.get("completionStartTime"))
        sst = _epoch(slo.get("startTime")) or st
        if cst and sst and cst >= sst and slo.get("stream"):
            ttft = int((cst - sst) * 1000)
        err = None
        if not ok:
            ei = slo.get("error_information") or {}
            cls = ei.get("error_class")
            code = ei.get("error_code")
            if not cls:
                ex = kwargs.get("exception")
                cls = type(ex).__name__ if ex is not None else "Error"
                code = code or getattr(ex, "status_code", None)
            err = str(cls)[:40] + (f" {str(code)[:8]}" if code else "")
        _write({
            "e": "end",
            "id": cid,
            "t": int(time.time() * 1000),
            "group": slo.get("model_group") or md.get("model_group"),
            "model": slo.get("model") or kwargs.get("model"),
            "provider": slo.get("custom_llm_provider") or kwargs.get("custom_llm_provider"),
            "local": _is_local(api_base),
            "ok": bool(ok),
            "ms": ms,
            "ttft_ms": ttft,
            "in": _int(slo.get("prompt_tokens")) if ok else None,
            "out": _int(slo.get("completion_tokens")) if ok else None,
            "err": err,
        })

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        try:
            self._end(kwargs, start_time, end_time, True)
        except Exception:
            pass

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        try:
            self._end(kwargs, start_time, end_time, False)
        except Exception:
            pass


proxy_handler_instance = PipoActivity()
