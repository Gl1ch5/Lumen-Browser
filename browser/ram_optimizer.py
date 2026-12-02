"""Aggressive RAM optimization: Win32 working-set trimming, smart auto-discard, and YouTube RAM Diet."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from .memory import PROCESSENTRY32W, TH32CS_SNAPPROCESS, _kernel32, _psapi

if TYPE_CHECKING:
    from .app import BrowserApp

logger = logging.getLogger("lumen.ram_optimizer")

PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

try:
    _psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
    _psapi.EmptyWorkingSet.restype = wintypes.BOOL
except Exception:
    pass


YOUTUBE_BLOAT_SUBSTRINGS: tuple[str, ...] = (
    "/api/stats/",
    "/youtubei/v1/log_event",
    "/ptracking",
    "/pcs/activeview",
    "/pagead/",
    "/error_204",
    "/generate_204",
    "/youtubei/v1/att/",
    "doubleclick.net",
    "googlesyndication.com",
)


def is_youtube_bloat_url(url: str) -> bool:
    """Return True if URL is heavy YouTube telemetry, tracking, or ad bloat safe to block."""
    if not url or not url.startswith(("http://", "https://")):
        return False
    low = url.lower()
    if "youtube.com" not in low and "youtu.be" not in low and "googlevideo.com" not in low:
        return False
    return any(tok in low for tok in YOUTUBE_BLOAT_SUBSTRINGS)


YOUTUBE_RAM_DIET_JS = r"""
(() => {
  try {
    const h = (location.hostname || '').toLowerCase();
    if (!h.endsWith('youtube.com')) return;
    if (window.__lumenYtDietInstalled) return;
    window.__lumenYtDietInstalled = true;

    const STYLE_ID = 'lumen-yt-ram-diet';
    const css = `
      /* Disable GPU-heavy YouTube Ambient Mode / Cinematics glow canvas */
      #cinematics, #cinematics-container, ytd-watch-flexy #cinematics,
      .ytp-ambient-mode-canvas, .html5-video-player .ytp-ce-element-shadow {
        display: none !important;
        visibility: hidden !important;
      }
      /* Disable hover inline video previews that spawn extra video decoders (50-100MB each) */
      ytd-video-preview, #video-preview, #mouseover-overlay, #hover-overlays {
        display: none !important;
        pointer-events: none !important;
      }
    `;
    const injectStyle = () => {
      let el = document.getElementById(STYLE_ID);
      if (!el) {
        el = document.createElement('style');
        el.id = STYLE_ID;
        (document.head || document.documentElement).appendChild(el);
      }
      if (el.textContent !== css) el.textContent = css;
    };
    injectStyle();

    const pruneDom = () => {
      try {
        injectStyle();
        // Remove hidden/offscreen preview video elements that hog decoder memory
        document.querySelectorAll('ytd-video-preview video, #video-preview video').forEach((v) => {
          try { v.pause(); v.removeAttribute('src'); v.load(); v.remove(); } catch (_) {}
        });
        // Disable cinematics attribute if YouTube re-adds it
        const flexy = document.querySelector('ytd-watch-flexy[is-cinematics-enabled]');
        if (flexy) flexy.removeAttribute('is-cinematics-enabled');
        // Trim runaway infinite-scroll home feed cards far above viewport (> 45 items)
        const gridItems = document.querySelectorAll('ytd-rich-grid-renderer ytd-rich-item-renderer');
        if (gridItems.length > 56) {
          const cut = gridItems.length - 44;
          for (let i = 0; i < cut; i++) {
            const r = gridItems[i].getBoundingClientRect();
            if (r.bottom < -1800) gridItems[i].remove();
          }
        }
      } catch (_) {}
    };

    document.addEventListener('DOMContentLoaded', pruneDom, { once: true });
    setInterval(pruneDom, 12000);
  } catch (_) {}
})();
"""


def get_low_ram_chromium_args(settings: dict[str, Any]) -> list[str]:
    """Return tuned Chromium/WebView2 launch flags to dramatically lower baseline RAM."""
    mode = str(settings.get("ram_saver_mode", "aggressive") or "aggressive").lower()
    if mode == "off":
        return [
            "--disable-background-networking",
            "--disable-features=msEdgeSidebarV2,msSmartScreenProtection,msEdgeCollections",
            "--renderer-process-limit=4",
            "--process-per-site",
        ]
    # Aggressive / Balanced: disable BFCache (saves 100-300MB/tab), cap V8 heap & renderer count
    limit = 2 if mode == "aggressive" else 3
    v8_mb = 256 if mode == "aggressive" else 384
    return [
        "--disable-background-networking",
        "--disable-features=msEdgeSidebarV2,msSmartScreenProtection,msEdgeCollections,BackForwardCache,Translate,OptimizationHints",
        f"--renderer-process-limit={limit}",
        "--process-per-site",
        f"--js-flags=--max-old-space-size={v8_mb}",
        "--aggressive-cache-discard",
        "--disk-cache-size=209715200",
        "--media-cache-size=67108864",
    ]


def trim_process_tree_memory(extra_root_pids: list[int] | None = None) -> int:
    """Safely trim Windows working sets across Lumen + all WebView2 child processes via EmptyWorkingSet."""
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


def run_memory_saver_pass(app: "BrowserApp", force_deep: bool = False) -> dict[str, int]:
    """Execute smart tab sleeping, deep WebView2 unloading (0 MB), and working-set trimming."""
    now = time.time()
    sleep_min = float(app.settings.get("sleep_minutes", 1) or 0)
    discard_min = float(app.settings.get("discard_minutes", 4) or 0)
    max_live = int(app.settings.get("max_active_tabs", 4) or 0)
    ram_mode = str(app.settings.get("ram_saver_mode", "aggressive") or "aggressive").lower()

    bg_live = [
        t
        for t in app.tabs
        if t is not app.active_tab and t.webview is not None and not t.is_playing_audio
    ]

    discarded = 0
    slept = 0

    if force_deep:
        # User clicked "Free idle tabs": truly unload ALL idle background tabs to 0 MB!
        for t in list(bg_live):
            if t.discard(allow_pinned=False):
                discarded += 1
            elif not t.is_sleeping and t.suspend():
                slept += 1
        trimmed = trim_process_tree_memory(list(app.webview_pids))
        app.emit_state()
        return {"discarded": discarded, "slept": slept, "trimmed": trimmed}

    if ram_mode == "off":
        return {"discarded": 0, "slept": 0, "trimmed": 0}

    # 1. Deep discard old background tabs FIRST (0 MB renderer RAM!)
    if discard_min > 0:
        discard_sec = discard_min * 60.0
        for t in list(bg_live):
            if not t.pinned and (now - t.last_active_at) >= discard_sec:
                if t.discard():
                    discarded += 1
                    bg_live.remove(t)

    # 2. Enforce max_active_tabs by DEEP-DISCARDING oldest unpinned tabs beyond budget
    if max_live > 0 and len(bg_live) + 1 > max_live:
        candidates = sorted(bg_live, key=lambda x: x.last_active_at)
        excess = len(bg_live) + 1 - max_live
        for t in candidates[:excess]:
            if not t.pinned and t.discard():
                discarded += 1
                bg_live.remove(t)
            elif not t.is_sleeping and t.suspend():
                slept += 1

    # 3. Suspend remaining idle background tabs
    if sleep_min > 0:
        sleep_sec = sleep_min * 60.0
        for t in bg_live:
            if not t.is_sleeping and (now - t.last_active_at) >= sleep_sec:
                if t.suspend():
                    slept += 1

    # 4. Trim OS working sets if aggressive mode or tabs were freed
    trimmed = 0
    if discarded > 0 or slept > 0 or ram_mode == "aggressive":
        trimmed = trim_process_tree_memory(list(app.webview_pids))

    if discarded or slept:
        app.emit_state()
    return {"discarded": discarded, "slept": slept, "trimmed": trimmed}
