"""Thin ctypes wrappers for Windows memory-mapping and prefetch APIs."""
import ctypes
from ctypes import wintypes as W

k32 = ctypes.WinDLL('kernel32', use_last_error=True)
psapi = ctypes.WinDLL('psapi', use_last_error=True)

GENERIC_READ = 0x80000000
FILE_SHARE_READ, FILE_SHARE_WRITE, FILE_SHARE_DELETE = 1, 2, 4
OPEN_EXISTING = 3
PAGE_READONLY = 0x02
FILE_MAP_READ = 0x0004
INVALID_HANDLE = W.HANDLE(-1).value


class WIN32_MEMORY_RANGE_ENTRY(ctypes.Structure):
    _fields_ = [('VirtualAddress', ctypes.c_void_p), ('NumberOfBytes', ctypes.c_size_t)]


k32.CreateFileW.restype = W.HANDLE
k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
k32.CreateFileMappingW.restype = W.HANDLE
k32.CreateFileMappingW.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD, W.DWORD, W.DWORD, W.LPCWSTR]
k32.MapViewOfFile.restype = ctypes.c_void_p
k32.MapViewOfFile.argtypes = [W.HANDLE, W.DWORD, W.DWORD, W.DWORD, ctypes.c_size_t]
k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
k32.CloseHandle.argtypes = [W.HANDLE]
k32.GetCurrentProcess.restype = W.HANDLE
k32.PrefetchVirtualMemory.restype = W.BOOL
k32.PrefetchVirtualMemory.argtypes = [W.HANDLE, ctypes.c_size_t, ctypes.POINTER(WIN32_MEMORY_RANGE_ENTRY), W.ULONG]


PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
MEM_MAPPED = 0x40000


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [('BaseAddress', ctypes.c_void_p), ('AllocationBase', ctypes.c_void_p),
                ('AllocationProtect', W.DWORD), ('PartitionId', W.WORD), ('RegionSize', ctypes.c_size_t),
                ('State', W.DWORD), ('Protect', W.DWORD), ('Type', W.DWORD)]


class PSAPI_WORKING_SET_EX_INFORMATION(ctypes.Structure):
    _fields_ = [('VirtualAddress', ctypes.c_void_p), ('VirtualAttributes', ctypes.c_size_t)]


k32.OpenProcess.restype = W.HANDLE
k32.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
k32.VirtualQueryEx.restype = ctypes.c_size_t
k32.VirtualQueryEx.argtypes = [W.HANDLE, ctypes.c_void_p, ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t]
psapi.GetMappedFileNameW.restype = W.DWORD
psapi.GetMappedFileNameW.argtypes = [W.HANDLE, ctypes.c_void_p, W.LPWSTR, W.DWORD]
psapi.QueryWorkingSetEx.restype = W.BOOL
psapi.QueryWorkingSetEx.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD]


class RemoteView:
    """Finds where another process (llama-server) has the model file mapped and
    reports which of those pages are currently in its working set."""

    def __init__(self, pid, file_name):
        self.h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
        if not self.h:
            raise ctypes.WinError(ctypes.get_last_error())
        self.base = self._find_view(file_name.lower())
        if self.base is None:
            raise RuntimeError(f'{file_name} is not mapped in pid {pid}')

    def _find_view(self, name):
        mbi = MEMORY_BASIC_INFORMATION()
        addr, buf = 0, ctypes.create_unicode_buffer(1024)
        while k32.VirtualQueryEx(self.h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            if mbi.Type == MEM_MAPPED and mbi.State == MEM_COMMIT:
                if psapi.GetMappedFileNameW(self.h, ctypes.c_void_p(mbi.BaseAddress), buf, 1024):
                    if buf.value.lower().endswith(name):
                        return mbi.AllocationBase      # view of the whole file starts at offset 0
            addr = (mbi.BaseAddress or 0) + mbi.RegionSize
            if addr >= 1 << 47:
                break
        return None

    def resident(self, offsets):
        """For each file offset, True if that page is in the remote working set."""
        n = len(offsets)
        arr = (PSAPI_WORKING_SET_EX_INFORMATION * n)(
            *[PSAPI_WORKING_SET_EX_INFORMATION(self.base + o, 0) for o in offsets])
        if not psapi.QueryWorkingSetEx(self.h, arr, ctypes.sizeof(arr)):
            raise ctypes.WinError(ctypes.get_last_error())
        return [bool(e.VirtualAttributes & 1) for e in arr]

    def close(self):
        k32.CloseHandle(self.h)


class FileView:
    """Read-only mapping of a whole file. It shares physical pages with every other
    process that maps the same file (e.g. llama-server), so prefetching here warms
    the pages llama-server will fault on."""

    def __init__(self, path):
        self.hfile = k32.CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                     None, OPEN_EXISTING, 0, None)
        if self.hfile == INVALID_HANDLE:
            raise ctypes.WinError(ctypes.get_last_error())
        self.hmap = k32.CreateFileMappingW(self.hfile, None, PAGE_READONLY, 0, 0, None)
        if not self.hmap:
            raise ctypes.WinError(ctypes.get_last_error())
        self.base = k32.MapViewOfFile(self.hmap, FILE_MAP_READ, 0, 0, 0)
        if not self.base:
            raise ctypes.WinError(ctypes.get_last_error())

    def prefetch(self, ranges):
        """Ask the memory manager to read [(file_offset, size), ...] into RAM (async, large I/O)."""
        arr = (WIN32_MEMORY_RANGE_ENTRY * len(ranges))(
            *[WIN32_MEMORY_RANGE_ENTRY(self.base + off, size) for off, size in ranges])
        if not k32.PrefetchVirtualMemory(k32.GetCurrentProcess(), len(ranges), arr, 0):
            raise ctypes.WinError(ctypes.get_last_error())

    def touch(self, off, size, step=4096):
        """Fault pages in synchronously (blocks until they are resident)."""
        buf = (ctypes.c_char * size).from_address(self.base + off)
        s = 0
        for i in range(0, size, step * 64):   # one byte per 256 KiB: cheap, forces the I/O
            s += buf[i][0]
        return s

    def close(self):
        if self.base:
            k32.UnmapViewOfFile(self.base)
        k32.CloseHandle(self.hmap)
        k32.CloseHandle(self.hfile)
        self.base = None
