"""Win32 process identity, AppUserModelID, and Job Object lifecycle management.

Ensures Windows Task Manager groups Lumen Browser and all child WebView2
processes under a single 'Lumen Browser' entry showing total combined RAM,
and guarantees no orphaned msedgewebview2.exe processes remain after exit.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os

from .. import APP_USER_MODEL_ID

logger = logging.getLogger("lumen.process")

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
JobObjectExtendedLimitInformation = 9
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


_kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
_kernel32.CreateJobObjectW.restype = wintypes.HANDLE
_kernel32.SetInformationJobObject.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
]
_kernel32.SetInformationJobObject.restype = wintypes.BOOL
_kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
_kernel32.GetCurrentProcess.argtypes = []
_kernel32.GetCurrentProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_kernel32.GetExitCodeProcess.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [wintypes.LPCWSTR]
_shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long

_JOB_HANDLE: int = 0


def set_process_app_id(app_id: str = APP_USER_MODEL_ID) -> bool:
    """Pin this process to a stable Windows AppUserModelID before creating windows."""
    try:
        hr = _shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        return hr == 0
    except Exception:
        logger.debug("SetCurrentProcessExplicitAppUserModelID failed", exc_info=True)
        return False


def attach_process_job_object() -> bool:
    """Attach current process + future child WebView2 processes to a KILL_ON_JOB_CLOSE job.

    Windows 8/10/11 supports nested Job Objects natively, so Chromium's own
    sandbox jobs nest cleanly inside this parent job while keeping all child
    msedgewebview2.exe processes tied to Lumen Browser's lifetime.
    """
    global _JOB_HANDLE
    if _JOB_HANDLE:
        return True
    try:
        hjob = _kernel32.CreateJobObjectW(None, None)
        if not hjob:
            return False
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = (
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK
        )
        ok = _kernel32.SetInformationJobObject(
            hjob,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            _kernel32.CloseHandle(hjob)
            return False
        if not _kernel32.AssignProcessToJobObject(hjob, _kernel32.GetCurrentProcess()):
            _kernel32.CloseHandle(hjob)
            return False
        _JOB_HANDLE = int(hjob)
        return True
    except Exception:
        logger.debug("attach_process_job_object failed", exc_info=True)
        return False


def setup_task_manager_identity() -> None:
    """Call once at process startup before WinForms / WebView2 initialization."""
    set_process_app_id(APP_USER_MODEL_ID)
    attach_process_job_object()


def is_pid_alive(pid: int) -> bool:
    """Return True if a Windows process with the given PID is currently running."""
    if not pid or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return False
    try:
        code = wintypes.DWORD(0)
        if _kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return int(code.value) == STILL_ACTIVE
        return False
    finally:
        _kernel32.CloseHandle(handle)
