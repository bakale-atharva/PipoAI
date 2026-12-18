"""local_gate: LiteLLM's "sched" and "pipo" model -> Pipopiler's fast model on slot 1, or HTTP 429 at once.

Scheduled OpenClaw jobs use the gateway model "sched" (gateway/litellm.config.yaml). Its only deployment
points here (127.0.0.1:8083). For each chat request this gate checks llama-server (:8080):
  * the fast model qwen3.5-4b must already be loaded (never force a model swap under max), and
  * slot 1 must be idle, and no other scheduled request may be in flight through this gate.
If so, it forwards the request with id_slot=1 (Hermes/brain slot; max keeps slot 0 and its cache) and
streams the reply back. Otherwise it answers 429 immediately, and LiteLLM falls back to "sched-cloud".
Router down -> 503; prompt too big for the local context -> 503; both fall back too (CORE-124).
Prompt too slow for the local model -> 503 before it starts: a full OpenClaw prompt (~160 tool schemas)
takes minutes to prefill on the 4B model, longer than OpenClaw's 120 s idle timeout, and slows max's
slot meanwhile. Requests above --max-prompt-tokens (estimated) go to the cloud at once, and a local
attempt that sends nothing for --first-byte-s is dropped (llama-server stops on disconnect) -> 503.
Loopback only. Usage: python local_gate.py [--port 8083] [--router-port 8080] [--max-prompt-tokens N]
"""
import argparse
import http.client
import json
import sys
import threading
import time
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import decide
except ImportError:
    from . import decide

MODEL = "qwen3.5-4b"
SLOT = 1
ROUTER = ["127.0.0.1", 8080]
LOG = Path(__file__).resolve().parent / "logs" / "local-gate.log"
LIMITS = {"max_prompt_tokens": 12000, "first_byte_s": 100}   # set from the command line
DECIDE_ENABLED = {"on": False}
LOCAL_OK_THRESHOLD = 0.35
LOCAL_OK_QUESTION = {
    "local_ok": {
        "type": "noul",
        "instructions": "Can a small 4B local model answer this well?",
        "criteria": {
            "true": "Short, simple, chatty, or a small rewrite or summary.",
            "false": "Needs deep reasoning, long code, current facts, or many tool calls.",
        },
    }
}
_inflight = threading.Lock()


def last_user_message(messages) -> str:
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


def est_tokens(req):
    """Rough prompt size: ~3.5 characters per token over messages and tool schemas."""
    text = json.dumps(req.get("messages", []), ensure_ascii=False) + json.dumps(req.get("tools", []), ensure_ascii=False)
    return int(len(text) / 3.5)


def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def router_json(path, timeout=2):
    with urllib.request.urlopen(f"http://{ROUTER[0]}:{ROUTER[1]}{path}", timeout=timeout) as r:
        return json.loads(r.read())


def refuse_reason():
    """(status, reason) when the local model can't take a job right now, else None."""
    try:
        data = router_json("/models").get("data", [])
    except (OSError, ValueError) as e:
        return 503, f"router unreachable: {e}"
    loaded = next((m.get("id") for m in data if (m.get("status") or {}).get("value") == "loaded"), None)
    if loaded != MODEL:
        return 429, f"loaded model is {loaded!r}, not {MODEL}"
    try:
        slots = router_json(f"/slots?model={MODEL}")
    except (OSError, ValueError) as e:
        return 503, f"slots unreadable: {e}"
    slot = next((s for s in slots if s.get("id") == SLOT), None)
    if slot is None:
        return 503, f"slot {SLOT} missing"
    if slot.get("is_processing"):
        return 429, f"slot {SLOT} busy"
    return None


