"""Win32 helpers for native Windows 11 custom-titlebar window: DPI, DWM corners, real WNDPROC subclassing."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import subprocess
from typing import Callable

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

WM_ACTIVATE = 0x0006
WM_MOUSEACTIVATE = 0x0021
WM_GETMINMAXINFO = 0x0024
WM_WINDOWPOSCHANGING = 0x0046
WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCACTIVATE = 0x0086
WM_NCLBUTTONDOWN = 0x00A1
WA_INACTIVE = 0
MA_NOACTIVATE = 3
HTCAPTION = 2
HTLEFT = 10
HTRIGHT = 11
HTTOP = 12
HTTOPLEFT = 13
HTTOPRIGHT = 14
HTBOTTOM = 15
HTBOTTOMLEFT = 16
HTBOTTOMRIGHT = 17
HTCLIENT = 1
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2
DWMWCP_ROUNDSMALL = 3

MONITOR_DEFAULTTONEAREST = 2
GWL_STYLE = -16
GWL_EXSTYLE = -20
GWLP_WNDPROC = -4
WS_CAPTION = 0x00C00000
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_SYSMENU = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
GA_ROOT = 2
GA_ROOTOWNER = 3
HWND_TOP = 0
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_HIDEWINDOW = 0x0080

user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.SetActiveWindow.argtypes = [wintypes.HWND]
user32.SetActiveWindow.restype = wintypes.HWND

LRESULT = ctypes.c_ssize_t
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
WNDPROC_TYPE = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

_SUBCLASS_REFS: dict[int, tuple[WNDPROC_TYPE, int]] = {}


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class MINMAXINFO(ctypes.Structure):
    _fields_ = [
        ("ptReserved", POINT),
        ("ptMaxSize", POINT),
        ("ptMaxPosition", POINT),
        ("ptMinTrackSize", POINT),
        ("ptMaxTrackSize", POINT),
    ]


class NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [
        ("rgrc", RECT * 3),
        ("lppos", ctypes.c_void_p),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class WINDOWPOS(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("hwndInsertAfter", wintypes.HWND),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("cx", ctypes.c_int),
        ("cy", ctypes.c_int),
        ("flags", wintypes.UINT),
    ]

def enable_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness before WinForms initializes."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass


def apply_dwm_styling(hwnd: int, dark: bool = True, rounded: bool = True, small_radius: bool = False) -> None:
    """Apply Windows 11 native rounded corners and dark frame hint (without DwmExtendFrame alpha click-through)."""
    if not hwnd:
        return
    try:
        val = ctypes.c_int(1 if dark else 0)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_USE_IMMERSIVE_DARK_MODE),
            ctypes.byref(val),
            ctypes.sizeof(val),
        )
    except Exception:
        pass
    try:
        pref_val = DWMWCP_DONOTROUND
        if rounded:
            pref_val = DWMWCP_ROUNDSMALL if small_radius else DWMWCP_ROUND
        pref = ctypes.c_int(pref_val)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(DWMWA_WINDOW_CORNER_PREFERENCE),
            ctypes.byref(pref),
            ctypes.sizeof(pref),
        )
    except Exception:
        pass


def enable_resizable_frameless_style(hwnd: int) -> None:
    """Enable native WS_CAPTION | WS_THICKFRAME | min/max/sysmenu so Windows handles Snap, Resize, and WorkArea."""
    if not hwnd:
        return
    try:
        get_ptr = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_ptr = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        get_ptr.argtypes = [wintypes.HWND, ctypes.c_int]
        get_ptr.restype = ctypes.c_ssize_t
        set_ptr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_ptr.restype = ctypes.c_ssize_t
        style = int(get_ptr(wintypes.HWND(hwnd), GWL_STYLE))
        new_style = style | WS_CAPTION | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU
        if new_style != style:
            set_ptr(wintypes.HWND(hwnd), GWL_STYLE, new_style)
        user32.SetWindowPos(
            wintypes.HWND(hwnd),
            None,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
    except Exception:
        pass


def install_frameless_wndproc(
    hwnd: int,
    is_fullscreen_fn: Callable[[], bool],
    get_scale_fn: Callable[[], float],
    min_w: int = 580,
    min_h: int = 400,
) -> None:
    """Install a real Win32 WNDPROC subclass so WM_NCCALCSIZE and WM_NCHITTEST return native LRESULTs."""
    if not hwnd or hwnd in _SUBCLASS_REFS:
        return

    set_ptr = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    set_ptr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    set_ptr.restype = ctypes.c_ssize_t
    user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.CallWindowProcW.restype = LRESULT

    prev_holder: list[int] = [0]

    def _wndproc(h: int, msg: int, wparam: int, lparam: int) -> int:
        fs = False
        try:
            fs = bool(is_fullscreen_fn())
        except Exception:
            pass

        if msg == WM_NCCALCSIZE and wparam != 0 and not fs:
            if user32.IsZoomed(wintypes.HWND(h)):
                patch_nccalcsize_for_taskbar(h, lparam)
            return 0

        if msg == WM_NCACTIVATE and not fs:
            return 1

        if msg == WM_GETMINMAXINFO:
            res = user32.CallWindowProcW(prev_holder[0], h, msg, wparam, lparam)
            if not fs:
                patch_minmaxinfo_for_taskbar(h, lparam, min_w, min_h)
            return res

        if msg == WM_NCHITTEST:
            res = user32.CallWindowProcW(prev_holder[0], h, msg, wparam, lparam)
            if not fs and res in (HTCLIENT, 0, -1):
                if not user32.IsZoomed(wintypes.HWND(h)):
                    sx = ctypes.c_short(lparam & 0xFFFF).value
                    sy = ctypes.c_short((lparam >> 16) & 0xFFFF).value
                    try:
                        scale = float(get_scale_fn())
                    except Exception:
                        scale = 1.0
                    border = max(5, int(round(6 * scale)))
                    ht = hit_test_window_rect(h, sx, sy, border=border)
                    if ht != HTCLIENT:
                        return ht
                if res != HTCLIENT:
                    return HTCLIENT
            return res

        return user32.CallWindowProcW(prev_holder[0], h, msg, wparam, lparam)

    cb = WNDPROC_TYPE(_wndproc)
    prev = int(set_ptr(wintypes.HWND(hwnd), GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p)))
    prev_holder[0] = prev
    _SUBCLASS_REFS[hwnd] = (cb, prev)


def install_popup_wndproc(
    hwnd: int,
    is_noactivate_fn: Callable[[], bool],
    on_deactivate_fn: Callable[[int], None] | None = None,
) -> None:
    """Subclass owned popup form so non-modal popups never steal activation and hiding never drops owner Z-order."""
    if not hwnd or hwnd in _SUBCLASS_REFS:
        return

    set_ptr = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    set_ptr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    set_ptr.restype = ctypes.c_ssize_t
    user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.CallWindowProcW.restype = LRESULT

    prev_holder: list[int] = [0]

    def _popup_wndproc(h: int, msg: int, wparam: int, lparam: int) -> int:
        noact = False
        try:
            noact = bool(is_noactivate_fn())
        except Exception:
            pass

        if msg == WM_WINDOWPOSCHANGING and lparam:
            try:
                wp = ctypes.cast(ctypes.c_void_p(lparam), ctypes.POINTER(WINDOWPOS)).contents
                if wp.flags & SWP_HIDEWINDOW:
                    wp.flags |= SWP_NOACTIVATE | SWP_NOZORDER
                elif noact:
                    wp.flags |= SWP_NOACTIVATE
            except Exception:
                pass
        elif noact and msg == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        elif msg == WM_NCACTIVATE:
            return 1
        elif msg == WM_ACTIVATE and (wparam & 0xFFFF) == WA_INACTIVE:
            res = user32.CallWindowProcW(prev_holder[0], h, msg, wparam, lparam)
            if on_deactivate_fn is not None:
                try:
                    on_deactivate_fn(int(lparam))
                except Exception:
                    pass
            return res

        return user32.CallWindowProcW(prev_holder[0], h, msg, wparam, lparam)

    cb = WNDPROC_TYPE(_popup_wndproc)
    prev = int(set_ptr(wintypes.HWND(hwnd), GWLP_WNDPROC, ctypes.cast(cb, ctypes.c_void_p)))
    prev_holder[0] = prev
    _SUBCLASS_REFS[hwnd] = (cb, prev)


def set_window_noactivate(hwnd: int, noactivate: bool) -> None:
    """Toggle WS_EX_NOACTIVATE so non-modal popups (like omnibox dropdown) do not steal focus."""
    if not hwnd:
        return
    try:
        get_ptr = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_ptr = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        get_ptr.argtypes = [wintypes.HWND, ctypes.c_int]
        get_ptr.restype = ctypes.c_ssize_t
        set_ptr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_ptr.restype = ctypes.c_ssize_t
        ex = int(get_ptr(wintypes.HWND(hwnd), GWL_EXSTYLE))
        new_ex = (ex | WS_EX_NOACTIVATE) if noactivate else (ex & ~WS_EX_NOACTIVATE)
        if new_ex != ex:
            set_ptr(wintypes.HWND(hwnd), GWL_EXSTYLE, new_ex)
    except Exception:
        pass


def is_hwnd_in_targets(hwnd: int, *targets_in: int) -> bool:
    """Return True if hwnd (or its GA_ROOT / GA_ROOTOWNER ancestor) matches any target HWND."""
    if not hwnd:
        return False
    targets = {int(h) for h in targets_in if h}
    if not targets:
        return False
    try:
        val = int(hwnd)
        if val in targets:
            return True
        root = user32.GetAncestor(wintypes.HWND(val), GA_ROOT)
        if root and int(root) in targets:
            return True
        root_owner = user32.GetAncestor(wintypes.HWND(val), GA_ROOTOWNER)
        if root_owner and int(root_owner) in targets:
            return True
    except Exception:
        pass
    return False


def is_foreground_in_hwnds(*hwnds: int) -> bool:
    """Return True if the active foreground window (or its root/owner) matches any given HWND."""
    try:
        fg = user32.GetForegroundWindow()
        if not fg:
            return False
        return is_hwnd_in_targets(int(fg), *hwnds)
    except Exception:
        return False


def restore_foreground_hwnd(hwnd: int) -> None:
    """Restore foreground activation and top Z-order to the main browser window."""
    if not hwnd:
        return
    try:
        user32.SetWindowPos(
            wintypes.HWND(hwnd),
            wintypes.HWND(HWND_TOP),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE,
        )
        user32.SetForegroundWindow(wintypes.HWND(hwnd))
        user32.SetActiveWindow(wintypes.HWND(hwnd))
    except Exception:
        pass


def hide_popup_preserve_owner(popup_hwnd: int, owner_hwnd: int, keep_owner_foreground: bool) -> None:
    """Hide an owned popup without Windows dropping the owner window behind other desktop apps."""
    try:
        if keep_owner_foreground and owner_hwnd:
            user32.SetWindowPos(
                wintypes.HWND(owner_hwnd),
                wintypes.HWND(HWND_TOP),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE,
            )
            user32.SetForegroundWindow(wintypes.HWND(owner_hwnd))
            user32.SetActiveWindow(wintypes.HWND(owner_hwnd))
        if popup_hwnd:
            user32.SetWindowPos(
                wintypes.HWND(popup_hwnd),
                None,
                0,
                0,
                0,
                0,
                SWP_HIDEWINDOW | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
            )
    except Exception:
        pass

def begin_native_drag(hwnd: int) -> None:
    """Initiate native Windows titlebar drag (supports Aero Snap automatically)."""
    if not hwnd:
        return
    try:
        if (user32.GetAsyncKeyState(0x01) & 0x8000) == 0:
            return
        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        lparam = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
        user32.ReleaseCapture()
        user32.SendMessageW(wintypes.HWND(hwnd), WM_NCLBUTTONDOWN, HTCAPTION, lparam)
    except Exception:
        pass


def patch_nccalcsize_for_taskbar(hwnd: int, lparam: int) -> None:
    """Adjust maximized client rect in WM_NCCALCSIZE so maximized window never covers the taskbar."""
    if not hwnd or not lparam:
        return
    try:
        if not user32.IsZoomed(wintypes.HWND(hwnd)):
            return
        hmon = user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return
        ncp = ctypes.cast(ctypes.c_void_p(lparam), ctypes.POINTER(NCCALCSIZE_PARAMS)).contents
        ncp.rgrc[0].left = mi.rcWork.left
        ncp.rgrc[0].top = mi.rcWork.top
        ncp.rgrc[0].right = mi.rcWork.right
        ncp.rgrc[0].bottom = mi.rcWork.bottom
    except Exception:
        pass


def patch_minmaxinfo_for_taskbar(hwnd: int, lparam: int, min_w: int = 560, min_h: int = 380) -> None:
    """Ensure maximizing respects the monitor's work area (taskbar) and enforces min size."""
    if not hwnd or not lparam:
        return
    try:
        hmon = user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return
        mmi = ctypes.cast(ctypes.c_void_p(lparam), ctypes.POINTER(MINMAXINFO)).contents
        rc_work = mi.rcWork
        rc_mon = mi.rcMonitor
        mmi.ptMaxPosition.x = rc_work.left - rc_mon.left
        mmi.ptMaxPosition.y = rc_work.top - rc_mon.top
        mmi.ptMaxSize.x = rc_work.right - rc_work.left
        mmi.ptMaxSize.y = rc_work.bottom - rc_work.top
        mmi.ptMinTrackSize.x = min_w
        mmi.ptMinTrackSize.y = min_h
    except Exception:
        pass


