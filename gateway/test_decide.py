"""Unit tests for gateway/decide.py using a local fake HTTP server."""
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import decide


class _FakeHandler(BaseHTTPRequestHandler):
    status = 200
    delay_s = 0.0
    body = {}
    last_request = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        type(self).last_request = {
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "json": json.loads(raw.decode("utf-8")),
        }
        if self.delay_s:
            time.sleep(self.delay_s)
        payload = json.dumps(self.body).encode("utf-8")
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except OSError:
            pass


class TestDecide(unittest.TestCase):
    def setUp(self):
        _FakeHandler.status = 200
        _FakeHandler.delay_s = 0.0
        _FakeHandler.body = {}
        _FakeHandler.last_request = None
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeHandler)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.log_file = Path(self.tmp.name) / "decisions.jsonl"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def _run_decide(self, state, questions, timeout=2.0, use="test"):
        with (
            patch.object(decide, "URL", f"http://127.0.0.1:{self.port}/v1/systemone"),
            patch.object(decide, "LOG_FILE", self.log_file),
            patch.dict(os.environ, {"NVIDIA_API_KEY": "nvapi-fake-test-key"}),
        ):
            return decide.decide(state, questions, timeout=timeout, use=use)

    def test_parses_noul_and_trims_state_and_logs_without_state(self):
        _FakeHandler.body = {
            "model": decide.MODEL,
            "answers": {
                "local_ok": {
                    "type": "noul",
                    "noul": 0.91234,
                    "probabilities": {"yes": 0.91234, "no": 0.08766},
                    "confidence": 0.91234,
                }
            },
        }
        secret_state = "SUPER_SECRET_STATE_TEXT_" + ("x" * 7000)
        q = {"local_ok": {"type": "noul", "instructions": "ok?", "criteria": {"true": "y", "false": "n"}}}
        ans = self._run_decide(secret_state, q, use="local-route")

        self.assertIsNotNone(ans)
        self.assertAlmostEqual(ans["local_ok"]["noul"], 0.91234)
        self.assertEqual(len(_FakeHandler.last_request["json"]["state"]), 6000)
        self.assertEqual(_FakeHandler.last_request["auth"], "Bearer nvapi-fake-test-key")

        log_text = self.log_file.read_text(encoding="utf-8")
        self.assertNotIn("SUPER_SECRET_STATE_TEXT", log_text)
        self.assertNotIn("nvapi-fake-test-key", log_text)
        rec = json.loads(log_text.strip())
        self.assertEqual(rec["use"], "local-route")
        self.assertEqual(rec["q"], ["local_ok"])
        self.assertAlmostEqual(rec["p"], 0.9123)
        self.assertNotIn("pick", rec)
        self.assertTrue(rec["ok"])
        self.assertIsInstance(rec["t"], int)
        self.assertIsInstance(rec["ms"], int)

    def test_parses_choice(self):
        _FakeHandler.body = {
            "model": decide.MODEL,
            "answers": {
                "route": {
                    "type": "choice",
                    "choice": "local_fast",
                    "probabilities": {"local_fast": 0.85, "cloud": 0.1, "local_hard": 0.05},
                    "confidence": 0.85,
                }
            },
        }
        q = {"route": {"type": "choice", "instructions": "where?", "criteria": {"local_fast": "a", "cloud": "b"}}}
        ans = self._run_decide("hello world", q, use="max-route-shadow")

        self.assertIsNotNone(ans)
        self.assertEqual(ans["route"]["choice"], "local_fast")
        rec = json.loads(self.log_file.read_text(encoding="utf-8").strip())
        self.assertEqual(rec["use"], "max-route-shadow")
        self.assertEqual(rec["pick"], "local_fast")
        self.assertNotIn("p", rec)
        self.assertTrue(rec["ok"])
        self.assertNotIn("hello world", self.log_file.read_text(encoding="utf-8"))

    def test_returns_none_on_500(self):
        _FakeHandler.status = 500
        _FakeHandler.body = {"error": "boom"}
        q = {"local_ok": {"type": "noul", "instructions": "ok?", "criteria": {"true": "y", "false": "n"}}}
        ans = self._run_decide("sensitive prompt", q, use="local-route")

        self.assertIsNone(ans)
        log_text = self.log_file.read_text(encoding="utf-8")
        self.assertNotIn("sensitive prompt", log_text)
        rec = json.loads(log_text.strip())
        self.assertFalse(rec["ok"])
        self.assertEqual(rec["use"], "local-route")

    def test_returns_none_on_timeout(self):
        _FakeHandler.delay_s = 0.5
        _FakeHandler.body = {"answers": {"local_ok": {"noul": 0.9}}}
        q = {"local_ok": {"type": "noul", "instructions": "ok?", "criteria": {"true": "y", "false": "n"}}}
        ans = self._run_decide("timeout prompt", q, timeout=0.1, use="local-route")

        self.assertIsNone(ans)
        log_text = self.log_file.read_text(encoding="utf-8")
        self.assertNotIn("timeout prompt", log_text)
        rec = json.loads(log_text.strip())
        self.assertFalse(rec["ok"])


if __name__ == "__main__":
    unittest.main()