class Gate(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _refuse(self, code, why):
        log(f"{code} {why}")
        kind = "rate_limit_error" if code == 429 else "service_unavailable"
        self._reply(code, {"error": {"message": f"local busy: {why}", "type": kind}})

    def do_GET(self):
        if self.path.rstrip("/") in ("/health", "/v1/models"):
            why = refuse_reason()
            return self._reply(200, {"object": "list", "data": [{"id": MODEL, "object": "model"}],
                                     "busy": why[1] if why else None})
        self._reply(404, {"error": {"message": "not found"}})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        if not self.path.rstrip("/").endswith("/chat/completions"):
            return self._reply(404, {"error": {"message": "only /v1/chat/completions"}})
        if not _inflight.acquire(blocking=False):
            return self._refuse(429, "another request holds the local slot")
        try:
            try:
                req = json.loads(body)
            except ValueError:
                return self._reply(400, {"error": {"message": "bad json"}})
            tokens = est_tokens(req)
            if tokens > LIMITS["max_prompt_tokens"]:
                return self._refuse(503, f"prompt ~{tokens} tokens, over the local budget {LIMITS['max_prompt_tokens']}")
            why = refuse_reason()   # local and quick: no point asking NVIDIA when the slot is busy anyway
            if why:
                return self._refuse(*why)
            if DECIDE_ENABLED["on"]:
                msg = last_user_message(req.get("messages", []))
                if msg.strip():
                    ans = decide.decide(msg, LOCAL_OK_QUESTION, use="local-route")
                    if ans and isinstance(ans.get("local_ok"), dict):
                        p = ans["local_ok"].get("noul")
                        if isinstance(p, (int, float)) and p < LOCAL_OK_THRESHOLD:
                            return self._refuse(503, "decision: needs a bigger model")
            self.tokens = tokens
            req["model"] = MODEL
            req["id_slot"] = SLOT
            req.setdefault("chat_template_kwargs", {})["enable_thinking"] = False
            self._forward(json.dumps(req).encode(), bool(req.get("stream")))
        finally:
            _inflight.release()

    def _forward(self, body, stream):
        t0 = time.time()
        headers = {"Content-Type": "application/json"}
        if self.headers.get("Authorization"):
            headers["Authorization"] = self.headers["Authorization"]
        # first-byte timeout: nothing for first_byte_s -> drop it (llama-server stops) and let the cloud take it
        conn = http.client.HTTPConnection(ROUTER[0], ROUTER[1], timeout=LIMITS["first_byte_s"])
        sent = False
        try:
            conn.request("POST", "/v1/chat/completions", body=body, headers=headers)
            sock = conn.sock   # getresponse() may drop conn.sock (Connection: close); the reply still uses it
            resp = conn.getresponse()
            first = resp.read1(65536) if stream and resp.status == 200 else b""
            sock.settimeout(3600)   # first byte arrived: no limit on the rest
            if resp.status != 200:
                data = resp.read()
                text = data.decode("utf-8", "replace")
                if "context" in text.lower() and resp.status in (400, 413, 500):
                    return self._refuse(503, f"prompt too big for the local context ({resp.status})")
                log(f"upstream {resp.status}: {text[:200]}")
                return self._refuse(503, f"local error {resp.status}")
            self.send_response(200)
            self.send_header("Content-Type", resp.getheader("Content-Type", "application/json"))
            if stream:
                self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                sent = True
                while True:
                    chunk, first = (first, b"") if first else (resp.read1(65536), b"")
                    if not chunk:
                        break
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            else:
                data = resp.read()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                sent = True
                self.wfile.write(data)
            log(f"200 local slot {SLOT} stream={stream} ~{getattr(self, 'tokens', 0)} tokens {time.time() - t0:.1f}s")
        except TimeoutError:
            log(f"no first byte in {LIMITS['first_byte_s']}s (~{getattr(self, 'tokens', 0)} tokens): dropped")
            if not sent:
                try:
                    self._refuse(503, "local model too slow for this prompt")
                except OSError:
                    pass
        except Exception as e:   # OSError and anything unexpected: log it, answer 503 if nothing was sent
            log(f"upstream error {type(e).__name__}: {e}")
            if not sent:
                try:
                    self._refuse(503, f"router unreachable: {e}")
                except OSError:
                    pass
        finally:
            conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8083)
    ap.add_argument("--router-port", type=int, default=8080)   # tests: a closed port = "local down"
    ap.add_argument("--max-prompt-tokens", type=int, default=LIMITS["max_prompt_tokens"])
    ap.add_argument("--first-byte-s", type=int, default=LIMITS["first_byte_s"])   # < OpenClaw's 120 s idle timeout
    ap.add_argument("--decide", action="store_true", help="Route complex prompts to cloud via Nemotron Decision 8B")
    a = ap.parse_args()
    ROUTER[1] = a.router_port
    LIMITS["max_prompt_tokens"], LIMITS["first_byte_s"] = a.max_prompt_tokens, a.first_byte_s
    DECIDE_ENABLED["on"] = bool(a.decide)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Gate)   # loopback only
    log(f"local gate on 127.0.0.1:{a.port} -> 127.0.0.1:{a.router_port} ({MODEL}, slot {SLOT})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
