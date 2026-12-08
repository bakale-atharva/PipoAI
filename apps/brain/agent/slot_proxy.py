"""Local loopback proxy between Graphify and Pipopiler (:8080) or the local gateway (:4000). Standard library only.

Graphify's openai backend talks to http://127.0.0.1:<port>/v1. This proxy forwards every request
only to loopback (either Pipopiler at 127.0.0.1:8080, or the LiteLLM gateway at 127.0.0.1:4000):
  - upstream=pipopiler (default): adds `id_slot` and sets `chat_template_kwargs.enable_thinking = false`
  - upstream=gateway: forwards unchanged (no id_slot/thinking edits), sets model="nemotron" when
    requested, and attaches the local gateway master key from ~/.pipoai-brain/gateway.key.
Every request is logged (time, path, model, slot, status, seconds, upstream) so a build can be
checked afterwards: everything went to 127.0.0.1.

Usage: python slot_proxy.py --port 8082 --slot 1 --upstream pipopiler|gateway --log PATH
"""
import argparse
import http.client
import json
import os
import sys
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

UPSTREAMS = {
    "pipopiler": ("127.0.0.1", 8080),
    "gateway": ("127.0.0.1", 4000),
}
GATEWAY_KEY_FILE = Path.home() / ".pipoai-brain" / "gateway.key"
HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
       "proxy-authorization", "proxy-authenticate", "host", "content-length"}


def read_gateway_key() -> str:
    env_k = os.environ.get("GATEWAY_MASTER_KEY", "").strip()
    if env_k:
        return env_k
    try:
        if GATEWAY_KEY_FILE.exists():
            return GATEWAY_KEY_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


class Proxy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    slot = 1
    upstream_mode = "pipopiler"
    log_path = None

    def log_message(self, *args):  # silence the default stderr access log
        pass

    def _log(self, line):
        line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}"
        print(line, flush=True)
        if self.log_path:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")

    def _forward(self, method):
        t0 = time.time()
        host, port = UPSTREAMS[self.upstream_mode]
        body = b""
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            body = self.rfile.read(n)
        model = slot = "-"
        if method == "POST" and self.path.rstrip("/").endswith("/chat/completions") and body:
            try:
                req = json.loads(body)
                if self.upstream_mode == "pipopiler":
                    req["id_slot"] = self.slot
                    req.setdefault("chat_template_kwargs", {})["enable_thinking"] = False
                    slot = self.slot
                else:
                    req["model"] = req.get("model") or "nemotron"
                    # Nemotron 3.5 thinks by default: ~90% of its output went to reasoning, every
                    # extraction hit the output cap and came back hollow (2026-12-08 build: 0 nodes).
                    req.setdefault("chat_template_kwargs", {})["enable_thinking"] = False
                    slot = "gw"
                model = req.get("model", "-")
                body = json.dumps(req).encode()
            except ValueError:
                pass
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        if self.upstream_mode == "gateway":
            gw_key = read_gateway_key()
            if gw_key:
                headers = {k: v for k, v in headers.items() if k.lower() != "authorization"}
                headers["Authorization"] = f"Bearer {gw_key}"
        headers["Content-Length"] = str(len(body))
        conn = http.client.HTTPConnection(host, port, timeout=None)
        try:
            conn.request(method, self.path, body=body if method != "GET" else None, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
        except OSError as e:
            self._log(f"{method} {self.path} model={model} slot={slot} -> upstream error {e}")
            msg = json.dumps({"error": {"message": f"{self.upstream_mode} unreachable: {e}"}}).encode()
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
            return
        finally:
            conn.close()
        self.send_response(resp.status)
        for k, v in resp.getheaders():
            if k.lower() not in HOP:
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        self._log(f"{method} {self.path} model={model} slot={slot} -> {resp.status} "
                  f"in {len(body)}B out {len(data)}B {time.time() - t0:.1f}s upstream={host}:{port}")

    def do_GET(self):
        self._forward("GET")

    def do_POST(self):
        self._forward("POST")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8082)
    ap.add_argument("--slot", type=int, default=1)
    ap.add_argument("--upstream", choices=("pipopiler", "gateway"), default="pipopiler")
    ap.add_argument("--log")
    a = ap.parse_args()
    Proxy.slot, Proxy.upstream_mode, Proxy.log_path = a.slot, a.upstream, a.log
    host, port = UPSTREAMS[a.upstream]
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Proxy)   # loopback only
    print(f"slot proxy on 127.0.0.1:{a.port} -> {host}:{port} (upstream={a.upstream}, slot={a.slot})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
