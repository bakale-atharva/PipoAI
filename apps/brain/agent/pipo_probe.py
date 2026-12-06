r"""pipo-probe: a live map of the local model in RAM and VRAM, for the Brain app's /brain/model page.

Once a second (only while someone is watching) it builds a frame:
  * MoE models (code, hard): a layers x experts grid. Each expert's weights are a byte range of the
    GGUF (gguf_map.py), memory-mapped by llama-server and streamed from the SSD. For every expert it
    samples 2 pages of each of its gate/up/down tensors and asks Windows, in one QueryWorkingSetEx
    call, which of those pages are in llama-server's working set. Cell value = fraction resident.
  * Dense fast model (all on the GPU): its layer sizes plus the process's dedicated and shared GPU
    memory. Shared above 320 MB means WDDM pushed part of it into system RAM ("demoted").
  * Always: system RAM, standby cache, VRAM, SSD read rate, which slots are busy, and live tok/s
    (from the router's /metrics).
Limit: pages cached in RAM but outside llama-server's working set (the standby list) count as not
resident, though reading them back is fast. The frame says so.

Frames go to a private Pusher channel (private-pipo-model, event "frame"). The probe asks Pusher
every 10 s whether the channel has subscribers and samples nothing otherwise, so it costs ~nothing
while nobody watches. Keys come from the environment (PUSHER_APP_ID, PUSHER_KEY, PUSHER_SECRET,
PUSHER_CLUSTER), which pipo-probe.ps1 fills from .env.local via Read-PipoEnv. Nothing listens on
a port: the laptop only sends.

Run:   pipo-probe.ps1                      (hidden daemon; start-all.ps1 does this)
Test:  python pipo_probe.py --print 30     (text map to the console for 30 s, no Pusher)
       python pipo_probe.py --json         (one frame as JSON)
"""
import argparse
import base64
import ctypes
import hashlib
import hmac
import http.client
import json
import os
import re
import sys
import threading
import time
import urllib.request
import zlib
from ctypes import wintypes as W
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gguf_map import load_map  # noqa: E402

ROUTER = "http://127.0.0.1:8080"
CHANNEL, EVENT = "private-pipo-model", "frame"
DEMOTE_SHARED_MB = 320            # same threshold as pipopiler-service.ps1
STATE = Path.home() / ".pipoai-brain" / "probe"
LOG = STATE / "probe.log"
NOTE = "Pages cached in the standby list (RAM outside llama-server's working set) show as not resident."

# ----------------------------------------------------------------------------- Windows APIs
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
pdh = ctypes.WinDLL("pdh")

PROCESS_QUERY_INFORMATION, PROCESS_VM_READ, PROCESS_QUERY_LIMITED = 0x0400, 0x0010, 0x1000
MEM_COMMIT, MEM_MAPPED = 0x1000, 0x40000


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", W.DWORD), ("PartitionId", W.WORD), ("RegionSize", ctypes.c_size_t),
                ("State", W.DWORD), ("Protect", W.DWORD), ("Type", W.DWORD)]


class WSEX(ctypes.Structure):     # PSAPI_WORKING_SET_EX_INFORMATION
    _fields_ = [("VirtualAddress", ctypes.c_void_p), ("VirtualAttributes", ctypes.c_size_t)]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", W.DWORD), ("dwMemoryLoad", W.DWORD), ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong), ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [("cb", W.DWORD), ("PageFaultCount", W.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", W.USHORT), ("MaximumLength", W.USHORT), ("Buffer", ctypes.c_void_p)]


k32.OpenProcess.restype = W.HANDLE
k32.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
k32.CloseHandle.argtypes = [W.HANDLE]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.VirtualQueryEx.argtypes = [W.HANDLE, ctypes.c_void_p, ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t]
k32.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
k32.GetExitCodeProcess.argtypes = [W.HANDLE, ctypes.POINTER(W.DWORD)]
k32.GetCurrentProcess.restype = W.HANDLE
k32.GetProcessTimes.argtypes = [W.HANDLE] + [ctypes.POINTER(W.FILETIME)] * 4
k32.CreateMutexW.restype = W.HANDLE
k32.CreateMutexW.argtypes = [ctypes.c_void_p, W.BOOL, W.LPCWSTR]
psapi.EnumProcesses.argtypes = [ctypes.POINTER(W.DWORD), W.DWORD, ctypes.POINTER(W.DWORD)]
psapi.GetMappedFileNameW.restype = W.DWORD
psapi.GetMappedFileNameW.argtypes = [W.HANDLE, ctypes.c_void_p, W.LPWSTR, W.DWORD]
psapi.QueryWorkingSetEx.restype = W.BOOL
psapi.QueryWorkingSetEx.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD]
psapi.GetProcessMemoryInfo.argtypes = [W.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), W.DWORD]
ntdll.NtQueryInformationProcess.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.ULONG, ctypes.POINTER(W.ULONG)]


