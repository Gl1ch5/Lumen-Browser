"""Win32 process-tree RAM telemetry, working-set trimming, and compact tracker blocklist."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from urllib.parse import urlparse

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
PROCESS_SET_QUOTA = 0x0100


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)

_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_psapi.GetProcessMemoryInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
    wintypes.DWORD,
]
_psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

try:
    _psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
    _psapi.EmptyWorkingSet.restype = wintypes.BOOL
except Exception:
    pass


def _collect_process_tree_pids(extra_root_pids: list[int] | None = None) -> set[int]:
    self_pid = os.getpid()
    roots = {self_pid}
    if extra_root_pids:
        roots.update(int(p) for p in extra_root_pids if p and int(p) > 0)

    children_map: dict[int, list[int]] = {}
    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap and snap != wintypes.HANDLE(-1).value:
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(entry)
            ok = _kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                children_map.setdefault(entry.th32ParentProcessID, []).append(entry.th32ProcessID)
                ok = _kernel32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            _kernel32.CloseHandle(snap)

    seen: set[int] = set()
    queue = list(roots)
    while queue:
        pid = queue.pop()
        if pid in seen:
            continue
        seen.add(pid)
        for child in children_map.get(pid, ()):
            if child not in seen:
                queue.append(child)
    return seen


def _get_process_private_mb(pid: int) -> float:
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return 0.0
    try:
        pmc = PROCESS_MEMORY_COUNTERS_EX()
        pmc.cb = ctypes.sizeof(pmc)
        if _psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
            ws = pmc.WorkingSetSize or 0
            priv = pmc.PrivateUsage or 0
            if ws and priv:
                return min(ws, priv) / (1024 * 1024)
            return (ws or priv) / (1024 * 1024)
    finally:
        _kernel32.CloseHandle(handle)
    return 0.0


def get_browser_memory_mb(extra_root_pids: list[int] | None = None) -> dict:
    """Measure resident RAM (MB) of this Python process + all child WebView2 processes."""
    self_pid = os.getpid()
    seen = _collect_process_tree_pids(extra_root_pids)
    app_mb = _get_process_private_mb(self_pid)
    webview_mb = 0.0
    for pid in seen:
        if pid != self_pid:
            webview_mb += _get_process_private_mb(pid)

    return {
        "total_mb": round(app_mb + webview_mb, 1),
        "app_mb": round(app_mb, 1),
        "engine_mb": round(webview_mb, 1),
        "process_count": len(seen),
    }


def trim_process_tree_memory(extra_root_pids: list[int] | None = None) -> int:
    """Safely trim Windows working sets across Lumen + all WebView2 child processes via EmptyWorkingSet."""
    seen = _collect_process_tree_pids(extra_root_pids)
    trimmed = 0
    for pid in seen:
        handle = _kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            continue
        try:
            if _psapi.EmptyWorkingSet(handle):
                trimmed += 1
        except Exception:
            pass
        finally:
            _kernel32.CloseHandle(handle)
    return trimmed


BLOCKED_DOMAINS: frozenset[str] = frozenset(
    {
        "doubleclick.net",
        "googlesyndication.com",
        "googleadservices.com",
        "adservice.google.com",
        "pagead2.googlesyndication.com",
        "googletagmanager.com",
        "google-analytics.com",
        "analytics.google.com",
        "facebook.net",
        "connect.facebook.net",
        "an.yandex.ru",
        "mc.yandex.ru",
        "ads.yahoo.com",
        "adnxs.com",
        "criteo.com",
        "criteo.net",
        "outbrain.com",
        "taboola.com",
        "pubmatic.com",
        "rubiconproject.com",
        "openx.net",
        "casalemedia.com",
        "advertising.com",
        "scorecardresearch.com",
        "quantserve.com",
        "hotjar.com",
        "mixpanel.com",
        "segment.io",
        "amplitude.com",
        "adsrvr.org",
        "moatads.com",
        "amazon-adsystem.com",
        "popads.net",
        "propellerads.com",
        "zedo.com",
        "revcontent.com",
        "mgid.com",
    }
)


def is_blocked_tracker_url(url: str) -> bool:
    if not url or not url.startswith(("http://", "https://")):
        return False
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    if not host:
        return False
    if host in BLOCKED_DOMAINS:
        return True
    parts = host.split(".")
    for i in range(1, len(parts) - 1):
        if ".".join(parts[i:]) in BLOCKED_DOMAINS:
            return True
    return False
