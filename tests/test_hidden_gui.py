"""Run Lumen Browser on an isolated hidden Windows desktop (CreateDesktopW) for invisible GUI & EXE verification."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

GENERIC_ALL = 0x10000000
CREATE_NO_WINDOW = 0x08000000
INFINITE = 0xFFFFFFFF


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


def run_hidden(cmd_line: str, work_dir: str, out_dir: str, timeout_ms: int = 180000) -> dict:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.CreateDesktopW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    ]
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    user32.CloseDesktop.restype = wintypes.BOOL

    # CI runners live in session 0 where WebView2 cannot attach to a freshly
    # created hidden desktop (ERROR_INVALID_WINDOW_HANDLE). Session 0 is already
    # invisible there, so run on the default desktop instead.
    use_default_desktop = os.environ.get("LUMEN_TEST_DEFAULT_DESKTOP") == "1"
    desk_name = "LumenHiddenTestDesk"
    hdesk = None
    if not use_default_desktop:
        hdesk = user32.CreateDesktopW(desk_name, None, None, 0, GENERIC_ALL, None)
        if not hdesk:
            raise OSError(f"CreateDesktopW failed: {ctypes.get_last_error()}")

    temp_profile = tempfile.mkdtemp(prefix="lumen_test_profile_")
    os.environ["LUMEN_DATA_DIR"] = temp_profile

    try:
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        si.lpDesktop = None if use_default_desktop else f"WinSta0\\{desk_name}"
        pi = PROCESS_INFORMATION()

        cmd_buf = ctypes.create_unicode_buffer(cmd_line)
        ok = kernel32.CreateProcessW(
            None,
            cmd_buf,
            None,
            None,
            False,
            CREATE_NO_WINDOW,
            None,
            work_dir,
            ctypes.byref(si),
            ctypes.byref(pi),
        )
        if not ok:
            raise OSError(f"CreateProcessW failed: {ctypes.get_last_error()}")

        try:
            wait = kernel32.WaitForSingleObject(pi.hProcess, timeout_ms)
            if wait != 0:
                kernel32.TerminateProcess(pi.hProcess, 1)
                log_file = Path(temp_profile) / "lumen.log"
                log_txt = log_file.read_text(encoding="utf-8", errors="ignore") if log_file.is_file() else "(no log)"
                raise TimeoutError(f"Browser test process timed out after {timeout_ms}ms. Log:\n{log_txt}")
            exit_code = wintypes.DWORD()
            kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(exit_code))
        finally:
            kernel32.CloseHandle(pi.hThread)
            kernel32.CloseHandle(pi.hProcess)

        rep_file = Path(out_dir) / "report.json"
        if not rep_file.is_file():
            log_file = Path(temp_profile) / "lumen.log"
            log_txt = log_file.read_text(encoding="utf-8", errors="ignore") if log_file.is_file() else "(no log)"
            raise RuntimeError(f"report.json missing (exit={exit_code.value}). Log:\n{log_txt}")

        report = json.loads(rep_file.read_text(encoding="utf-8"))
        report["exit_code"] = int(exit_code.value)
        log_file = Path(temp_profile) / "lumen.log"
        if log_file.is_file():
            report["log"] = log_file.read_text(encoding="utf-8", errors="ignore")
        return report
    finally:
        if hdesk:
            user32.CloseDesktop(hdesk)
        os.environ.pop("LUMEN_DATA_DIR", None)
        shutil.rmtree(temp_profile, ignore_errors=True)


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    mode = sys.argv[1] if len(sys.argv) > 1 else "source"
    out_dir = str(root / "tests" / f"out_{mode}")
    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir, exist_ok=True)

    if mode == "exe":
        exe = root / "dist" / "LumenBrowser.exe"
        assert exe.is_file(), f"Missing EXE: {exe}"
        cmd = f'"{exe}" --self-test "{out_dir}"'
    else:
        cmd = f'"{sys.executable}" "{root / "main.py"}" --self-test "{out_dir}"'

    rep = run_hidden(cmd, str(root), out_dir)
    print(json.dumps(rep, indent=2, ensure_ascii=False))
    if not rep.get("ok"):
        raise SystemExit(1)
