"""remote_door: Per-device key-checking front door in front of LiteLLM (CORE-139).

Loopback-only HTTP proxy (127.0.0.1:4100 -> LiteLLM 127.0.0.1:4000) exposed via Tailscale Funnel.
Checks per-device SHA-256 hashed Bearer keys, enforces model/route/parameter allowlists, brute-force
and rate/concurrency limits, and swaps in GATEWAY_MASTER_KEY before forwarding to LiteLLM.
Stdlib only.
"""
import argparse
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import sys
import threading
import time
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

UPSTREAM = ["127.0.0.1", 4000]                      # LiteLLM
KEYS = Path.home() / ".pipoai-brain" / "remote-keys.json"
LOG = Path(__file__).resolve().parent / "logs" / "remote-door.log"
ALLOWED_MODELS = {"pipo", "free", "free-small", "nemotron", "nvidia-lightning", "nvidia-bolt",
                  "freellm", "browser", "local-code", "local-hard"}
BLOCKED_MODELS = {"sched", "sched-cloud"}           # scheduled jobs' own routes: 403, never remapped
ALLOWED_PARAMS = {"model", "messages", "prompt", "stream", "stream_options", "temperature", "top_p",
                  "max_tokens", "max_completion_tokens", "stop", "presence_penalty", "frequency_penalty",
                  "seed", "tools", "tool_choice", "parallel_tool_calls", "response_format",
                  "logprobs", "top_logprobs"}
# OpenAI's Responses API (/v1/responses): what Codex and other newer agents send. LiteLLM turns it
# into a chat call for our groups. No previous_response_id / background / conversation: those need
# responses stored on the gateway, and spend logs are off.
RESPONSES_PARAMS = {"model", "input", "instructions", "stream", "stream_options", "temperature", "top_p",
                    "max_output_tokens", "tools", "tool_choice", "parallel_tool_calls", "reasoning",
                    "text", "include", "store", "prompt_cache_key", "truncation", "max_tool_calls",
                    "top_logprobs"}
MAX_BODY = 4 * 1024 * 1024                          # 4 MB (room for an image or two)
DEFAULT_MODEL = "nvidia-lightning"                  # Nemotron Lightning, thinking off: used when a request names no model
REPLY_TIMEOUT_S = 900                              # = the "pipo"/"sched" deployment timeout in litellm.config.yaml
# A coding agent (Codex) calls every 2-3 s and sends some requests in parallel; local-code also holds one
# open for ~50 s while it loads. 30/min and 2 at once made Codex give up with "exceeded retry limit".
PER_KEY_RPM = 120
PER_KEY_CONCURRENT = 6
BAD_AUTH_LIMIT = 10                                 # failed key checks per minute, per client IP
# Browser-based clients (web chat apps, PWAs on iOS/Android, extensions) send a CORS preflight first.
# Auth is a bearer key, never a cookie, so any origin may call; the key is what protects the door.
CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Max-Age": "600",
}
CORS_DEFAULT_HEADERS = "Authorization, Content-Type, X-Api-Key, Api-Key"
_CORS_REQ_HEADERS_RE = re.compile(r"^[A-Za-z0-9-]+(\s*,\s*[A-Za-z0-9-]+)*$")   # e.g. OpenAI SDK's x-stainless-*

_DEVICE_RE = re.compile(r"^[a-z0-9-]{1,20}$")
CODEX_CATALOG = Path(__file__).resolve().parent / "codex" / "pipo-models.json"   # built by codex_catalog.py
_CATALOG_ROUTE = "/v1/codex/models"                 # Codex's model_catalog_url: fills its model picker
_GET_ROUTES = {"/v1/models", "/models", _CATALOG_ROUTE}
_RESPONSES_ROUTES = {"/v1/responses", "/responses"}
_POST_ROUTES = {"/v1/chat/completions", "/chat/completions", "/v1/completions", "/completions"} | _RESPONSES_ROUTES
_LOG_LOCK = threading.Lock()


def _log_request(device, method, path, model, status, ms):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {device or '-'}  {method} {path}  {model or '-'}  {status}  {ms}ms"
    with _LOG_LOCK:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def _read_keys_file(keys_path):
    p = Path(keys_path)
    if not p.exists():
        return {"devices": {}}
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("devices"), dict):
        return {"devices": {}}
    return data