def log(msg):
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > 1_000_000:
            LOG.replace(LOG.with_suffix(".log.old"))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")
    except OSError:
        pass


def process_command_line(pid):
    """Image path and command line of pid (None, None if it can't be read)."""
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return None, None
    try:
        n = W.DWORD(1024)
        img = ctypes.create_unicode_buffer(1024)
        if not k32.QueryFullProcessImageNameW(h, 0, img, ctypes.byref(n)):
            return None, None
        if not img.value.lower().endswith("llama-server.exe"):
            return img.value, None
        size = W.ULONG(0)
        ntdll.NtQueryInformationProcess(h, 60, None, 0, ctypes.byref(size))   # ProcessCommandLineInformation
        if not size.value:
            return img.value, None
        buf = ctypes.create_string_buffer(size.value)
        if ntdll.NtQueryInformationProcess(h, 60, buf, size, ctypes.byref(size)) != 0:
            return img.value, None
        us = UNICODE_STRING.from_buffer(buf)
        return img.value, ctypes.wstring_at(us.Buffer, us.Length // 2)
    finally:
        k32.CloseHandle(h)


def find_model_process(alias):
    """(pid, model path) of the llama-server child the router started with --alias <alias>."""
    arr = (W.DWORD * 4096)()
    got = W.DWORD()
    if not psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got)):
        return None, None
    for pid in arr[: got.value // 4]:
        img, cmd = process_command_line(pid)
        if not cmd or not re.search(r"--alias\s+" + re.escape(alias) + r"(\s|$)", cmd):
            continue
        m = re.search(r'(?:--model|-m)\s+(?:"([^"]+)"|(\S+))', cmd)
        return pid, (m.group(1) or m.group(2)) if m else None
    return None, None


class Remote:
    """llama-server's view of the model file: working-set residency and memory use."""

    def __init__(self, pid, file_name):
        self.pid = pid
        self.h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if not self.h:
            raise ctypes.WinError(ctypes.get_last_error())
        self.base = self._find_view(file_name.lower())

    def _find_view(self, name):
        mbi = MEMORY_BASIC_INFORMATION()
        addr, buf = 0, ctypes.create_unicode_buffer(1024)
        while k32.VirtualQueryEx(self.h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            if mbi.Type == MEM_MAPPED and mbi.State == MEM_COMMIT:
                if psapi.GetMappedFileNameW(self.h, ctypes.c_void_p(mbi.BaseAddress), buf, 1024):
                    if buf.value.lower().endswith(name):
                        return mbi.AllocationBase
            addr = (mbi.BaseAddress or 0) + mbi.RegionSize
            if addr >= 1 << 47:
                break
        return None

    def alive(self):
        code = W.DWORD()
        return bool(k32.GetExitCodeProcess(self.h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE

    def working_set_mb(self):
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        return psapi.GetProcessMemoryInfo(self.h, ctypes.byref(pmc), pmc.cb) and pmc.WorkingSetSize // 2**20

    def close(self):
        k32.CloseHandle(self.h)


class Sampler:
    """Page samples for every (layer, expert) cell, queried in one QueryWorkingSetEx call."""
    PER_TENSOR = 2

    def __init__(self, remote, lmap):
        self.remote, self.rows, self.cols = remote, lmap["n_layers"], lmap["n_expert"]
        self.cell_n = []          # samples per cell, in cell order (layer-major)
        self.expert_bytes = sum(L["expert_bytes"] for L in lmap["layers"])
        offs = []
        for L in lmap["layers"]:
            for e in range(self.cols):
                n = 0
                for t in L["experts"]:
                    if e >= t["n"]:
                        continue
                    for k in range(self.PER_TENSOR):
                        pos = t["per_expert"] * (2 * k + 1) // (2 * self.PER_TENSOR)   # 1/4 and 3/4 in
                        offs.append(t["offset"] + e * t["per_expert"] + pos)
                        n += 1
                self.cell_n.append(n)
        self.n = len(offs)
        self.arr = (WSEX * self.n)()
        base = remote.base
        for i, o in enumerate(offs):
            self.arr[i].VirtualAddress = base + (o & ~0xFFF)

    def sample(self):
        """Bytes, one per cell: 0..15 = fraction of its sampled pages that are resident."""
        if not psapi.QueryWorkingSetEx(self.remote.h, self.arr, ctypes.sizeof(self.arr)):
            raise ctypes.WinError(ctypes.get_last_error())
        valid = bytes(memoryview(self.arr).cast("B"))[8::16]   # low byte of VirtualAttributes; bit 0 = Valid
        out, i = bytearray(len(self.cell_n)), 0
        for c, n in enumerate(self.cell_n):
            if n:
                hit = sum(b & 1 for b in valid[i:i + n])
                out[c] = (hit * 15 + n // 2) // n
                i += n
        return bytes(out)


def pack_grid(cells):
    """4 bits per cell (high nibble first), zlib, base64: a 40 x 256 grid fits Pusher's 10 KB."""
    if len(cells) % 2:
        cells += b"\0"
    packed = bytes((cells[i] << 4) | cells[i + 1] for i in range(0, len(cells), 2))
    return base64.b64encode(zlib.compress(packed, 6)).decode()


# ----------------------------------------------------------------------------- PDH counters
class PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [("CStatus", W.DWORD), ("doubleValue", ctypes.c_double)]


class PDH_ITEM(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", PDH_FMT_COUNTERVALUE)]


for _fn in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhGetFormattedCounterArrayW"):
    getattr(pdh, _fn).restype = W.DWORD     # PDH_STATUS: 0x800007D2 would read as negative as c_int
pdh.PdhOpenQueryW.argtypes =[ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, W.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
pdh.PdhGetFormattedCounterArrayW.argtypes = [ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD),
                                             ctypes.POINTER(W.DWORD), ctypes.c_void_p]
PDH_FMT_DOUBLE, PDH_MORE_DATA = 0x200, 0x800007D2


class Counters:
    PATHS = {
        "gpu_ded": r"\GPU Process Memory(*)\Dedicated Usage",
        "gpu_sh": r"\GPU Process Memory(*)\Shared Usage",
        "vram": r"\GPU Adapter Memory(*)\Dedicated Usage",
        "disk": r"\PhysicalDisk(_Total)\Disk Read Bytes/sec",
        "sb_core": r"\Memory\Standby Cache Core Bytes",
        "sb_norm": r"\Memory\Standby Cache Normal Priority Bytes",
        "sb_res": r"\Memory\Standby Cache Reserve Bytes",
    }

    def __init__(self):
        self.q = ctypes.c_void_p()
        pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.q))
        self.c = {}
        for k, p in self.PATHS.items():
            h = ctypes.c_void_p()
            if pdh.PdhAddEnglishCounterW(self.q, p, 0, ctypes.byref(h)) == 0:
                self.c[k] = h
        pdh.PdhCollectQueryData(self.q)    # rate counters need two collections

    def collect(self):
        pdh.PdhCollectQueryData(self.q)

    def items(self, key):
        h = self.c.get(key)
        if not h:
            return {}
        size, count = W.DWORD(0), W.DWORD(0)
        if pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None) != PDH_MORE_DATA:
            return {}
        buf = ctypes.create_string_buffer(size.value)
        if pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf) != 0:
            return {}
        arr = ctypes.cast(buf, ctypes.POINTER(PDH_ITEM))
        return {arr[i].szName: arr[i].FmtValue.doubleValue for i in range(count.value) if arr[i].FmtValue.CStatus in (0, 1)}

    def total(self, key):
        return sum(self.items(key).values())

    def gpu_mb(self, pid):
        pre = f"pid_{pid}_"
        ded = sum(v for k, v in self.items("gpu_ded").items() if k.startswith(pre))
        sh = sum(v for k, v in self.items("gpu_sh").items() if k.startswith(pre))
        return int(ded / 2**20), int(sh / 2**20)


def vram_total_mb():
    try:
        import subprocess
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=0x08000000).stdout
        return int(out.split()[0])
    except Exception:
        return None


def ram_mb():
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    k32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullTotalPhys // 2**20, (m.ullTotalPhys - m.ullAvailPhys) // 2**20


# ----------------------------------------------------------------------------- router (background thread)
def http_json(path, timeout):
    with urllib.request.urlopen(ROUTER + path, timeout=timeout) as r:
        return json.loads(r.read())


class Router(threading.Thread):
    """Polls /models, /slots and /metrics every 2 s while sampling is on. llama-server answers
    between batches only, so a slow reply means busy, not down: the last good values are kept."""
    daemon = True

    def __init__(self):
        super().__init__()
        self.on = threading.Event()
        self.model = None
        self.slots = []
        self.gen_tps = 0.0
        self.totals = {}
        self._prev = None
        self.ok = False

    def run(self):
        while True:
            self.on.wait()
            try:
                data = http_json("/models", 5).get("data", [])
                self.model = next((m["id"] for m in data if (m.get("status") or {}).get("value") == "loaded"), None)
                self.ok = True
            except Exception:
                self.ok = False
            if self.model:
                q = "?model=" + urllib.request.quote(self.model)
                # live generation speed: each busy slot's n_decoded (tokens so far in this reply).
                # /metrics' totals only grow when a reply ends, so they can't give a live rate.
                try:
                    now, slots, rate = time.time(), [], 0.0
                    for s in http_json("/slots" + q, 2):
                        busy = bool(s.get("is_processing"))
                        nd = int(((s.get("next_token") or [{}])[0]).get("n_decoded") or 0)
                        prev = (self._prev or {}).get(s.get("id"))
                        if busy and prev and nd >= prev[1] and now > prev[0]:
                            rate += (nd - prev[1]) / (now - prev[0])
                        slots.append({"id": s.get("id"), "busy": busy,
                                      "phase": ("gen" if nd else "prompt") if busy else "idle", "n_decoded": nd})
                    self._prev = {s["id"]: (now, s["n_decoded"]) for s in slots}
                    self.slots, self.gen_tps = slots, rate
                except Exception:
                    pass
                try:                     # running totals and the server's own average speeds
                    with urllib.request.urlopen(ROUTER + "/metrics" + q, timeout=2) as r:
                        txt = r.read().decode()
                    v = {k: float(x) for k, x in re.findall(r"^llamacpp:(\w+) ([0-9.eE+-]+)$", txt, re.M)}
                    gs, ps = v.get("tokens_predicted_seconds_total", 0), v.get("prompt_seconds_total", 0)
                    self.totals = {"gen": int(v.get("tokens_predicted_total", 0)), "prompt": int(v.get("prompt_tokens_total", 0)),
                                   "avg_gen_tps": round(v.get("tokens_predicted_total", 0) / gs, 2) if gs else None,
                                   "avg_prompt_tps": round(v.get("prompt_tokens_total", 0) / ps, 1) if ps else None}
                except Exception:
                    pass
            else:
                self.slots, self.gen_tps, self._prev, self.totals = [], 0.0, None, {}
            time.sleep(2)


# ----------------------------------------------------------------------------- the probe
class Probe:
    def __init__(self):
        self.router = Router()
        self.router.start()
        self.counters = Counters()
        self.vram_total = vram_total_mb()
        self.tiers = json.loads(os.environ.get("PIPO_TIERS") or "{}")
        self.cur = None           # (alias, pid)
        self.remote = self.sampler = self.lmap = None
        self.seq = 0

    def start(self):
        self.router.on.set()

    def stop(self):
        self.router.on.clear()

    def _attach(self, alias):
        if self.cur and self.cur[0] == alias and self.remote and self.remote.alive():
            return
        self._detach()
        pid, path = find_model_process(alias)
        if not pid or not path or not os.path.exists(path):
            return
        self.lmap = load_map(path)
        self.remote = Remote(pid, os.path.basename(path))
        if self.lmap["n_expert"] and self.remote.base:
            self.sampler = Sampler(self.remote, self.lmap)
        self.cur = (alias, pid)
        log(f"attached to {alias} (pid {pid}, {self.lmap['n_layers']} layers, {self.lmap['n_expert']} experts"
            f"{', ' + str(self.sampler.n) + ' page samples' if self.sampler else ''})")

    def _detach(self):
        if self.remote:
            self.remote.close()
        self.cur = self.remote = self.sampler = self.lmap = None

    def frame(self):
        self.counters.collect()
        total, used = ram_mb()
        standby = sum(self.counters.total(k) for k in ("sb_core", "sb_norm", "sb_res")) / 2**20
        vram_used = max(self.counters.items("vram").values() or [0]) / 2**20
        f = {"v": 1, "t": int(time.time() * 1000), "seq": self.seq, "note": NOTE,
             "router": self.router.ok,
             "sys": {"ram_total_mb": total, "ram_used_mb": used, "standby_mb": int(standby),
                     "vram_total_mb": self.vram_total, "vram_used_mb": int(vram_used),
                     "disk_read_mbs": round(self.counters.total("disk") / 2**20, 1)},
             "llm": {"slots": self.router.slots, "gen_tps": round(self.router.gen_tps, 2), "totals": self.router.totals},
             "model": None}
        self.seq += 1
        alias = self.router.model
        if alias:
            try:
                self._attach(alias)
            except OSError as e:
                log(f"attach {alias}: {e}")
                self._detach()
        elif self.cur:
            self._detach()
        if not self.cur:
            return f
        L = self.lmap
        ded, sh = self.counters.gpu_mb(self.cur[1])
        f["model"] = {"id": alias, "tier": self.tiers.get(alias), "arch": L["arch"], "file": L["name"],
                      "n_layers": L["n_layers"], "n_expert": L["n_expert"], "n_expert_used": L["n_expert_used"],
                      "kind": "moe" if L["n_expert"] else "dense"}
        f["proc"] = {"pid": self.cur[1], "ws_mb": self.remote.working_set_mb(), "gpu_dedicated_mb": ded,
                     "gpu_shared_mb": sh, "demoted": sh > DEMOTE_SHARED_MB}
        if self.sampler:
            cells = self.sampler.sample()
            frac = sum(cells) / (15 * len(cells)) if cells else 0
            f["grid"] = {"enc": "nib4-zlib-b64", "rows": self.sampler.rows, "cols": self.sampler.cols,
                         "data": pack_grid(bytearray(cells))}
            f["resident"] = {"expert_mb": int(frac * self.sampler.expert_bytes / 2**20),
                             "expert_total_mb": int(self.sampler.expert_bytes / 2**20)}
            self._cells = cells
        else:
            # dense: per-layer MB; experts of a MoE model whose view wasn't found also land here
            f["layers"] = [round(x["bytes"] / 2**20, 1) for x in L["layers"]]
        return f


# ----------------------------------------------------------------------------- Pusher (HTTP API)
class Pusher:
    def __init__(self, app_id, key, secret, cluster):
        self.app_id, self.key, self.secret = app_id, key, secret.encode()
        self.host = f"api-{cluster}.pusher.com"
        self.conn = None

    def _request(self, method, path, params, body=b""):
        params = dict(params, auth_key=self.key, auth_timestamp=str(int(time.time())), auth_version="1.0")
        if body:
            params["body_md5"] = hashlib.md5(body).hexdigest()
        qs = "&".join(f"{k}={params[k]}" for k in sorted(params))
        sig = hmac.new(self.secret, f"{method}\n{path}\n{qs}".encode(), hashlib.sha256).hexdigest()
        url = f"{path}?{qs}&auth_signature={sig}"
        for attempt in (1, 2):
            try:
                if not self.conn:
                    self.conn = http.client.HTTPSConnection(self.host, timeout=10)
                self.conn.request(method, url, body=body or None,
                                  headers={"Content-Type": "application/json"} if body else {})
                r = self.conn.getresponse()
                data = r.read()
                if r.status >= 400:
                    raise RuntimeError(f"Pusher {method} {path}: HTTP {r.status} {data[:200]!r}")
                return json.loads(data or b"{}")
            except (OSError, http.client.HTTPException):
                self.conn = None
                if attempt == 2:
                    raise

    def occupied(self, channel):
        return bool(self._request("GET", f"/apps/{self.app_id}/channels/{channel}", {}).get("occupied"))

    def trigger(self, channel, event, data):
        body = json.dumps({"name": event, "channels": [channel], "data": data}, separators=(",", ":")).encode()
        self._request("POST", f"/apps/{self.app_id}/events", {}, body)


# ----------------------------------------------------------------------------- modes
def cpu_seconds():
    c, e, k, u = W.FILETIME(), W.FILETIME(), W.FILETIME(), W.FILETIME()
    k32.GetProcessTimes(k32.GetCurrentProcess(), ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u))
    ft = lambda f: ((f.dwHighDateTime << 32) | f.dwLowDateTime) / 1e7
    return ft(k) + ft(u)


