"""Tests for gateway/remote_door.py (CORE-139)."""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import remote_door


class _FakeUpstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.recorded.append({
            "method": "GET",
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": None,
        })
        payload = json.dumps({
            "object": "list",
            "data": [
                {"id": "pipo", "object": "model"},
                {"id": "nemotron", "object": "model"},
                {"id": "sched", "object": "model"},
                {"id": "sched-cloud", "object": "model"},
            ],
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        body = json.loads(raw.decode("utf-8")) if raw else {}
        self.server.recorded.append({
            "method": "POST",
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": body,
        })
        if body.get("stream"):
            chunks = [
                b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n',
                b'data: [DONE]\n\n',
            ]
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for c in chunks:
                self.wfile.write(b"%x\r\n%s\r\n" % (len(c), c))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            return
        payload = json.dumps({"ok": True}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class RemoteDoorTests(unittest.TestCase):
    def setUp(self):
        self._old_master = os.environ.get("GATEWAY_MASTER_KEY")
        os.environ["GATEWAY_MASTER_KEY"] = "test-master"
        self._old_log = remote_door.LOG
        self._old_rpm = remote_door.PER_KEY_RPM
        self._old_max_body = remote_door.MAX_BODY

        self.tmpdir = tempfile.TemporaryDirectory()
        self.keys_path = Path(self.tmpdir.name) / "remote-keys.json"
        self.log_path = Path(self.tmpdir.name) / "remote-door.log"
        remote_door.LOG = self.log_path

        self.key_t1 = remote_door.add_device("t1", self.keys_path)

        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), _FakeUpstream)
        self.upstream.recorded = []
        self.upstream_thread = threading.Thread(target=self.upstream.serve_forever, daemon=True)
        self.upstream_thread.start()

        self.door = remote_door.make_server(0, self.upstream.server_address[1], self.keys_path)
        self.door_thread = threading.Thread(target=self.door.serve_forever, daemon=True)
        self.door_thread.start()
        self.base = f"http://127.0.0.1:{self.door.server_address[1]}"

    def tearDown(self):
        self.door.shutdown()
        self.door.server_close()
        self.upstream.shutdown()
        self.upstream.server_close()
        remote_door.LOG = self._old_log
        remote_door.PER_KEY_RPM = self._old_rpm
        remote_door.MAX_BODY = self._old_max_body
        if self._old_master is None:
            os.environ.pop("GATEWAY_MASTER_KEY", None)
        else:
            os.environ["GATEWAY_MASTER_KEY"] = self._old_master
        if self.log_path.exists():
            text = self.log_path.read_text(encoding="utf-8")
            self.assertNotIn("test-master", text)
            self.assertNotIn("sk-pipo-", text)
        self.tmpdir.cleanup()

    def _req(self, method, path, body=None, key=None, headers=None):
        headers = dict(headers or {})
        data = None
        if key is not None:
            headers["Authorization"] = f"Bearer {key}"
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def test_01_no_authorization(self):
        status, _ = self._req("GET", "/v1/models")
        self.assertEqual(status, 401)

    def test_02_wrong_key(self):
        status, _ = self._req("GET", "/v1/models", key="sk-pipo-t1-wrong")
        self.assertEqual(status, 401)

    def test_03_models_filtered(self):
        status, raw = self._req("GET", "/v1/models", key=self.key_t1)
        self.assertEqual(status, 200)
        ids = {m["id"] for m in json.loads(raw)["data"]}
        self.assertEqual(ids, {"pipo", "nemotron"})

    def test_04_disallowed_model(self):
        status, _ = self._req(
            "POST", "/v1/chat/completions",
            body={"model": "sched", "messages": [{"role": "user", "content": "hi"}]},
            key=self.key_t1,
        )
        self.assertEqual(status, 403)

    def test_05_disallowed_routes(self):
        s1, _ = self._req("GET", "/key/list", key=self.key_t1)
        s2, _ = self._req("POST", "/v1/embeddings", body={"model": "pipo"}, key=self.key_t1)
        self.assertEqual(s1, 404)
        self.assertEqual(s2, 404)

    def test_06_strips_params_and_swaps_auth(self):
        status, raw = self._req(
            "POST", "/v1/chat/completions",
            body={
                "model": "pipo",
                "messages": [{"role": "user", "content": "hi"}],
                "api_base": "http://evil.example",
                "api_key": "stolen",
                "metadata": {"x": 1},
                "mock_response": "bad",
            },
            key=self.key_t1,
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw), {"ok": True})
        rec = self.upstream.recorded[-1]
        for forbidden in ("api_base", "api_key", "metadata", "mock_response"):
            self.assertNotIn(forbidden, rec["body"])
        self.assertEqual(rec["body"]["user"], "t1")
        self.assertEqual(rec["headers"]["authorization"], "Bearer test-master")
        self.assertEqual(rec["headers"]["user-agent"], "pipo-remote/t1")

    def test_07_streaming_sse(self):
        status, raw = self._req(
            "POST", "/v1/chat/completions",
            body={"model": "pipo", "messages": [{"role": "user", "content": "hi"}], "stream": True},
            key=self.key_t1,
        )
        self.assertEqual(status, 200)
        text = raw.decode("utf-8")
        self.assertEqual(
            text,
            'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
            'data: [DONE]\n\n',
        )

    def test_08_rpm_limit(self):
        remote_door.PER_KEY_RPM = 3
        statuses = [self._req("GET", "/v1/models", key=self.key_t1)[0] for _ in range(4)]
        self.assertEqual(statuses, [200, 200, 200, 429])

    def test_09_body_too_large(self):
        remote_door.MAX_BODY = 100
        status, _ = self._req(
            "POST", "/v1/chat/completions",
            body={"model": "pipo", "messages": [{"role": "user", "content": "x" * 200}]},
            key=self.key_t1,
        )
        self.assertEqual(status, 413)

    def test_10_revoke_reloads_on_mtime(self):
        self.assertEqual(self._req("GET", "/v1/models", key=self.key_t1)[0], 200)
        time.sleep(0.05)
        remote_door.revoke_device("t1", self.keys_path)
        st = self.keys_path.stat()
        os.utime(self.keys_path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        self.assertEqual(self._req("GET", "/v1/models", key=self.key_t1)[0], 401)

    def test_11_brute_force_guard(self):
        for _ in range(11):
            self.assertEqual(self._req("GET", "/v1/models", key="sk-pipo-t1-nope")[0], 401)
        self.assertEqual(self._req("GET", "/v1/models", key=self.key_t1)[0], 429)

    def test_12_bad_keys_from_one_ip_dont_lock_out_others(self):
        bot = {"X-Forwarded-For": "203.0.113.9"}
        for _ in range(11):
            self.assertEqual(self._req("GET", "/v1/models", key="sk-pipo-t1-nope", headers=bot)[0], 401)
        self.assertEqual(self._req("GET", "/v1/models", key=self.key_t1, headers=bot)[0], 429)
        phone = {"X-Forwarded-For": "198.51.100.7"}
        self.assertEqual(self._req("GET", "/v1/models", key=self.key_t1, headers=phone)[0], 200)
        # a forged first hop doesn't help: the last hop (the one Funnel appends) is what counts
        forged = {"X-Forwarded-For": "198.51.100.7, 203.0.113.9"}
        self.assertEqual(self._req("GET", "/v1/models", key=self.key_t1, headers=forged)[0], 429)

    def test_13_cors_preflight_and_header(self):
        req = urllib.request.Request(f"{self.base}/v1/chat/completions", method="OPTIONS", headers={
            "Origin": "https://some-web-chat.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type, x-stainless-os",
        })
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 204)
            self.assertEqual(resp.headers["Access-Control-Allow-Origin"], "*")
            self.assertIn("x-stainless-os", resp.headers["Access-Control-Allow-Headers"])
            self.assertIn("POST", resp.headers["Access-Control-Allow-Methods"])
        self.assertEqual(len(self.upstream.recorded), 0)   # preflight never reaches LiteLLM
        bad = urllib.request.Request(f"{self.base}/key/list", method="OPTIONS")
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(bad, timeout=5)
        self.assertEqual(cm.exception.code, 404)
        req2 = urllib.request.Request(f"{self.base}/v1/models", headers={"Authorization": f"Bearer {self.key_t1}"})
        with urllib.request.urlopen(req2, timeout=5) as resp:
            self.assertEqual(resp.headers["Access-Control-Allow-Origin"], "*")

    def test_15_default_model(self):
        for body in ({"messages": [{"role": "user", "content": "hi"}]},
                     {"model": "default", "messages": [{"role": "user", "content": "hi"}]}):
            self.assertEqual(self._req("POST", "/v1/chat/completions", body=body, key=self.key_t1)[0], 200)
            self.assertEqual(self.upstream.recorded[-1]["body"]["model"], "nvidia-lightning")

    def test_16_responses_api(self):
        # Codex speaks only /v1/responses: allowed, Responses fields kept, everything else stripped
        body = {
            "model": "nemotron",
            "instructions": "be brief",
            "input": [{"role": "user", "content": [{"type": "input_text", "text": "hi"}]}],
            "tools": [{"type": "function", "name": "shell", "parameters": {"type": "object"}}],
            "reasoning": {"effort": "low"}, "store": False, "include": [], "prompt_cache_key": "abc",
            "previous_response_id": "resp_1", "background": True, "api_base": "http://evil.example",
            "messages": [{"role": "user", "content": "smuggled"}],
        }
        status, _ = self._req("POST", "/v1/responses", body=body, key=self.key_t1)
        self.assertEqual(status, 200)
        rec = self.upstream.recorded[-1]
        self.assertEqual(rec["path"], "/v1/responses")
        for kept in ("instructions", "input", "tools", "reasoning", "store", "include", "prompt_cache_key"):
            self.assertIn(kept, rec["body"])
        for gone in ("previous_response_id", "background", "api_base", "messages"):
            self.assertNotIn(gone, rec["body"])
        self.assertEqual(rec["body"]["user"], "t1")
        self.assertEqual(rec["headers"]["authorization"], "Bearer test-master")
        # same model rule and streaming as chat
        self.assertEqual(self._req("POST", "/responses", body={"model": "sched", "input": "hi"}, key=self.key_t1)[0], 403)
        status, raw = self._req("POST", "/v1/responses", body={"model": "pipo", "input": "hi", "stream": True}, key=self.key_t1)
        self.assertEqual(status, 200)
        self.assertIn(b"[DONE]", raw)
        # other /v1/responses/* paths (retrieve, delete, cancel) stay closed
        self.assertEqual(self._req("GET", "/v1/responses/resp_1", key=self.key_t1)[0], 404)

    def test_17_unknown_model_goes_to_default(self):
        # ChatGPT/Codex pickers send their own names; those go to the default, sched stays refused
        status, _ = self._req("POST", "/v1/responses", body={"model": "gpt-5.6-sol", "input": "hi"}, key=self.key_t1)
        self.assertEqual(status, 200)
        self.assertEqual(self.upstream.recorded[-1]["body"]["model"], remote_door.DEFAULT_MODEL)
        self.assertEqual(self._req("POST", "/v1/chat/completions", body={"model": "sched-cloud", "messages": []}, key=self.key_t1)[0], 403)
        self.assertEqual(self._req("POST", "/v1/chat/completions", body={"model": ["x"], "messages": []}, key=self.key_t1)[0], 403)

    def test_18_codex_catalog(self):
        old = remote_door.CODEX_CATALOG
        try:
            remote_door.CODEX_CATALOG = Path(self.tmpdir.name) / "cat.json"
            self.assertEqual(self._req("GET", "/v1/codex/models?client_version=1.0")[0], 401)   # key needed
            self.assertEqual(self._req("GET", "/v1/codex/models", key=self.key_t1)[0], 404)     # not built
            remote_door.CODEX_CATALOG.write_text('{"models": [{"slug": "nemotron"}]}', encoding="utf-8")
            status, raw = self._req("GET", "/v1/codex/models?client_version=1.0", key=self.key_t1)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)["models"][0]["slug"], "nemotron")
            self.assertEqual(len(self.upstream.recorded), 0)   # served by the door, never LiteLLM
        finally:
            remote_door.CODEX_CATALOG = old

    def test_14_other_key_headers(self):
        for h in ({"Authorization": f"bearer {self.key_t1}"}, {"X-Api-Key": self.key_t1}, {"Api-Key": self.key_t1}):
            self.assertEqual(self._req("GET", "/v1/models", headers=h)[0], 200, h)


if __name__ == "__main__":
    unittest.main()
