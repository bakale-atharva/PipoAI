"""Scheduled tasks for the /brain/scheduled page (Velo CORE-123/124/129). Imported by pipo_probe.py.

Sync: POST BRAIN_URL/api/schedules/sync, signed like api/control (HMAC-SHA256 with BRAIN_INGEST_SECRET over
"sched.{ts}.{body}"). The body carries a snapshot (when it changed, or as a heartbeat) and the results of
ops run since the last sync; the reply is every op still pending (edits made on the page, kept in the
website's store while the laptop was off). Every 3 s while the page is open (Pusher channel
private-pipo-sched has subscribers), every 5 min otherwise. Snapshots and results also go out on Pusher
while the page is open.

Ops run one at a time in a worker thread. Nothing from the website reaches a shell: OpenClaw runs as
[node.exe, openclaw.mjs, ...argv] and Windows tasks only through sched_win.ps1.

Priority: OpenClaw cron jobs in the page's order get seconds offsets (rank 0 -> :00, 1 -> :10 ... max :50)
so the top job reaches the local slot first (gateway/local_gate.py). The 5-field expression the user
typed is kept in ~/.pipoai-brain/sched/meta.json. Test: python sched_sync.py --snapshot | --once
"""
import argparse
import fnmatch
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

CHANNEL = "private-pipo-sched"
STATE = Path.home() / ".pipoai-brain" / "sched"
META = STATE / "meta.json"
WIN_PS1 = Path(__file__).with_name("sched_win.ps1")
OPENCLAW_JSON = Path.home() / ".openclaw" / "openclaw.json"
ROUTER = "http://127.0.0.1:8080"
LOCAL_MODEL, LOCAL_SLOT = "qwen3.5-4b", 1
AUTO = "gateway/sched"
LOCAL_FALLBACK = "llamacpp/qwen3.5-4b"
WIN_TASKS = ("PipoAI brain-update", "PipoAI Hermes learn-nightly")
SYNC_LIVE_S, SYNC_IDLE_S = 3, 300
SNAP_LIVE_S = 10
UPLOAD_LIVE_MIN_S, HEARTBEAT_S = 60, 1800
RUN_TTL_S = 300
OFFSET_STEP_S, OFFSET_MAX_S = 10, 50
PUSHER_MAX = 9500
CRON5 = re.compile(r"^[0-9*,/-]+( [0-9*,/-]+){4}$")
TZ = re.compile(r"^[A-Za-z]+(/[A-Za-z0-9_+-]+){0,2}$")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
NO_WINDOW = 0x08000000


LOGGER = None   # pipo_probe.py sets this to its log(); never import pipo_probe from here


def _log(msg):
    if LOGGER:
        LOGGER(f"sched: {msg}")
    else:
        print(f"sched: {msg}", flush=True)


def _tail(text, n=3):
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return [re.sub(r"(?i)(token|secret|key|password)\S*\s*[:=]\s*\S+", r"\1=***", ln)[:200] for ln in lines[-n:]]


# ---------------------------------------------------------------- OpenClaw and Windows calls
def openclaw_cmd():
    """[node.exe, openclaw.mjs] read from pnpm's openclaw.ps1 shim, so no shell is ever involved."""
    shim = Path(os.environ.get("LOCALAPPDATA", "")) / "pnpm" / "bin" / "openclaw.ps1"
    m = re.search(r'"([^"]+openclaw\.mjs)"', shim.read_text(encoding="utf-8"))
    if not m:
        raise RuntimeError(f"openclaw.mjs not found in {shim}")
    node = shim.with_name("node.exe")
    node = str(node) if node.exists() else shutil.which("node")
    if not node:
        raise RuntimeError("node.exe not found")
    return [node, m.group(1)]


_OC = None