def own_ws_mb():
    pmc = PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(pmc)
    psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.WorkingSetSize / 2**20


def run_print(secs):
    p = Probe()
    p.start()
    time.sleep(2.5)            # let the router thread report the loaded model
    t0, c0 = time.perf_counter(), cpu_seconds()
    while time.perf_counter() - t0 < secs:
        ts = time.perf_counter()
        f = p.frame()
        dt = (time.perf_counter() - ts) * 1000
        s, m = f["sys"], f["model"]
        head = (f"{time.perf_counter() - t0:5.1f}s RAM {s['ram_used_mb']}/{s['ram_total_mb']} MB (standby {s['standby_mb']}) "
                f"VRAM {s['vram_used_mb']}/{s['vram_total_mb']} SSD {s['disk_read_mbs']} MB/s "
                f"gen {f['llm']['gen_tps']} tok/s slots {''.join('B' if x['busy'] else '.' for x in f['llm']['slots'])}")
        if not m:
            print(head + "  | no model loaded", flush=True)
        elif "grid" in f:
            cells, cols = p._cells, f["grid"]["cols"]
            row = "".join(" " if sum(cells[r * cols:(r + 1) * cols]) == 0 else
                          ("#" if sum(cells[r * cols:(r + 1) * cols]) > 0.6 * 15 * cols else "+")
                          for r in range(f["grid"]["rows"]))
            print(f"{head} | {m['id']} experts {f['resident']['expert_mb']}/{f['resident']['expert_total_mb']} MB "
                  f"ws {f['proc']['ws_mb']} MB |{row}| {dt:.0f} ms {len(json.dumps(f))} B", flush=True)
        else:
            pr = f["proc"]
            print(f"{head} | {m['id']} dense {len(f['layers'])} layers, GPU {pr['gpu_dedicated_mb']} MB + shared "
                  f"{pr['gpu_shared_mb']} MB{' DEMOTED' if pr['demoted'] else ''} | {dt:.0f} ms {len(json.dumps(f))} B",
                  flush=True)
        time.sleep(max(0, 1 - (time.perf_counter() - ts)))
    el = time.perf_counter() - t0
    print(f"probe itself: CPU {100 * (cpu_seconds() - c0) / el / os.cpu_count():.2f}% of the machine "
          f"({100 * (cpu_seconds() - c0) / el:.1f}% of one core), RAM {own_ws_mb():.0f} MB", flush=True)