def _write_keys_file(keys_path, data):
    p = Path(keys_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _hash_key(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def add_device(name, keys_path=KEYS):
    """Create a per-device key, store only its SHA-256 hash, and return the raw key."""
    if not _DEVICE_RE.match(name):
        raise ValueError(f"invalid device name {name!r}; must match ^[a-z0-9-]{{1,20}}$")
    data = _read_keys_file(keys_path)
    existing = data["devices"].get(name)
    if existing and not existing.get("revoked"):
        raise ValueError(f"device {name!r} already exists and is not revoked")
    key = f"sk-pipo-{name}-{secrets.token_hex(24)}"
    data["devices"][name] = {
        "sha256": _hash_key(key),
        "created": datetime.now().isoformat(timespec="seconds"),
        "revoked": False,
    }
    _write_keys_file(keys_path, data)
    return key


def revoke_device(name, keys_path=KEYS):
    """Mark a device key as revoked."""
    data = _read_keys_file(keys_path)
    entry = data["devices"].get(name)
    if not entry:
        raise ValueError(f"device {name!r} not found")
    entry["revoked"] = True
    _write_keys_file(keys_path, data)


def list_devices(keys_path=KEYS):
    """Return list of (name, created, revoked) tuples without hashes."""
    data = _read_keys_file(keys_path)
    out = []
    for name, info in sorted(data["devices"].items()):
        out.append((name, str(info.get("created") or ""), bool(info.get("revoked"))))
    return out


class KeyStore:
    """Thread-safe key store that reloads automatically when file mtime changes."""

    def __init__(self, keys_path):
        self.keys_path = Path(keys_path)
        self._lock = threading.Lock()
        self._mtime_ns = None
        self._devices = {}

    def load_keys(self):
        with self._lock:
            try:
                st = self.keys_path.stat()
                mtime_ns = st.st_mtime_ns
            except FileNotFoundError:
                self._mtime_ns = None
                self._devices = {}
                return self._devices
            if mtime_ns != self._mtime_ns:
                data = _read_keys_file(self.keys_path)
                self._devices = data.get("devices", {})
                self._mtime_ns = mtime_ns
            return self._devices

    def authenticate(self, key):
        if not key:
            return None
        sha = _hash_key(key)
        devices = self.load_keys()
        for name, d in devices.items():
            if d.get("revoked"):
                continue
            expected = d.get("sha256")
            if isinstance(expected, str) and hmac.compare_digest(sha, expected):
                return name
        return None


class DoorServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, server_address, handler_class, upstream_port, keys_path, master_key):
        self.upstream_port = upstream_port
        self.key_store = KeyStore(keys_path)
        self.master_key = master_key
        self.state_lock = threading.Lock()
        self.bad_auth_times = {}   # client ip -> deque of failed-auth times
        self.rpm_times = {}
        self.inflight = {}
        super().__init__(server_address, handler_class)


class Door(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()

    def _client_ip(self):
        # Tailscale Funnel's proxy appends the real client to X-Forwarded-For; take the last hop it added
        # (earlier entries come from the client and can be forged). Without it, the socket address.
        xff = self.headers.get("X-Forwarded-For") or ""
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        return hops[-1][:64] if hops else self.client_address[0]

    def _api_key(self):
        # "Authorization: Bearer <key>" (any case), or X-Api-Key / Api-Key as some apps send
        auth = (self.headers.get("Authorization") or "").strip()
        if auth[:7].lower() == "bearer ":
            return auth[7:].strip()
        return (self.headers.get("X-Api-Key") or self.headers.get("Api-Key") or "").strip()

    def do_OPTIONS(self):
        """CORS preflight: no auth (browsers never send credentials on it); allows only our routes."""
        path = self._clean_path()
        if path not in _GET_ROUTES and path not in _POST_ROUTES:
            self.close_connection = True
            return self._error(404, "not found", "invalid_request_error")
        req = (self.headers.get("Access-Control-Request-Headers") or "").strip()
        allow = req if req and len(req) <= 1000 and _CORS_REQ_HEADERS_RE.match(req) else CORS_DEFAULT_HEADERS
        self.send_response(204)
        for k, v in CORS_HEADERS.items():
            if k != "Access-Control-Allow-Origin":   # end_headers adds it
                self.send_header(k, v)
        self.send_header("Access-Control-Allow-Headers", allow)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _reply(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return code

    def _error(self, code, message, err_type):
        return self._reply(code, {"error": {"message": message, "type": err_type}})

    def _clean_path(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        return path or "/"

    def _authorize(self, now):
        srv = self.server
        ip = self._client_ip()
        cutoff = now - 60.0
        with srv.state_lock:
            # per client IP, so bots probing the public URL can't lock your own devices out
            for k in [k for k, dq in srv.bad_auth_times.items() if not dq or dq[-1] < cutoff]:
                del srv.bad_auth_times[k]
            bad = srv.bad_auth_times.get(ip)
            while bad and bad[0] < cutoff:
                bad.popleft()
            if bad and len(bad) > BAD_AUTH_LIMIT:
                return None, (429, "too many bad keys, wait a minute", "rate_limit_error")

        device = srv.key_store.authenticate(self._api_key())
        if not device:
            with srv.state_lock:
                srv.bad_auth_times.setdefault(ip, deque()).append(now)
            return None, (401, "invalid or missing API key", "authentication_error")

        with srv.state_lock:
            dq = srv.rpm_times.setdefault(device, deque())
            cutoff = now - 60.0
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= PER_KEY_RPM:
                return device, (429, "rate limit exceeded", "rate_limit_error")
            dq.append(now)

            cur = srv.inflight.get(device, 0)
            if cur >= PER_KEY_CONCURRENT:
                return device, (429, "too many concurrent requests", "rate_limit_error")
            srv.inflight[device] = cur + 1

        return device, None

    def _release(self, device):
        if not device:
            return
        with self.server.state_lock:
            cur = self.server.inflight.get(device, 0)
            if cur <= 1:
                self.server.inflight.pop(device, None)
            else:
                self.server.inflight[device] = cur - 1

    def _handle_models(self, device, path):
        conn = http.client.HTTPConnection(UPSTREAM[0], self.server.upstream_port, timeout=30)
        try:
            headers = {
                "Authorization": f"Bearer {self.server.master_key}",
                "User-Agent": f"pipo-remote/{device}",
            }
            conn.request("GET", "/v1/models", headers=headers)
            sock = conn.sock
            resp = conn.getresponse()
            if sock is not None:
                sock.settimeout(3600)
            data = resp.read()
            if resp.status != 200:
                self.send_response(resp.status)
                self.send_header("Content-Type", resp.getheader("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return resp.status
            obj = json.loads(data.decode("utf-8"))
            filtered = [
                m for m in (obj.get("data") or [])
                if isinstance(m, dict) and m.get("id") in ALLOWED_MODELS
            ]
            # the default first: apps that pick "the first model" get Nemotron Lightning
            filtered.sort(key=lambda m: m.get("id") != DEFAULT_MODEL)
            return self._reply(200, {"object": "list", "data": filtered})
        except (OSError, http.client.HTTPException, ValueError) as e:
            return self._error(503, f"upstream unavailable: {e}", "service_unavailable")
        finally:
            conn.close()

    def _forward_post(self, device, path, body, stream):
        # 10 s to connect; then up to REPLY_TIMEOUT_S for the reply. A non-streaming reply only starts
        # when the model has finished, and a local answer or a cloud fallback chain can take minutes.
        conn = http.client.HTTPConnection(UPSTREAM[0], self.server.upstream_port, timeout=10)
        sent = False
        try:
            conn.connect()
            conn.sock.settimeout(REPLY_TIMEOUT_S)
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.server.master_key}",
                "User-Agent": f"pipo-remote/{device}",
            }
            conn.request("POST", path, body=body, headers=headers)
            sock = conn.sock
            resp = conn.getresponse()
            first = resp.read1(65536) if stream and resp.status == 200 else b""
            if sock is not None:
                sock.settimeout(3600)
            if resp.status != 200 or not stream:
                data = resp.read()
                self.send_response(resp.status)
                self.send_header("Content-Type", resp.getheader("Content-Type", "application/json"))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                sent = True
                self.wfile.write(data)
                return resp.status
            self.send_response(200)
            self.send_header("Content-Type", resp.getheader("Content-Type", "text/event-stream"))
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
            self.wfile.flush()
            return 200
        except (OSError, http.client.HTTPException) as e:
            if not sent:
                return self._error(503, f"upstream unavailable: {e}", "service_unavailable")
            return 503
        finally:
            conn.close()

    def _dispatch(self):
        t0 = time.time()
        path = self._clean_path()
        method = self.command
        device = "-"
        model = "-"
        status = 500
        acquired = False
        try:
            allowed = (method == "GET" and path in _GET_ROUTES) or (method == "POST" and path in _POST_ROUTES)
            if not allowed:
                self.close_connection = True
                status = self._error(404, "not found", "invalid_request_error")
                return

            authed_device, err = self._authorize(t0)
            if authed_device:
                device = authed_device
            if err:
                if err[0] == 429:
                    model = "(" + err[1] + ")"   # which limit: per-minute, concurrent, bad keys
                self.close_connection = True
                status = self._error(*err)
                return
            acquired = True

            if method == "GET" and path == _CATALOG_ROUTE:
                try:
                    data = json.loads(CODEX_CATALOG.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    status = self._error(404, "no Codex catalog; run gateway/codex_catalog.py", "invalid_request_error")
                    return
                status = self._reply(200, data)
                return
            if method == "GET":
                status = self._handle_models(device, path)
                return

            raw_len = self.headers.get("Content-Length")
            try:
                length = int(raw_len) if raw_len is not None else -1
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                self.close_connection = True
                status = self._error(413, f"request body missing Content-Length or exceeds {MAX_BODY} bytes", "invalid_request_error")
                return

            raw_body = self.rfile.read(length) if length else b""
            try:
                req = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                status = self._error(400, "invalid JSON body", "invalid_request_error")
                return
            if not isinstance(req, dict):
                status = self._error(400, "JSON body must be an object", "invalid_request_error")
                return

            req_model = req.get("model")
            if req_model in (None, "", "default"):
                req_model = req["model"] = DEFAULT_MODEL
            if isinstance(req_model, str) and req_model:
                model = req_model
            if isinstance(req_model, str) and req_model not in ALLOWED_MODELS and req_model not in BLOCKED_MODELS:
                # an app's own model name (ChatGPT/Codex picker: "gpt-5.6-sol", ...): use our default
                # instead of failing. Only the scheduled jobs' routes are refused outright.
                req_model = req["model"] = DEFAULT_MODEL
                model = f"{model}->{DEFAULT_MODEL}"[:60]
            if not isinstance(req_model, str) or req_model not in ALLOWED_MODELS:
                allowed_list = ", ".join(sorted(ALLOWED_MODELS))
                status = self._error(403, f"model not allowed; use one of: {allowed_list}", "permission_error")
                return

            params = RESPONSES_PARAMS if path in _RESPONSES_ROUTES else ALLOWED_PARAMS
            clean = {k: v for k, v in req.items() if k in params}
            clean["user"] = device
            forward_body = json.dumps(clean).encode("utf-8")
            status = self._forward_post(device, path, forward_body, bool(clean.get("stream")))
        finally:
            if acquired:
                self._release(device)
            ms = int((time.time() - t0) * 1000)
            _log_request(device, method, path, model, status, ms)

    def do_GET(self):
        self._dispatch()

    def do_POST(self):
        self._dispatch()

    def do_PUT(self):
        self._dispatch()

    def do_DELETE(self):
        self._dispatch()

    def do_PATCH(self):
        self._dispatch()

    def do_HEAD(self):
        self._dispatch()


def make_server(port=4100, upstream_port=4000, keys_path=KEYS):
    master_key = os.environ.get("GATEWAY_MASTER_KEY", "").strip()
    if not master_key:
        raise RuntimeError("GATEWAY_MASTER_KEY is not set")
    return DoorServer(("127.0.0.1", port), Door, upstream_port, keys_path, master_key)


def main():
    ap = argparse.ArgumentParser(description="Per-device key-checking front door for LiteLLM")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_serve = sub.add_parser("serve", help="Run the loopback HTTP front door")
    p_serve.add_argument("--port", type=int, default=4100)
    p_serve.add_argument("--upstream-port", type=int, default=UPSTREAM[1])
    p_serve.add_argument("--keys", type=Path, default=KEYS)

    p_add = sub.add_parser("add", help="Create a key for a device")
    p_add.add_argument("name", help="Device name (^[a-z0-9-]{1,20}$)")
    p_add.add_argument("--keys", type=Path, default=KEYS)

    p_list = sub.add_parser("list", help="List configured devices")
    p_list.add_argument("--keys", type=Path, default=KEYS)

    p_rev = sub.add_parser("revoke", help="Revoke a device key")
    p_rev.add_argument("name", help="Device name")
    p_rev.add_argument("--keys", type=Path, default=KEYS)

    a = ap.parse_args()
    if a.cmd == "serve":
        if not os.environ.get("GATEWAY_MASTER_KEY", "").strip():
            print("remote_door: GATEWAY_MASTER_KEY is required", file=sys.stderr)
            return 2
        srv = make_server(a.port, a.upstream_port, a.keys)
        print(f"remote_door listening on 127.0.0.1:{a.port} -> 127.0.0.1:{a.upstream_port}", flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return 0
    if a.cmd == "add":
        try:
            key = add_device(a.name, a.keys)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        print(f"Key for {a.name} (shown once, copy it now):")
        print(key)
        return 0
    if a.cmd == "list":
        rows = list_devices(a.keys)
        if not rows:
            print("No devices configured.")
            return 0
        for name, created, revoked in rows:
            print(f"{name}\t{created}\trevoked={str(revoked).lower()}")
        return 0
    if a.cmd == "revoke":
        try:
            revoke_device(a.name, a.keys)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        print(f"Revoked {a.name}.")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
