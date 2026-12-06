"""Local slot-pinning proxy between Graphify and Pipopiler. Standard library only.

Graphify's openai backend talks to http://127.0.0.1:<port>/v1. This proxy forwards every request
to Pipopiler's router (http://127.0.0.1:8080, hard-coded: it can reach nothing else) and, on chat
completions, adds:
  - id_slot: the KV slot to use (fast model: 1 = Hermes's slot, so max's slot 0 cache survives;
    hard model has one slot: 0)
  - chat_template_kwargs.enable_thinking = false (extraction is structured output; thinking
    would cost minutes per call on the hard model)
Every request is logged (time, path, model, slot, status, seconds) so a build can be checked
afterwards: everything went to 127.0.0.1.

Usage: python slot_proxy.py --port 8082 --slot 1 --log PATH
"""
import argparse
import http.client
import json
import sys
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM = ("127.0.0.1", 8080)
HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
       "proxy-authorization", "proxy-authenticate", "host", "content-length"}


class Proxy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    slot = 1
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
        body = b""
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            body = self.rfile.read(n)
        model = slot = "-"
        if method == "POST" and self.path.rstrip("/").endswith("/chat/completions") and body:
            try:
                req = json.loads(body)
                req["id_slot"] = self.slot
                req.setdefault("chat_template_kwargs", {})["enable_thinking"] = False
                model, slot = req.get("model", "-"), self.slot
                body = json.dumps(req).encode()
            except ValueError:
                pass
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        headers["Content-Length"] = str(len(body))
        conn = http.client.HTTPConnection(*UPSTREAM, timeout=None)
        try:
            conn.request(method, self.path, body=body if method != "GET" else None, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
        except OSError as e:
            self._log(f"{method} {self.path} model={model} slot={slot} -> upstream error {e}")
            msg = json.dumps({"error": {"message": f"pipopiler unreachable: {e}"}}).encode()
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
                  f"in {len(body)}B out {len(data)}B {time.time() - t0:.1f}s upstream=127.0.0.1:8080")

    def do_GET(self):
        self._forward("GET")

    def do_POST(self):
        self._forward("POST")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8082)
    ap.add_argument("--slot", type=int, default=1)
    ap.add_argument("--log")
    a = ap.parse_args()
    Proxy.slot, Proxy.log_path = a.slot, a.log
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Proxy)   # loopback only
    print(f"slot proxy on 127.0.0.1:{a.port} -> 127.0.0.1:8080, id_slot {a.slot}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