def hit_test_window_rect(hwnd: int, screen_x: int, screen_y: int, border: int = 6) -> int:
    """Return Win32 HT* constant for edge/corner resize against GetWindowRect in screen coordinates."""
    if not hwnd:
        return HTCLIENT
    rc = RECT()
    if not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rc)):
        return HTCLIENT
    left = screen_x < rc.left + border
    right = screen_x >= rc.right - border
    top = screen_y < rc.top + border
    bottom = screen_y >= rc.bottom - border
    if top and left:
        return HTTOPLEFT
    if top and right:
        return HTTOPRIGHT
    if bottom and left:
        return HTBOTTOMLEFT
    if bottom and right:
        return HTBOTTOMRIGHT
    if left:
        return HTLEFT
    if right:
        return HTRIGHT
    if top:
        return HTTOP
    if bottom:
        return HTBOTTOM
    return HTCLIENT


def open_file_native(path: str) -> bool:
    try:
        if path and os.path.exists(path):
            os.startfile(path)  # type: ignore[attr-defined]
            return True
    except Exception:
        pass
    return False


def reveal_in_explorer(path: str) -> bool:
    try:
        if path and os.path.exists(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            return True
        folder = os.path.dirname(path) if path else ""
        if folder and os.path.isdir(folder):
            subprocess.Popen(["explorer", os.path.normpath(folder)])
            return True
    except Exception:
        pass
    return False
