"""local_gate: LiteLLM's "sched" model -> Pipopiler's fast model on slot 1, or HTTP 429 at once.

Scheduled OpenClaw jobs use the gateway model "sched" (gateway/litellm.config.yaml). Its only deployment
points here (127.0.0.1:8083). For each chat request this gate checks llama-server (:8080):
  * the fast model qwen3.5-4b must already be loaded (never force a model swap under max), and
  * slot 1 must be idle, and no other scheduled request may be in flight through this gate.
If so, it forwards the request with id_slot=1 (Hermes/brain slot; max keeps slot 0 and its cache) and
streams the reply back. Otherwise it answers 429 immediately, and LiteLLM falls back to "sched-cloud".
Router down -> 503; prompt too big for the local context -> 503; both fall back too (CORE-124).
Loopback only. Usage: python local_gate.py [--port 8083] [--router-port 8080]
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

MODEL = "qwen3.5-4b"
SLOT = 1
ROUTER = ["127.0.0.1", 8080]
LOG = Path(__file__).resolve().parent / "logs" / "local-gate.log"
_inflight = threading.Lock()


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
            return self._refuse(429, "another scheduled job holds the local slot")
        try:
            why = refuse_reason()
            if why:
                return self._refuse(*why)
            try:
                req = json.loads(body)
            except ValueError:
                return self._reply(400, {"error": {"message": "bad json"}})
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
        conn = http.client.HTTPConnection(ROUTER[0], ROUTER[1], timeout=3600)
        sent = False
        try:
            conn.request("POST", "/v1/chat/completions", body=body, headers=headers)
            resp = conn.getresponse()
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
                    chunk = resp.read1(65536)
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
            log(f"200 local slot {SLOT} stream={stream} {time.time() - t0:.1f}s")
        except OSError as e:
            log(f"upstream error {e}")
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
    a = ap.parse_args()
    ROUTER[1] = a.router_port
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Gate)   # loopback only
    log(f"local gate on 127.0.0.1:{a.port} -> 127.0.0.1:{a.router_port} ({MODEL}, slot {SLOT})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
