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
  * MoE models with the expert trace on (PIPO_TRACE=1, Phase C2): which helpers the router picked.
    "heat" = decayed picks per (layer, expert), "recent" = the exact layer-by-layer picks of the last
    tokens (for replay), "act" = tokens/s and phase counted from the trace. See class Trace.
    Frames are trimmed to 9 KB (oldest replay tokens first).
  * The Model frame also carries the gateway's cloud calls ("cloud": running now + the last few),
    tailed from ~\.pipoai-brain\gateway\activity.jsonl by CloudTail (CORE-137). No prompts or replies.
Limit: pages cached in RAM but outside llama-server's working set (the standby list) count as not
resident, though reading them back is fast. The frame says so.

Frames go to a private Pusher channel (private-pipo-model, event "frame"). The probe asks Pusher
every 10 s whether the channel has subscribers and samples nothing otherwise, so it costs ~nothing
while nobody watches. Keys come from the environment (PUSHER_APP_ID, PUSHER_KEY, PUSHER_SECRET,
PUSHER_CLUSTER), which pipo-probe.ps1 fills from .env.local via Read-PipoEnv. Nothing listens on
a port: the laptop only sends.

Live recall (the /brain/memory page): a second channel, private-pipo-memory, with its own occupancy
check. While it has subscribers the probe tails ~\.pipoai-brain\recall-events.jsonl (written by
recall_server.py) and publishes each new lookup as event "recall": time, lookup ms, and the file and
section of each note returned, plus the day's count. Never the question.

Controls (the /brain/settings page): a third channel, private-pipo-control. While it has subscribers
the probe publishes service status every 3 s (OpenClaw gateway, Hermes gateway, Pipopiler) and asks
BRAIN_URL/api/control every 2 s for a button press, signed with BRAIN_INGEST_SECRET (HMAC over
"control.{ts}."). It runs only the commands in control_table(), one at a time, and publishes the
result. Still no listening port: the laptop asks, the website never calls in. The probe never stops
itself, so the page can always start things again.

Scheduled tasks (the /brain/scheduled page): the probe always syncs with BRAIN_URL/api/schedules/sync,
every 5 min with no viewers and every 3 s while private-pipo-sched has subscribers. See sched_sync.py.

Run:   pipo-probe.ps1                      (hidden daemon; start-all.ps1 does this)
Test:  python pipo_probe.py --print 30     (text map to the console for 30 s, no Pusher)
       python pipo_probe.py --json         (one frame as JSON)
"""
import argparse
import base64
import collections
import ctypes
import hashlib
import hmac
import http.client
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from ctypes import wintypes as W
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gguf_map import load_map  # noqa: E402
import sched_sync  # noqa: E402
from sched_sync import CHANNEL as SCHED_CHANNEL, Schedules  # noqa: E402

ROUTER = "http://127.0.0.1:8080"
CHANNEL, EVENT = "private-pipo-model", "frame"
MEM_CHANNEL, MEM_EVENT = "private-pipo-memory", "recall"
RECALL_EVENTS = Path.home() / ".pipoai-brain" / "recall-events.jsonl"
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


sched_sync.LOGGER = log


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


def pack_grid2(cells):
    """2 bits per cell (first cell in the high bits), zlib, base64: for the heat grid."""
    cells = bytes(cells) + b"\0" * (-len(cells) % 4)
    packed = bytes((cells[i] << 6) | (cells[i + 1] << 4) | (cells[i + 2] << 2) | cells[i + 3]
                   for i in range(0, len(cells), 4))
    return base64.b64encode(zlib.compress(packed, 9)).decode()


def pack_grid(cells):
    """4 bits per cell (high nibble first), zlib, base64: a 40 x 256 grid fits Pusher's 10 KB."""
    if len(cells) % 2:
        cells += b"\0"
    packed = bytes((cells[i] << 4) | cells[i + 1] for i in range(0, len(cells), 2))
    return base64.b64encode(zlib.compress(packed, 6)).decode()


# ----------------------------------------------------------------------------- expert trace (Phase C2)
k32.OpenFileMappingW.restype = W.HANDLE
k32.OpenFileMappingW.argtypes = [W.DWORD, W.BOOL, W.LPCWSTR]
k32.MapViewOfFile.restype = ctypes.c_void_p
k32.MapViewOfFile.argtypes = [W.HANDLE, W.DWORD, W.DWORD, W.DWORD, ctypes.c_size_t]
k32.QueryPerformanceCounter.argtypes = [ctypes.POINTER(ctypes.c_longlong)]
k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]


