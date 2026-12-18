"""Unit tests for --decide routing in gateway/local_gate.py."""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import local_gate


class _FakeRouter(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/models":
            body = {"data": [{"id": "qwen3.5-4b", "status": {"value": "loaded"}}]}
        elif self.path.startswith("/slots"):
            body = [{"id": 1, "is_processing": False}]
        else:
            body = {}
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        _ = self.rfile.read(n)
        raw = json.dumps({"model": "qwen3.5-4b", "choices": [{"message": {"content": "hi"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class TestLocalGateDecide(unittest.TestCase):
    def setUp(self):
        self.router = ThreadingHTTPServer(("127.0.0.1", 0), _FakeRouter)
        self.router_port = self.router.server_address[1]
        threading.Thread(target=self.router.serve_forever, daemon=True).start()

        self.gate = ThreadingHTTPServer(("127.0.0.1", 0), local_gate.Gate)
        self.gate_port = self.gate.server_address[1]
        threading.Thread(target=self.gate.serve_forever, daemon=True).start()

        self.tmp = tempfile.TemporaryDirectory()
        self.log_path = Path(self.tmp.name) / "local-gate.log"

    def tearDown(self):
        self.gate.shutdown()
        self.gate.server_close()
        self.router.shutdown()
        self.router.server_close()
        self.tmp.cleanup()

    def _post(self, messages):
        body = json.dumps({"model": "pipo", "stream": False, "messages": messages}).encode()
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.gate_port}/v1/chat/completions",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        return urllib.request.urlopen(req, timeout=5)

    def test_last_user_message_extracts_and_trims(self):
        msgs = [
            {"role": "system", "content": "system prompt"},
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": [{"type": "text", "text": "A" * 2000}]},
        ]
        out = local_gate.last_user_message(msgs)
        self.assertEqual(len(out), 1500)
        self.assertEqual(out, "A" * 1500)

    def test_decide_off_skips_decide_and_forwards_local(self):
        with (
            patch.object(local_gate, "ROUTER", ["127.0.0.1", self.router_port]),
            patch.object(local_gate, "LOG", self.log_path),
            patch.dict(local_gate.DECIDE_ENABLED, {"on": False}),
            patch.object(local_gate.decide, "decide") as mock_decide,
        ):
            with self._post([{"role": "user", "content": "Prove infinite primes"}]) as r:
                self.assertEqual(r.status, 200)
            mock_decide.assert_not_called()

    def test_decide_on_keeps_high_p_local_and_refuses_low_p_with_503(self):
        with (
            patch.object(local_gate, "ROUTER", ["127.0.0.1", self.router_port]),
            patch.object(local_gate, "LOG", self.log_path),
            patch.dict(local_gate.DECIDE_ENABLED, {"on": True}),
        ):
            with patch.object(local_gate.decide, "decide", return_value={"local_ok": {"noul": 0.92}}) as mock_d:
                with self._post([{"role": "user", "content": "Say hi"}]) as r:
                    self.assertEqual(r.status, 200)
                self.assertEqual(mock_d.call_args.kwargs["use"], "local-route")

            with patch.object(local_gate.decide, "decide", return_value={"local_ok": {"noul": 0.10}}):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    self._post([{"role": "user", "content": "Prove infinite primes and write Rust"}])
                self.assertEqual(ctx.exception.code, 503)
                err_body = ctx.exception.read().decode()
                ctx.exception.close()
                self.assertIn("decision: needs a bigger model", err_body)
            self.assertIn("503 decision: needs a bigger model", self.log_path.read_text(encoding="utf-8"))

            with patch.object(local_gate.decide, "decide", return_value=None):
                with self._post([{"role": "user", "content": "Say hi"}]) as r:
                    self.assertEqual(r.status, 200)


if __name__ == "__main__":
    unittest.main()