def run_daemon():
    mutex = k32.CreateMutexW(None, False, "Local\\PipoProbe")
    if ctypes.get_last_error() == 183:          # ERROR_ALREADY_EXISTS
        return
    keys = [os.environ.get(k) for k in ("PUSHER_APP_ID", "PUSHER_KEY", "PUSHER_SECRET", "PUSHER_CLUSTER")]
    if not all(keys):
        log("no PUSHER_* keys in the environment; nothing to publish, exiting")
        return
    pusher = Pusher(*keys)
    probe = Probe()
    log("started; publishing only while the channel has subscribers")
    watching, next_check, errors = False, 0.0, 0
    while True:
        now = time.time()
        if now >= next_check:
            next_check = now + 10
            try:
                w = pusher.occupied(CHANNEL)
                errors = 0
            except Exception as e:
                errors += 1
                if errors in (1, 10) or errors % 100 == 0:
                    log(f"occupancy check failed ({errors}x): {e}")
                w = False
                next_check = now + min(300, 10 * errors)
            if w != watching:
                watching = w
                (probe.start if w else probe.stop)()
                log("viewer connected: sampling at 1 Hz" if w else "no viewers: idle")
        if not watching:
            time.sleep(max(0.5, next_check - time.time()))
            continue
        ts = time.perf_counter()
        try:
            f = probe.frame()
            pusher.trigger(CHANNEL, EVENT, json.dumps(f, separators=(",", ":")))
        except Exception as e:
            log(f"frame/publish failed: {e}")
            time.sleep(5)
        time.sleep(max(0, 1 - (time.perf_counter() - ts)))
    k32.CloseHandle(mutex)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--print", type=float, metavar="SECONDS", help="print a text map locally (no Pusher)")
    ap.add_argument("--json", action="store_true", help="print one frame as JSON")
    a = ap.parse_args()
    if a.print:
        run_print(a.print)
    elif a.json:
        p = Probe()
        p.start()
        time.sleep(2.5)
        print(json.dumps(p.frame(), indent=1))
    else:
        try:
            run_daemon()
        except Exception as e:
            log(f"crashed: {e!r}")
            raise


if __name__ == "__main__":
    main()