class Trace:
    """Reads the expert-pick ring the patched ggml-cpu writes (PIPO_TRACE=1, experiments/05-expert-preread).

    Ring: shared memory Local\\PipoExpertTrace. Header 64 B {magic 'PXT1', version, n_slots, entry_size,
    write_idx, qpc_freq}; entries 96 B {seq, qpc, pid, layer, n_expert, rows, reserved, picked[64] bitmap}.
    One entry per MoE layer per step (the gate tensor only). seq == slot+1 marks a complete entry.
    Steps are split where the layer number drops back. rows = tokens in the step x top-k, so a step
    with rows <= 4*topk is generation (1-4 slots at once) and a bigger one is a prompt batch ("reading").
    Kept: heat[layer][expert] (picks, exponential decay, half-life 2 s) and the exact picks of the
    last single-token steps. The probe only holds the mapping open; it never writes to it.
    """
    NAME, MAGIC, HDR, ENT = "Local\\PipoExpertTrace", 0x31545850, 64, 96
    HALF_LIFE = 2.0           # s
    HEAT_LEVELS = (0.3, 1.5, 3.5)   # decayed picks at which a cell reaches level 1 / 2 / 3 (2-bit heat)
    BATCH_WEIGHT = 0.25       # a prompt batch's picks count less: the bitmap can't say how many tokens used each expert
    RECENT_MAX = 8            # single-token steps kept for replay
    RECENT_WINDOW = 1.3       # s: only steps that ended this recently are sent (frames are 1 s apart)

    def __init__(self):
        self.h = self.base = None
        self.buf = None
        self.next_try = 0.0
        self.last = None          # next ring index to read
        self.pid = None
        self.heat = None
        self.heat_t = None        # qpc of the last decay
        self.open_step = None     # [first_qpc, last_qpc, rows, {layer: ids}]
        self.prev_layer = -1
        self.recent = []          # [(end_qpc, n_layers, {layer: ids})]
        self.steps = []           # [(end_qpc, n_tok, batch)] for the rate, last 3 s
        self.last_entry_qpc = None

    def _open(self):
        if self.buf is not None or time.time() < self.next_try:
            return self.buf is not None
        self.next_try = time.time() + 5
        h = k32.OpenFileMappingW(4, False, self.NAME)          # FILE_MAP_READ
        if not h:
            return False                                       # trace off, or no MoE model has run yet
        base = k32.MapViewOfFile(h, 4, 0, 0, 0)
        if not base:
            k32.CloseHandle(h)
            return False
        magic, ver, n_slots, esize, _, freq = struct.unpack_from("<IIIIqq", ctypes.string_at(base, 32))
        if magic != self.MAGIC or ver != 1 or esize != self.ENT or not n_slots or not freq:
            log(f"trace ring has an unknown layout (magic {magic:#x} v{ver} entry {esize} B); ignoring it")
            k32.UnmapViewOfFile(ctypes.c_void_p(base))
            k32.CloseHandle(h)
            self.next_try = time.time() + 60
            return False
        self.h, self.base, self.n_slots, self.freq = h, base, n_slots, freq
        self.buf = (ctypes.c_char * (self.HDR + self.ENT * n_slots)).from_address(base)
        log(f"trace ring open ({n_slots} slots)")
        return True

    def _reset(self, rows, cols, pid):
        self.pid, self.rows, self.cols = pid, rows, cols
        self.heat = [0.0] * (rows * cols)
        self.heat_t = None
        self.open_step, self.prev_layer, self.recent, self.steps = None, -1, [], []
        self.last_entry_qpc = None
        self.last = None

    @staticmethod
    def _now_qpc():
        c = ctypes.c_longlong()
        k32.QueryPerformanceCounter(ctypes.byref(c))
        return c.value

    def _close_step(self, topk):
        s = self.open_step
        self.open_step, self.prev_layer = None, -1
        if not s:
            return
        n_tok = max(1, round(s[2] / topk)) if topk else 1
        batch = s[2] > 4 * topk
        self.steps.append((s[1], n_tok, batch))
        if s[2] == topk:                                       # exactly one token: its real path
            self.recent.append((s[1], s[0], s[3], s[4]))
            del self.recent[:-self.RECENT_MAX]

    def update(self, pid, rows, cols, topk):
        """Read new ring entries for model process pid. Returns False if there is no ring."""
        if not self._open():
            return False
        if pid != self.pid or self.heat is None or len(self.heat) != rows * cols:
            self._reset(rows, cols, pid)
        buf, now = self.buf, self._now_qpc()
        # decay what we have to now
        if self.heat_t is not None:
            k = 0.5 ** ((now - self.heat_t) / self.freq / self.HALF_LIFE)
            if k < 1e-4:
                self.heat = [0.0] * len(self.heat)
            elif any(self.heat):
                self.heat = [h * k for h in self.heat]
        self.heat_t = now
        w = struct.unpack_from("<q", buf, 16)[0]
        if self.last is None or w < self.last:
            self.last = max(0, w - self.n_slots)               # first read (or ring re-created): take what's there
        if w - self.last > self.n_slots:
            self.last = w - self.n_slots                       # fell behind; the oldest are gone
        i = self.last
        while i < w:
            off = self.HDR + (i % self.n_slots) * self.ENT
            seq = struct.unpack_from("<q", buf, off)[0]
            if seq == 0 and w - i < 64:
                break                                          # still being written: read it next tick
            if seq != i + 1:
                i += 1                                         # overwritten or torn: skip
                continue
            raw = bytes(buf[off:off + self.ENT])
            if struct.unpack_from("<q", buf, off)[0] != seq:   # rewritten while we copied
                i += 1
                continue
            i += 1
            _, qpc, epid, layer, nexp, nrows, _ = struct.unpack_from("<qQIHHII", raw)
            if epid != pid or layer >= rows:
                continue
            ids = []
            bm = raw[32:32 + (min(nexp, cols) + 7) // 8]
            for bi, byte in enumerate(bm):
                while byte:
                    low = byte & -byte
                    e = bi * 8 + low.bit_length() - 1
                    if e < cols:
                        ids.append(e)
                    byte ^= low
            # step split: the layer number drops back (or a long gap)
            if self.open_step and (layer <= self.prev_layer or (qpc - self.open_step[1]) > 0.5 * self.freq):
                self._close_step(topk)
            if not self.open_step:
                self.open_step = [qpc, qpc, nrows, {}, seq]           # seq of its first entry = the step's id
            self.open_step[1] = qpc
            self.open_step[3][layer] = ids
            self.prev_layer = layer
            self.last_entry_qpc = qpc
            wgt = (self.BATCH_WEIGHT if nrows > 4 * topk else 1.0) * 0.5 ** ((now - qpc) / self.freq / self.HALF_LIFE)
            r0 = layer * cols
            for e in ids:
                self.heat[r0 + e] += wgt
        self.last = i
        # an open step with nothing new for 0.3 s is finished (the reply ended)
        if self.open_step and now - self.open_step[1] > 0.3 * self.freq:
            self._close_step(topk)
        cut = now - 3 * self.freq
        self.steps = [s for s in self.steps if s[0] >= cut]
        return True

    def frame_parts(self, topk):
        """Frame keys heat / recent / topk / act, or {} when the trace has nothing fresh."""
        if self.heat is None or self.last_entry_qpc is None:
            return {}
        now = self._now_qpc()
        age = (now - self.last_entry_qpc) / self.freq
        peak = max(self.heat)
        if age > 30 and peak < 0.05:
            return {}
        l1, l2, l3 = self.HEAT_LEVELS
        cells = bytes(0 if h < l1 else 1 if h < l2 else 2 if h < l3 else 3 for h in self.heat)
        win = now - self.freq                                  # tokens in the last second
        gen_tok = sum(n for t, n, b in self.steps if t >= win and not b)
        reading = any(b for t, n, b in self.steps if t >= win)
        id_bytes = 1 if self.cols <= 256 else 2
        recent = []
        for end, start, picks, sid in self.recent:
            if (now - end) / self.freq > self.RECENT_WINDOW:
                continue
            arr = bytearray()
            for layer in range(self.rows):
                ids = (picks.get(layer) or [])[:topk]
                ids = ids + [0xFFFF if id_bytes == 2 else 0xFF] * (topk - len(ids))   # dense layer / missing: filler
                for e in ids:
                    arr += e.to_bytes(id_bytes, "little")
            recent.append([sid, int((start - now) * 1000 / self.freq), int((end - start) * 1000 / self.freq),
                           base64.b64encode(arr).decode()])
        return {
            "topk": topk,
            # levels 0-3: 0 = not picked lately; thresholds in decayed picks (half-life 2 s)
            "heat": {"enc": "bit2-zlib-b64", "rows": self.rows, "cols": self.cols,
                     "levels": list(self.HEAT_LEVELS), "half_life_s": self.HALF_LIFE, "data": pack_grid2(cells)},
            # each: [id (unique, rising; a token can be in two frames), start ms relative to the frame's t
            # (negative), ms to cross all layers, base64 of rows x topk expert ids (uint8, or uint16 LE if
            # id_bytes 2; 0xFF / 0xFFFF = no pick in that layer)]
            "recent": {"id_bytes": id_bytes, "tokens": recent},
            "act": {"tps": gen_tok, "phase": "reading" if reading else ("gen" if gen_tok else "idle"),
                    "last_ms": int(age * 1000)},
        }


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


SLOT_POLL_S = 0.25    # /slots while someone watches: a reply under a second must not slip between polls
METRICS_S = 1.0       # /metrics: its totals catch any reply that started and ended between two polls
MODELS_S = 2.0


class Router(threading.Thread):
    """Polls /slots every 0.25 s, /metrics every 1 s and /models every 2 s while sampling is on, and
    counts the work done between two frames (take_act). llama-server answers between batches only,
    so a slow reply means busy, not down: the last good values are kept.

    Why both sources: each busy slot's n_decoded gives tokens as they come, but the last tokens of a
    reply (and all of a reply shorter than one poll) can fall between polls. /metrics' totals only
    grow when a reply ends, so they can't give a live rate, but they never miss one. A frame's count
    is the slot deltas plus whatever the totals show beyond what the slots already counted."""
    daemon = True

    def __init__(self):
        super().__init__()
        self.on = threading.Event()
        self.model = None
        self.slots = []
        self.gen_tps = 0.0
        self.totals = {}
        self._prev = {}           # slot id -> n_decoded at the last poll
        self.ok = False
        self._lock = threading.Lock()
        self._acc = self._fresh()
        self._pending = 0         # tokens the slots counted that /metrics hasn't confirmed yet
        self._last_tot = None     # (gen, prompt) totals at the last /metrics read
        self._last_work = 0.0
        self._t_models = self._t_metrics = 0.0

    @staticmethod
    def _fresh():
        return {"gen": 0, "prompt": 0, "busy_s": 0.0, "reading": False, "since": time.time()}

    def take_act(self):
        """The work done since the previous call: {tps, phase, last_ms, gen_n, prompt_n, busy_ms}."""
        with self._lock:
            a, self._acc = self._acc, self._fresh()
            last = self._last_work
        now = time.time()
        el = max(0.25, now - a["since"])
        self.gen_tps = a["gen"] / el
        phase = "reading" if a["reading"] or (a["prompt"] and not a["gen"]) else ("gen" if a["gen"] else "idle")
        if phase == "idle":   # the server can stay silent for a second mid-batch: trust the last slot view
            busy = [s for s in self.slots if s["busy"]]
            if busy:
                phase = "reading" if any(s["phase"] == "prompt" for s in busy) else "gen"
        return {"tps": round(a["gen"] / el, 1), "phase": phase,
                "last_ms": int((now - last) * 1000) if last else None,
                "gen_n": a["gen"], "prompt_n": a["prompt"], "busy_ms": int(a["busy_s"] * 1000)}

    def _poll_slots(self, q):
        slots, gen, reading, busy_any = [], 0, False, False
        for s in http_json("/slots" + q, 2):
            sid, busy = s.get("id"), bool(s.get("is_processing"))
            nd = int(((s.get("next_token") or [{}])[0]).get("n_decoded") or 0)
            prev = self._prev.get(sid, nd)            # first sight of a slot: nothing new yet
            gen += nd - prev if nd >= prev else nd    # n_decoded restarts at 0 with each reply
            if busy and not nd:
                reading = True
            busy_any |= busy
            self._prev[sid] = nd
            slots.append({"id": sid, "busy": busy, "phase": ("gen" if nd else "prompt") if busy else "idle", "n_decoded": nd})
        self.slots = slots
        with self._lock:
            self._acc["gen"] += gen
            self._acc["reading"] |= reading
            if busy_any:
                self._acc["busy_s"] += SLOT_POLL_S
            self._pending += gen
            if gen or busy_any:
                self._last_work = time.time()

    def _poll_metrics(self, q):
        with urllib.request.urlopen(ROUTER + "/metrics" + q, timeout=2) as r:
            txt = r.read().decode()
        v = {k: float(x) for k, x in re.findall(r"^llamacpp:(\w+) ([0-9.eE+-]+)$", txt, re.M)}
        gs, ps = v.get("tokens_predicted_seconds_total", 0), v.get("prompt_seconds_total", 0)
        g, p = int(v.get("tokens_predicted_total", 0)), int(v.get("prompt_tokens_total", 0))
        self.totals = {"gen": g, "prompt": p,
                       "avg_gen_tps": round(g / gs, 2) if gs else None,
                       "avg_prompt_tps": round(p / ps, 1) if ps else None}
        last, self._last_tot = self._last_tot, (g, p)
        if last is None or g < last[0] or p < last[1]:   # first read, or the server restarted
            with self._lock:
                self._pending = 0
            return
        dg, dp = g - last[0], p - last[1]
        with self._lock:
            extra = max(0, dg - self._pending)            # tokens no slot poll saw
            self._pending = max(0, self._pending - dg)
            self._acc["gen"] += extra
            self._acc["prompt"] += dp
            if extra or dp:
                self._last_work = time.time()

    def _reset(self):
        self.slots, self.gen_tps, self.totals = [], 0.0, {}
        self._prev, self._last_tot, self._pending = {}, None, 0

    def run(self):
        while True:
            if not self.on.is_set():
                self.on.wait()
                self._t_models = self._t_metrics = 0.0   # refresh everything as soon as a viewer comes
            t0 = time.time()
            if t0 - self._t_models >= MODELS_S:
                self._t_models = t0
                try:
                    data = http_json("/models", 5).get("data", [])
                    model = next((m["id"] for m in data if (m.get("status") or {}).get("value") == "loaded"), None)
                    if model != self.model:
                        self._reset()
                    self.model, self.ok = model, True
                except Exception:
                    self.ok = False
            if self.model:
                q = "?model=" + urllib.request.quote(self.model)
                try:
                    self._poll_slots(q)
                except Exception:
                    pass
                if t0 - self._t_metrics >= METRICS_S:
                    self._t_metrics = t0
                    try:
                        self._poll_metrics(q)
                    except Exception:
                        pass
            else:
                self._reset()
            time.sleep(max(0.05, SLOT_POLL_S - (time.time() - t0)))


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
        self.trace = Trace()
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
        # the work since the last frame, for every model; a fresh MoE trace replaces it below
        act = self.router.take_act()
        f["llm"]["gen_tps"] = round(self.router.gen_tps, 2)
        f["act"] = act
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
            topk = L["n_expert_used"] or 8
            try:
                if self.trace.update(self.cur[1], L["n_layers"], L["n_expert"], topk):
                    f.update(self.trace.frame_parts(topk))
            except Exception as e:                    # the trace is extra: never lose the frame over it
                log(f"trace: {e!r}")
        else:
            # dense: per-layer MB; experts of a MoE model whose view wasn't found also land here
            f["layers"] = [round(x["bytes"] / 2**20, 1) for x in L["layers"]]
        return fit(f)


FRAME_MAX = 9000      # bytes of JSON; Pusher refuses events over 10 KB


def frame_json(f):
    return json.dumps(f, separators=(",", ":"))


def fit(f):
    """Trim the trace parts until the frame fits: oldest replay tokens down to 3, then heat, then the rest."""
    while len(frame_json(f)) > FRAME_MAX:
        rc = (f.get("cloud") or {}).get("recent")
        if rc and len(rc) > 3:
            del rc[3:]
            continue
        toks = (f.get("recent") or {}).get("tokens") or []
        if len(toks) > 3:
            toks.pop(0)
        elif "heat" in f:
            del f["heat"]
        elif toks:
            toks.pop(0)
        else:
            break
    return f


# ----------------------------------------------------------------------------- Pusher (HTTP API)
class Pusher:
    def __init__(self, app_id, key, secret, cluster):
        self.app_id, self.key, self.secret = app_id, key, secret.encode()
        self.host = f"api-{cluster}.pusher.com"
        self.conn = None
        self.lock = threading.Lock()     # the control worker thread publishes results too

    def _request(self, method, path, params, body=b""):
        with self.lock:
            return self._request_locked(method, path, params, body)

    def _request_locked(self, method, path, params, body=b""):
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


# ----------------------------------------------------------------------------- Settings: service controls
REPO = Path(__file__).resolve().parents[3]          # D:\PipoAI
CTRL_CHANNEL = "private-pipo-control"
CMD_TTL_S, CMD_TIMEOUT_S = 60, 150


def _filetime_epoch(ft):
    return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7 - 11644473600


def find_processes(image, pattern):
    """[(pid, start epoch)] of processes named `image` whose command line matches `pattern`."""
    arr = (W.DWORD * 4096)()
    got = W.DWORD()
    if not psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got)):
        return []
    out = []
    for pid in arr[: got.value // 4]:
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
        if not h:
            continue
        try:
            n = W.DWORD(1024)
            img = ctypes.create_unicode_buffer(1024)
            if not k32.QueryFullProcessImageNameW(h, 0, img, ctypes.byref(n)) or not img.value.lower().endswith(image):
                continue
            size = W.ULONG(0)
            ntdll.NtQueryInformationProcess(h, 60, None, 0, ctypes.byref(size))
            if not size.value:
                continue
            buf = ctypes.create_string_buffer(size.value)
            if ntdll.NtQueryInformationProcess(h, 60, buf, size, ctypes.byref(size)) != 0:
                continue
            us = UNICODE_STRING.from_buffer(buf)
            if not re.search(pattern, ctypes.wstring_at(us.Buffer, us.Length // 2), re.I):
                continue
            c, e, k, u = W.FILETIME(), W.FILETIME(), W.FILETIME(), W.FILETIME()
            k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u))
            out.append((pid, _filetime_epoch(c)))
        finally:
            k32.CloseHandle(h)
    return sorted(out, key=lambda x: x[1])


def http_ok(url, timeout=1.0):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status < 500
    except urllib.error.HTTPError as e:
        return e.code < 500
    except OSError:
        return False


def hermes_exe():
    home = os.environ.get("HERMES_HOME")
    if not home:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                home = winreg.QueryValueEx(k, "HERMES_HOME")[0]
        except OSError:
            home = None
    return (Path(home) / "bin" / "hermes.exe") if home else None


def _ps(*args):
    return ["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", *args]


def control_table():
    """The ONLY things the Settings page can make this laptop do: fixed programs, no text from the
    website ever reaches a command line. restart = stop then start."""
    scripts = REPO / "scripts"
    hermes = hermes_exe()
    t = {
        ("openclaw", "start"): [_ps("-Command", "openclaw gateway start")],
        ("openclaw", "stop"): [_ps("-Command", "openclaw gateway stop --force")],
        ("pipopiler", "start"): [_ps("-File", str(scripts / "start-pipopiler.ps1"))],
        ("pipopiler", "stop"): [_ps("-File", str(scripts / "stop-pipopiler.ps1"))],
        ("stack", "start"): [_ps("-File", str(scripts / "start-all.ps1"))],
        ("stack", "stop"): [_ps("-File", str(scripts / "stop-all.ps1"), "-KeepProbe")],
    }
    if hermes and hermes.exists():
        os.environ["HERMES_HOME"] = str(hermes.parent.parent)   # hermes.exe and the scripts read it
        t[("hermes", "start")] = [[str(hermes), "gateway", "start"]]
        t[("hermes", "stop")] = [[str(hermes), "gateway", "stop"]]
    for svc in ("openclaw", "hermes", "pipopiler", "stack"):
        if (svc, "stop") in t and (svc, "start") in t:
            t[(svc, "restart")] = t[(svc, "stop")] + t[(svc, "start")]
    return t


class Control:
    """While the Settings page is open: fetch button presses from BRAIN_URL/api/control (HMAC,
    domain "control."), run them from control_table() in a worker thread, and publish service
    status (every 3 s) and results on private-pipo-control."""

    def __init__(self, pusher):
        self.pusher = pusher
        self.url = os.environ.get("BRAIN_URL", "").rstrip("/")
        self.secret = os.environ.get("BRAIN_INGEST_SECRET", "").encode()
        self.ready = bool(self.url) and len(self.secret) >= 32
        self.table = control_table()
        self.done = set()           # command ids already run (or refused)
        self.busy = None
        self.next_poll = self.next_status = 0.0
        self.errors = 0

    def status(self):
        def svc(image, pattern, health=None):
            ps = find_processes(image, pattern)
            run = bool(ps)
            return {"running": run, "healthy": run and (health() if health else True),
                    "pid": ps[0][0] if ps else None, "since": round(ps[0][1]) if ps else None}
        return {
            "t": round(time.time(), 3),
            "ready": self.ready,
            "busy": self.busy,
            "services": {
                "openclaw": svc("node.exe", r"openclaw.*gateway|gateway.*openclaw", lambda: http_ok("http://127.0.0.1:18789/")),
                "hermes": svc("python.exe", r"hermes_cli\.main\s+gateway\s+run"),
                "pipopiler": svc("pwsh.exe", r"pipopiler-service", lambda: http_ok(f"{ROUTER}/health")),
            },
        }

    def _fetch(self):
        ts = str(int(time.time()))
        sig = hmac.new(self.secret, f"control.{ts}.".encode(), hashlib.sha256).hexdigest()
        req = urllib.request.Request(f"{self.url}/api/control", headers={"X-Brain-Timestamp": ts, "X-Brain-Signature": f"sha256={sig}"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read() or b"{}").get("command")

    def _run(self, cmd, steps):
        t0 = time.time()
        ok, tail = True, []
        out = STATE / "control-last.log"
        try:
            for argv in steps:
                # output to a file, not a pipe: a gateway that inherits a pipe would keep us waiting
                with open(out, "wb") as f:
                    p = subprocess.Popen(argv, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                         cwd=str(REPO), creationflags=0x08000000)   # CREATE_NO_WINDOW
                    try:
                        code = p.wait(CMD_TIMEOUT_S)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        code = "timeout"
                lines = [ln.strip() for ln in out.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
                tail = [re.sub(r"(?i)(token|secret|key|password)\S*\s*[:=]\s*\S+", r"\1=***", ln)[:200] for ln in lines[-3:]]
                if code != 0:
                    ok = False
                    tail.append(f"exit {code}")
                    break
        except Exception as e:
            ok, tail = False, [f"failed to run: {e}"[:200]]
        ms = round((time.time() - t0) * 1000)
        log(f"control: {cmd['service']} {cmd['action']} {'ok' if ok else 'FAILED'} in {ms} ms")
        self.busy = None
        try:
            self.pusher.trigger(CTRL_CHANNEL, "result", json.dumps(
                {"id": cmd["id"], "service": cmd["service"], "action": cmd["action"], "ok": ok, "ms": ms, "tail": tail}))
            self.next_status = 0    # show the new state at once
        except Exception as e:
            log(f"control: result publish failed: {e}")

    def tick(self):
        now = time.time()
        if now >= self.next_status:
            self.next_status = now + 3
            try:
                self.pusher.trigger(CTRL_CHANNEL, "status", json.dumps(self.status(), separators=(",", ":")))
            except Exception as e:
                log(f"control: status publish failed: {e}")
        if not self.ready or self.busy or now < self.next_poll:
            return
        self.next_poll = now + 2
        try:
            cmd = self._fetch()
            self.errors = 0
        except Exception as e:
            self.errors += 1
            self.next_poll = now + min(30, 2 * self.errors)
            if self.errors in (1, 10) or self.errors % 100 == 0:
                log(f"control: fetch failed ({self.errors}x): {e}")
            return
        if not cmd or cmd.get("id") in self.done:
            return
        self.done.add(cmd.get("id"))
        steps = self.table.get((cmd.get("service"), cmd.get("action")))
        age = now - float(cmd.get("at", 0)) / 1000
        if not steps or age > CMD_TTL_S or age < -CMD_TTL_S:
            log(f"control: refused {cmd.get('service')!r} {cmd.get('action')!r} (age {age:.0f} s)")
            try:
                self.pusher.trigger(CTRL_CHANNEL, "result", json.dumps(
                    {"id": str(cmd.get("id")), "service": str(cmd.get("service")), "action": str(cmd.get("action")),
                     "ok": False, "ms": 0, "tail": ["refused: not in the laptop's list, or older than 60 s"]}))
            except Exception:
                pass
            return
        self.busy = {"id": cmd["id"], "service": cmd["service"], "action": cmd["action"], "since": round(now)}
        log(f"control: running {cmd['service']} {cmd['action']}")
        threading.Thread(target=self._run, args=(cmd, steps), daemon=True).start()


class RecallTail:
    """New lines of recall-events.jsonl since start(). Only file/section/ms/time pass through."""

    def __init__(self, path=RECALL_EVENTS):
        self.path, self.pos = path, None

    def start(self):
        self.pos = self.path.stat().st_size if self.path.exists() else 0

    def stop(self):
        self.pos = None

    def read(self):
        if self.pos is None or not self.path.exists():
            return []
        size = self.path.stat().st_size
        if size < self.pos:                 # trimmed by recall_server.py: start over at its end
            self.pos = size
            return []
        if size == self.pos:
            return []
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            chunk = f.read(size - self.pos)
        end = chunk.rfind(b"\n") + 1        # whole lines only; a half-written one waits
        self.pos += end
        out = []
        for line in chunk[:end].splitlines():
            try:
                e = json.loads(line)
                out.append({"t": float(e.get("t", 0)), "ms": float(e.get("ms", 0)),
                            "hits": [{"file": str(h.get("file", "")), "section": str(h.get("section", ""))[:120]}
                                     for h in e.get("hits", [])[:40]]})
            except (ValueError, AttributeError, TypeError):
                continue
        return out

    def today(self):
        midnight = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
        n = 0
        try:
            with open(self.path, "rb") as f:
                for line in f:
                    m = re.match(rb'\{"t":\s*([\d.]+)', line)
                    if m and float(m.group(1)) >= midnight:
                        n += 1
        except OSError:
            pass
        return n


class CloudTail:
    """The LiteLLM gateway's call log (gateway/pipo_activity.py): what runs now, and the last few calls.

    Only group, model name, provider, who (a label), timings, token count and the error class pass
    through. The user-agent is read to guess "who" and never sent. No prompts or replies are in the file."""

    ACTIVITY = Path.home() / ".pipoai-brain" / "gateway" / "activity.jsonl"
    GATEWAY = ("127.0.0.1", 4000)
    REPLAY = 64 * 1024
    LIVE_TTL = 15 * 60

    def __init__(self, path=None):
        self.path = path or self.ACTIVITY
        self.pos = None
        self.live, self.recent = {}, collections.deque(maxlen=8)
        self._up, self._up_at = False, 0.0
        self._buf = b""

    def start(self):
        self.live, self.recent, self._buf = {}, collections.deque(maxlen=8), b""
        self.pos = 0
        try:
            if self.path.exists():
                size = self.path.stat().st_size
                with open(self.path, "rb") as f:
                    f.seek(max(0, size - self.REPLAY))
                    chunk = f.read(size - f.tell())
                if size > self.REPLAY:
                    chunk = chunk[chunk.find(b"\n") + 1:]      # drop the partial first line
                end = chunk.rfind(b"\n") + 1
                for line in chunk[:end].splitlines():
                    self._apply(line)
                self.pos = size - (len(chunk) - end)          # a half-written last line waits
        except OSError:
            self.pos = 0

    def stop(self):
        self.pos = None
        self.live, self.recent, self._buf = {}, collections.deque(maxlen=8), b""

    def _apply(self, line):
        try:
            e = json.loads(line)
            kind, cid = e.get("e"), str(e.get("id", ""))
            if not cid or not isinstance(e.get("t"), (int, float)):
                return
            if kind == "start":
                self.live[cid] = e
            elif kind == "end":
                st = self.live.pop(cid, None) or {}
                self.recent.appendleft(dict(st, **{k: v for k, v in e.items() if v is not None or k in ("ttft_ms", "err")}))
        except (ValueError, AttributeError, TypeError):
            pass

    def read(self):
        if self.pos is None or not self.path.exists():
            return
        size = self.path.stat().st_size
        if size < self.pos:                 # rotated by pipo_activity.py: start over
            self.pos = 0
        if size > self.pos:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                chunk = f.read(size - self.pos)
            end = chunk.rfind(b"\n") + 1    # whole lines only; a half-written one waits
            self.pos += end
            for line in chunk[:end].splitlines():
                self._apply(line)
        cutoff = (time.time() - self.LIVE_TTL) * 1000
        for cid in [c for c, e in self.live.items() if e.get("t", 0) < cutoff]:
            del self.live[cid]

    @staticmethod
    def _model(e):
        return str(e.get("model") or "?").rsplit("/", 1)[-1][:48]

    @staticmethod
    def _who(e):
        ua, g = str(e.get("ua") or ""), str(e.get("group") or "")
        if ua.startswith("pipo-remote/"):
            return (ua.split("/", 1)[1][:20] + " (remote)")[:32]
        if g in ("sched", "sched-cloud"):            # cron jobs also come from OpenClaw: group first
            return "Scheduled job"
        if "OpenAI/JS" in ua:
            return "max"
        if "pydantic-ai" in ua:
            return "browser-use"
        return {"nemotron": "max", "free": "Hermes / research", "browser": "browser-use"}.get(g, g or "?")[:32]

    @staticmethod
    def _provider(e):
        # api_base isn't logged, so FreeLLM can only be told by its group; other openai-compatible bases show as OPENAI
        prov, g = str(e.get("provider") or ""), str(e.get("group") or "")
        if e.get("local"):
            return "LOCAL"
        if prov == "openai" and g in ("free", "freellm"):
            return "FREELLM"
        return {"nvidia_nim": "NVIDIA", "groq": "GROQ", "gemini": "GEMINI"}.get(prov, prov.upper()[:12])

    def _gateway_up(self):
        now = time.time()
        if now - self._up_at > 10:
            self._up_at = now
            try:
                with socket.create_connection(self.GATEWAY, timeout=0.3):
                    self._up = True
            except OSError:
                self._up = False
        return self._up

    OPENCLAW_JSON = Path.home() / ".openclaw" / "openclaw.json"

    def _agent_model(self):
        """max's configured model (agents.defaults.model.primary, or max's own override), read at most once a minute."""
        now = time.time()
        if now - getattr(self, "_agent_at", 0) > 60:
            self._agent_at = now
            try:
                agents = json.loads(self.OPENCLAW_JSON.read_text(encoding="utf-8")).get("agents") or {}
                mine = next((a for a in agents.get("list") or [] if a.get("id") == "max"), {}) or {}
                m = mine.get("model") or (agents.get("defaults") or {}).get("model")
                self._agent = str((m.get("primary") if isinstance(m, dict) else m) or "")[:80] or None
            except (OSError, ValueError, AttributeError):
                pass
        return getattr(self, "_agent", None)

    def snapshot(self):
        def base(e):
            return {"group": str(e.get("group") or "")[:24], "model": self._model(e), "provider": self._provider(e),
                    "local": bool(e.get("local")), "who": self._who(e)}
        live = sorted(self.live.values(), key=lambda e: e.get("t", 0), reverse=True)[:6]
        return {"up": self._gateway_up(),
                "agent": self._agent_model(),
                "live": [dict(base(e), since=e["t"]) for e in live],
                "recent": [dict(base(e), t=e["t"], ok=bool(e.get("ok")), ms=e.get("ms"), ttft_ms=e.get("ttft_ms"),
                                out=e.get("out"), err=(str(e["err"])[:40] if e.get("err") else None))
                           for e in self.recent]}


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
            tr = ""
            if "act" in f:
                a, toks = f["act"], f.get("recent", {}).get("tokens", [])
                tr = (f" trace {a['phase']} {a['tps']} tok/s, {len(toks)} paths"
                      f"{' (' + str(toks[-1][2]) + ' ms/token)' if toks else ''}, last {a['last_ms']} ms"
                      f"{'' if 'heat' in f else ', HEAT TRIMMED'}"
                      f" [grid {len(f['grid']['data'])} heat {len(f['heat']['data']) if 'heat' in f else 0}]")
            print(f"{head} | {m['id']} experts {f['resident']['expert_mb']}/{f['resident']['expert_total_mb']} MB "
                  f"ws {f['proc']['ws_mb']} MB |{row}|{tr} {dt:.0f} ms {len(frame_json(f))} B", flush=True)
        else:
            pr, a = f["proc"], f.get("act") or {}
            print(f"{head} | {m['id']} dense {len(f['layers'])} layers, GPU {pr['gpu_dedicated_mb']} MB + shared "
                  f"{pr['gpu_shared_mb']} MB{' DEMOTED' if pr['demoted'] else ''} | act {a.get('phase')} "
                  f"gen_n {a.get('gen_n')} prompt_n {a.get('prompt_n')} busy {a.get('busy_ms')} ms "
                  f"| {dt:.0f} ms {len(json.dumps(f))} B", flush=True)
        time.sleep(max(0, 1 - (time.perf_counter() - ts)))
    el = time.perf_counter() - t0
    print(f"probe itself: CPU {100 * (cpu_seconds() - c0) / el / os.cpu_count():.2f}% of the machine "
          f"({100 * (cpu_seconds() - c0) / el:.1f}% of one core), RAM {own_ws_mb():.0f} MB", flush=True)


def run_daemon():
    mutex = k32.CreateMutexW(None, False, "Local\\PipoProbe")
    if ctypes.get_last_error() == 183:          # ERROR_ALREADY_EXISTS
        return
    # it runs hidden, so stderr goes nowhere: record native crashes and Python errors in a file,
    # and note a normal exit, so a probe that stops always says why
    import atexit
    import faulthandler
    STATE.mkdir(parents=True, exist_ok=True)
    crash = open(STATE / "probe-crash.log", "a", encoding="utf-8")
    faulthandler.enable(crash)
    sys.excepthook = lambda t, e, tb: log(f"crashed: {t.__name__}: {e}")
    threading.excepthook = lambda a: log(f"thread {a.thread.name if a.thread else '?'} crashed: {a.exc_type.__name__}: {a.exc_value}")
    atexit.register(lambda: log("exiting normally"))
    keys = [os.environ.get(k) for k in ("PUSHER_APP_ID", "PUSHER_KEY", "PUSHER_SECRET", "PUSHER_CLUSTER")]
    if not all(keys):
        log("no PUSHER_* keys in the environment; nothing to publish, exiting")
        return
    pusher = Pusher(*keys)
    probe = Probe()
    tail = RecallTail()
    cloud = CloudTail()
    control = Control(pusher)
    sched = Schedules(pusher)
    log("started; publishing only while the channel has subscribers")
    if not control.ready:
        log("controls off: no BRAIN_URL or BRAIN_INGEST_SECRET (32+ chars); Settings shows status only")
    if not sched.ready:
        log("scheduled tasks off: no BRAIN_URL or BRAIN_INGEST_SECRET")
    watching, mem_watching, ctrl_watching, sched_watching, next_check, errors = False, False, False, False, 0.0, 0
    while True:
        now = time.time()
        if now >= next_check:
            next_check = now + 10
            try:
                w = pusher.occupied(CHANNEL)
                mw = pusher.occupied(MEM_CHANNEL)
                cw = pusher.occupied(CTRL_CHANNEL)
                sw = pusher.occupied(SCHED_CHANNEL)
                errors = 0
            except Exception as e:
                errors += 1
                if errors in (1, 10) or errors % 100 == 0:
                    log(f"occupancy check failed ({errors}x): {e}")
                w = mw = cw = sw = False
                next_check = now + min(300, 10 * errors)
            if cw != ctrl_watching:
                ctrl_watching = cw
                control.next_status = control.next_poll = 0
                log("settings page open: controls on" if cw else "settings page closed: controls idle")
            if sw != sched_watching:
                sched_watching = sw
                log("scheduled page open: live sync" if sw else "scheduled page closed: sync every 5 min")
            if w != watching:
                watching = w
                (probe.start if w else probe.stop)()
                (cloud.start if w else cloud.stop)()
                log("viewer connected: sampling at 1 Hz" if w else "no viewers: idle")
            if mw != mem_watching:
                mem_watching = mw
                (tail.start if mw else tail.stop)()
                log("memory page open: publishing recalls" if mw else "memory page closed")
        if mem_watching:
            try:
                events = tail.read()
                if events:
                    today = tail.today()
                    for ev in events:
                        pusher.trigger(MEM_CHANNEL, MEM_EVENT, json.dumps(dict(ev, today=today), separators=(",", ":")))
            except Exception as e:
                log(f"recall publish failed: {e}")
        if ctrl_watching:
            try:
                control.tick()
            except Exception as e:
                log(f"control tick failed: {e}")
        try:
            sched.tick(sched_watching)
        except Exception as e:
            log(f"sched tick failed: {e}")
        if not watching:
            time.sleep(0.5 if (mem_watching or ctrl_watching or sched_watching) else max(0.5, next_check - time.time()))
            continue
        ts = time.perf_counter()
        try:
            f = probe.frame()
            try:
                cloud.read()
                f["cloud"] = cloud.snapshot()
            except Exception as e:
                log(f"cloud: {e!r}")
            f = fit(f)
            pusher.trigger(CHANNEL, EVENT, frame_json(f))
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
        f = p.frame()
        c = CloudTail()
        c.start()
        f["cloud"] = c.snapshot()
        f = fit(f)
        print(json.dumps(f, indent=1))
        print(f"frame bytes (compact): {len(frame_json(f))}", file=sys.stderr)
    else:
        try:
            run_daemon()
        except Exception as e:
            log(f"crashed: {e!r}")
            raise


if __name__ == "__main__":
    main()