def oc(*args, timeout=120):
    global _OC
    _OC = _OC or openclaw_cmd()
    p = subprocess.run([*_OC, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("; ".join(_tail(p.stdout + "\n" + p.stderr)) or f"exit {p.returncode}")
    return p.stdout


def oc_json(*args):
    out = oc(*args)
    return json.loads(out[out.find("{"):] if "{" in out else out)   # skip any banner line


def win(*args, timeout=60):
    p = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(WIN_PS1), *args],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("; ".join(_tail(p.stdout + "\n" + p.stderr)) or f"exit {p.returncode}")
    return p.stdout


def router_json(path):
    with urllib.request.urlopen(ROUTER + path, timeout=2) as r:
        return json.loads(r.read())


# ---------------------------------------------------------------- meta (order + typed expressions)
def load_meta():
    try:
        m = json.loads(META.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        m = {}
    m.setdefault("order", [])
    m.setdefault("base", {})   # key -> {"expr": 5-field, "tz": str|None, "compiled": what OpenClaw holds}
    return m


def save_meta(m):
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = META.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, indent=1), encoding="utf-8")
    os.replace(tmp, META)


# ---------------------------------------------------------------- snapshot
def model_list():
    cfg = json.loads(OPENCLAW_JSON.read_text(encoding="utf-8"))
    allow = (((cfg.get("agents") or {}).get("defaults") or {}).get("modelPolicy") or {}).get("allow") or ["gateway/*", "llamacpp/*"]
    out = [{"ref": AUTO, "label": "Auto: local Qwen if free, else cloud", "local": False}]
    for prov, p in (((cfg.get("models") or {}).get("providers")) or {}).items():
        for m in (p or {}).get("models") or []:
            ref = f"{prov}/{m.get('id')}"
            if ref == AUTO or not any(fnmatch.fnmatch(ref, pat) for pat in allow):
                continue
            out.append({"ref": ref, "label": m.get("name") or ref, "local": prov == "llamacpp"})
    return out


def local_state():
    try:
        data = router_json("/models").get("data", [])
        loaded = next((m.get("id") for m in data if (m.get("status") or {}).get("value") == "loaded"), None)
        busy = None
        if loaded == LOCAL_MODEL:
            s = next((s for s in router_json(f"/slots?model={LOCAL_MODEL}") if s.get("id") == LOCAL_SLOT), None)
            busy = bool(s and s.get("is_processing"))
        return {"loaded": loaded, "slotBusy": busy}
    except Exception:
        return {"loaded": None, "slotBusy": None}


def openclaw_jobs(meta):
    data = oc_json("automations", "list", "--all", "--json")
    jobs = []
    for j in data.get("jobs", []):
        key = "oc:" + str(j.get("id"))
        s = j.get("schedule") or {}
        st = j.get("state") or {}
        p = j.get("payload") or {}
        d = j.get("delivery") or {}
        if s.get("kind") == "cron":
            expr = s.get("expr", "")
            b = meta["base"].get(key) or {}
            if b.get("compiled") == expr:
                expr = b.get("expr", expr)     # show what the user typed, not the seconds offset
            sched = {"kind": "cron", "expr": expr, "tz": s.get("tz")}
        elif s.get("kind") == "every":
            sched = {"kind": "every", "everyMs": int(s.get("everyMs") or 0)}
        else:
            sched = {"kind": "other", "text": json.dumps(s)[:120]}
        last = st.get("lastRunStatus") or st.get("lastStatus")
        err = st.get("lastError")
        jobs.append({
            "key": key, "source": "openclaw",
            "name": str(j.get("displayName") or j.get("name") or key)[:120],
            "enabled": bool(j.get("enabled")),
            "managed": bool(j.get("declarationKey")),
            "schedule": sched,
            "model": p.get("model"),
            "deliveryTo": d.get("to") if d.get("mode") == "announce" else None,
            "status": j.get("status") or "unknown",
            "nextRunAt": st.get("nextRunAtMs") or j.get("nextRunAtMs"),
            "lastRunAt": st.get("lastRunAtMs") or j.get("lastRunAtMs"),
            "lastDurationMs": st.get("lastDurationMs"),
            "lastResult": (f"{last}: {str(err)[:160]}" if err else last),
        })
    order = [k for k in meta["order"] if any(j["key"] == k for j in jobs)]
    rest = sorted((j for j in jobs if j["key"] not in order), key=lambda j: j["nextRunAt"] or 9e15)
    by_key = {j["key"]: j for j in jobs}
    return [by_key[k] for k in order] + list(rest)


def windows_jobs():
    out = []
    for t in json.loads(win("-Action", "list") or "[]"):
        res = t.get("lastResult")
        out.append({
            "key": "win:" + t["name"], "source": "windows", "name": t["name"], "enabled": bool(t.get("enabled")),
            "managed": False, "schedule": {"kind": "daily", "times": list(t.get("times") or [])},
            "model": None, "deliveryTo": None,
            "status": "disabled" if not t.get("enabled") else ("running" if t.get("running") else ("ok" if res in (0, None) else "error")),
            "nextRunAt": t.get("nextRun"), "lastRunAt": t.get("lastRun"), "lastDurationMs": None,
            "lastResult": None if res is None else ("ok" if res == 0 else f"exit 0x{int(res) & 0xffffffff:x}"),
        })
    return out


def take_snapshot():
    meta = load_meta()
    oc_list = openclaw_jobs(meta)
    try:
        win_list = windows_jobs()
    except Exception as e:
        _log(f"windows tasks unreadable: {e}")
        win_list = []
    return {
        "v": 1, "t": int(time.time() * 1000),
        "jobs": oc_list + win_list,
        "models": model_list(),
        "deliveries": sorted({j["deliveryTo"] for j in oc_list if j["deliveryTo"]}),
        "local": local_state(),
    }


def snap_hash(s):
    return hashlib.sha256(json.dumps({k: v for k, v in s.items() if k != "t"}, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------- applying ops
class OpError(Exception):
    pass


def _job_id(key):
    if not key.startswith("oc:") or not UUID.match(key[3:]):
        raise OpError(f"bad key {key!r}")
    return key[3:]


def compile_job(meta, key, current_expr, tz):
    """Give one OpenClaw cron job its priority seconds. Returns True when OpenClaw was edited."""
    b = meta["base"].setdefault(key, {})
    if "expr" not in b:
        if not CRON5.match(current_expr or ""):
            return False                    # 6-field or unknown expression set elsewhere: leave it
        b["expr"], b["tz"] = current_expr, tz
    if key not in meta["order"]:
        meta["order"].append(key)
    rank = meta["order"].index(key)
    compiled = f"{min(rank * OFFSET_STEP_S, OFFSET_MAX_S)} {b['expr']}"
    if b.get("compiled") == compiled:
        return False                        # OpenClaw already holds this exact expression
    args = ["automations", "edit", _job_id(key), "--cron", compiled, "--exact"]
    if b.get("tz"):
        args += ["--tz", b["tz"]]
    oc(*args, "--json")
    b["compiled"] = compiled
    return True


def apply_op(op, snapshot):
    """Run one op. Returns tail lines; raises OpError/RuntimeError on failure."""
    kind, key = op.get("kind"), str(op.get("key") or "")
    if kind == "run" and time.time() - float(op.get("at", 0)) / 1000 > RUN_TTL_S:
        raise OpError("expired: a Run now older than 5 minutes is not run")
    if key.startswith("win:"):
        task = key[4:]
        if task not in WIN_TASKS:
            raise OpError(f"unknown Windows task {task!r}")
        if kind in ("enable", "disable", "run"):
            return _tail(win("-Action", kind, "-Task", task))
        if kind == "setTimes":
            times = [str(t) for t in op.get("times") or []]
            if not 1 <= len(times) <= 8 or not all(HHMM.match(t) for t in times):
                raise OpError("times must be 1-8 HH:MM values")
            return _tail(win("-Action", "settimes", "-Task", task, "-Times", ",".join(times)))
        raise OpError(f"{kind} is not possible for a Windows task")

    jobs = {j["key"]: j for j in snapshot["jobs"]} if snapshot else {}
    meta = load_meta()
    try:
        if kind in ("enable", "disable", "run"):
            oc("automations", kind, _job_id(key), "--json")
            return [{"enable": "enabled", "disable": "disabled", "run": "run started"}[kind]]
        if kind == "delete":
            oc("automations", "rm", _job_id(key), "--json")
            meta["order"] = [k for k in meta["order"] if k != key]
            meta["base"].pop(key, None)
            return ["deleted"]
        if kind == "setModel":
            model = str(op.get("model") or "")
            refs = {m["ref"] for m in model_list()}
            if model and model not in refs:
                raise OpError(f"model {model!r} is not in OpenClaw's model list")
            if (jobs.get(key) or {}).get("managed"):
                raise OpError("this job is managed by OpenClaw (memory-core); its model can't be changed here")
            if not model:
                oc("automations", "edit", _job_id(key), "--clear-model", "--clear-fallbacks", "--json")
                return ["model: agent default"]
            # gateway models fall back to local Qwen if the gateway is down; local models need none
            fb = ["--fallbacks", LOCAL_FALLBACK] if model.startswith("gateway/") else ["--clear-fallbacks"]
            oc("automations", "edit", _job_id(key), "--model", model, *fb, "--json")
            return [f"model: {model}"]
        if kind == "setCron":
            expr, tz = str(op.get("expr") or "").strip(), str(op.get("tz") or "").strip()
            if not CRON5.match(expr) or (tz and not TZ.match(tz)):
                raise OpError("schedule must be 5 cron fields (minute hour day month weekday) and an IANA timezone")
            if (jobs.get(key) or {}).get("managed"):
                raise OpError("this job is managed by OpenClaw (memory-core); its schedule can't be changed here")
            meta["base"][key] = {"expr": expr, "tz": tz or None}
            compile_job(meta, key, None, tz or None)
            return [f"schedule {expr} {tz}".strip()]
        if kind == "reorder":
            order = [str(k) for k in op.get("order") or [] if str(k).startswith("oc:")]
            meta["order"] = order + [k for k in meta["order"] if k not in order]
            edited = 0
            for k in meta["order"]:
                j = jobs.get(k)
                if j and j["schedule"]["kind"] == "cron" and not j["managed"]:
                    edited += compile_job(meta, k, j["schedule"]["expr"] if CRON5.match(j["schedule"]["expr"]) else None,
                                          j["schedule"].get("tz"))
            return [f"order saved; {edited} schedule(s) re-timed"]
        if kind == "create":
            name, msg = str(op.get("name") or "").strip(), str(op.get("message") or "").strip()
            expr, tz = str(op.get("expr") or "").strip(), str(op.get("tz") or "").strip()
            model, to = str(op.get("model") or AUTO), op.get("deliverTo")
            if not name or len(name) > 80 or not msg or len(msg) > 4000:
                raise OpError("name (1-80 chars) and prompt (1-4000 chars) are required")
            if not CRON5.match(expr) or (tz and not TZ.match(tz)):
                raise OpError("bad schedule")
            if model not in {m["ref"] for m in model_list()}:
                raise OpError(f"model {model!r} is not in OpenClaw's model list")
            snap_to = set(snapshot.get("deliveries") or []) if snapshot else set()
            if to is not None and to not in snap_to:
                raise OpError("deliver-to must be one of the targets existing jobs already use")
            rank = len(meta["order"])
            compiled = f"{min(rank * OFFSET_STEP_S, OFFSET_MAX_S)} {expr}"
            args = ["automations", "add", "--cron", compiled, "--exact", "--name", name, "--message", msg,
                    "--agent", "max", "--session", "isolated", "--model", model]
            if tz:
                args += ["--tz", tz]
            if model.startswith("gateway/"):
                args += ["--fallbacks", LOCAL_FALLBACK]
            args += ["--announce", "--to", to] if to else ["--no-deliver"]
            res = oc_json(*args, "--json")
            new_id = str((res.get("job") or res).get("id"))
            key = "oc:" + new_id
            meta["order"].append(key)
            meta["base"][key] = {"expr": expr, "tz": tz or None, "compiled": compiled}
            return [f"created {name}"]
        raise OpError(f"unknown op {kind!r}")
    finally:
        save_meta(meta)


# ---------------------------------------------------------------- the sync loop (called from pipo_probe)
class Schedules:
    def __init__(self, pusher):
        self.pusher = pusher
        self.url = os.environ.get("BRAIN_URL", "").rstrip("/")
        self.secret = os.environ.get("BRAIN_INGEST_SECRET", "").encode()
        self.ready = bool(self.url) and len(self.secret) >= 32
        self.watching = False
        self.busy = False
        self.next_sync = 0.0
        self.next_snap = 0.0
        self.snapshot = None
        self.uploaded_hash, self.uploaded_at = None, 0.0
        self.done = []          # results not yet acknowledged by the website
        self.seen = set()       # op ids already run
        self.errors = 0

    def tick(self, watching):
        if watching != self.watching:
            self.watching = watching
            self.next_sync = self.next_snap = 0.0
        if not self.ready or self.busy or time.time() < min(self.next_sync, self.next_snap):
            return
        self.busy = True
        threading.Thread(target=self._cycle, name="sched-sync", daemon=True).start()

    def _publish(self, event, data):
        if not self.watching or self.pusher is None:
            return
        body = json.dumps(data, separators=(",", ":"))
        if event == "snapshot" and len(body) > PUSHER_MAX:
            body = json.dumps({"t": data["t"], "big": True})
        try:
            self.pusher.trigger(CHANNEL, event, body)
        except Exception as e:
            _log(f"publish {event} failed: {e}")

    def _post(self, payload):
        body = json.dumps(payload, separators=(",", ":"))
        ts = str(int(time.time()))
        sig = hmac.new(self.secret, f"sched.{ts}.{body}".encode(), hashlib.sha256).hexdigest()
        req = urllib.request.Request(f"{self.url}/api/schedules/sync", data=body.encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Brain-Timestamp": ts,
                                              "X-Brain-Signature": f"sha256={sig}"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")

    def _snap(self):
        self.snapshot = take_snapshot()
        self._publish("snapshot", self.snapshot)

    def _cycle(self):
        try:
            now = time.time()
            if now >= self.next_snap or self.snapshot is None:
                self._snap()
                self.next_snap = now + (SNAP_LIVE_S if self.watching else SYNC_IDLE_S)
            if now >= self.next_sync:
                h = snap_hash(self.snapshot)
                min_gap = UPLOAD_LIVE_MIN_S if self.watching else 0
                send_snap = (h != self.uploaded_hash and now - self.uploaded_at >= min_gap) or now - self.uploaded_at >= HEARTBEAT_S
                done, self.done = self.done, []
                try:
                    reply = self._post({"snapshot": self.snapshot if send_snap else None, "done": done})
                    self.errors = 0
                except Exception as e:
                    self.done = done + self.done          # try again next time
                    self.errors += 1
                    if self.errors in (1, 10) or self.errors % 100 == 0:
                        _log(f"sync failed ({self.errors}x): {e}")
                    self.next_sync = now + min(SYNC_IDLE_S, (SYNC_LIVE_S if self.watching else 30) * self.errors)
                    return
                if send_snap:
                    self.uploaded_hash, self.uploaded_at = h, now
                ran = 0
                for op in reply.get("ops") or []:
                    oid = str(op.get("id"))
                    if oid in self.seen:
                        continue
                    self.seen.add(oid)
                    t0 = time.time()
                    try:
                        tail, ok = apply_op(op, self.snapshot), True
                    except Exception as e:
                        tail, ok = [str(e)[:200]], False
                    _log(f"op {op.get('kind')} {op.get('key', '')} {'ok' if ok else 'FAILED'} in {time.time() - t0:.1f}s")
                    res = {"id": oid, "kind": op.get("kind"), "ok": ok, "at": int(time.time() * 1000), "tail": tail}
                    self.done.append(res)
                    self._publish("result", res)
                    ran += 1
                if ran:
                    self._snap()                          # show the new state at once
                    self.next_sync = 0.0                  # acknowledge right away
                else:
                    self.next_sync = now + (SYNC_LIVE_S if self.watching else SYNC_IDLE_S)
        except Exception as e:
            _log(f"cycle failed: {e}")
            self.next_snap = time.time() + 30
        finally:
            self.busy = False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snapshot", action="store_true", help="print one snapshot as JSON")
    ap.add_argument("--once", action="store_true", help="one sync with BRAIN_URL (or --url), then exit")
    ap.add_argument("--url", help="override BRAIN_URL, e.g. http://localhost:3000")
    a = ap.parse_args()
    if a.snapshot:
        print(json.dumps(take_snapshot(), indent=1))
        return
    if a.once:
        if a.url:
            os.environ["BRAIN_URL"] = a.url
        s = Schedules(None)
        if not s.ready:
            raise SystemExit("BRAIN_URL and BRAIN_INGEST_SECRET (32+ chars) must be set")
        s.busy = True
        s._cycle()
        if s.done:                     # ops ran: send their results
            s.busy = True
            s.next_sync = 0
            s._cycle()
        print(json.dumps({"uploaded": bool(s.uploaded_at), "results": s.done or "acknowledged"}, indent=1))


if __name__ == "__main__":
    main()
