"""Main Lumen Browser application shell (WinForms + shared WebView2 environment + single-row chrome)."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
import uuid
from typing import Any

# Load .NET / WinForms / WebView2 assemblies via pywebview's bundled DLLs
try:
    import clr
except Exception:
    os.environ["PYTHONNET_RUNTIME"] = "coreclr"
    import clr

from webview.util import interop_dll_path

clr.AddReference("System.Windows.Forms")
clr.AddReference("System.Drawing")
clr.AddReference("System.Threading")
clr.AddReference(interop_dll_path("Microsoft.Web.WebView2.Core.dll"))
clr.AddReference(interop_dll_path("Microsoft.Web.WebView2.WinForms.dll"))

for _plat in ("win-x64", "win-arm64", "win-x86"):
    _p = interop_dll_path(_plat)
    if os.path.isdir(_p) and _p not in os.environ.get("Path", ""):
        os.environ["Path"] = _p + ";" + os.environ.get("Path", "")

import System.Windows.Forms as WinForms
from System import Action, IntPtr, Object
from System.Drawing import Color, Icon, Point, Size
from System.Threading.Tasks import Task, TaskScheduler
import Microsoft.Web.WebView2.Core as WVCore
from Microsoft.Web.WebView2.WinForms import WebView2

from .chrome_import import inject_cookies_into_webview
from .context_menu import execute_page_context_cmd
from .extension_bridge import ExtensionBridgeServer
from .memory import get_browser_memory_mb
from .mods import ModManager
from .page_cache import CompressedPageCache
from .paths import get_webview_userdata_dir, resource_path
from .proxy import (
    LocalProxyRouter,
    add_host_to_blacklist,
    extract_host,
    remove_host_from_blacklist,
)
from .ram_optimizer import get_low_ram_chromium_args, run_memory_saver_pass
from .server import LocalBrowserServer
from .storage import BrowserStorage, normalize_input_to_url
from .sync_client import sync_pull_and_merge, sync_push
from .tab import BrowserTab
from .tools_features import (
    PIP_TOGGLE_JS,
    UNLOCK_COPY_JS,
    format_cookies_json,
    format_cookies_netscape,
)
from .win32_window import (
    apply_dwm_styling,
    begin_native_drag,
    enable_resizable_frameless_style,
    hide_popup_preserve_owner,
    install_frameless_wndproc,
    install_popup_wndproc,
    is_foreground_in_hwnds,
    is_hwnd_in_targets,
    open_file_native,
    restore_foreground_hwnd,
    reveal_in_explorer,
    set_window_noactivate,
)
logger = logging.getLogger("lumen.app")


THEME_SURFACES = {
    ("fluent", "dark"): (31, 31, 31),      # #1F1F1F (Windows 11 Mica Dark)
    ("fluent", "light"): (243, 243, 243),  # #F3F3F3 (Windows 11 Mica Light)
    ("macos", "dark"): (28, 28, 30),       # #1C1C1E
    ("macos", "light"): (236, 236, 239),   # #ECECEF
    ("oneui", "dark"): (11, 11, 13),       # #0B0B0D
    ("oneui", "light"): (244, 244, 246),   # #F4F4F6
}

CONTENT_SURFACES = {
    ("fluent", "dark"): (25, 25, 25),
    ("fluent", "light"): (249, 249, 249),
    ("macos", "dark"): (22, 22, 24),
    ("macos", "light"): (255, 255, 255),
    ("oneui", "dark"): (14, 14, 16),
    ("oneui", "light"): (252, 252, 254),
}


class MainBrowserForm(WinForms.Form):
    """Native resizable Windows 11 custom-titlebar form (taskbar-safe maximize, zero click-through)."""

    def __init__(self, app: "BrowserApp"):
        super().__init__()
        self._app = app
        self.Text = "Lumen Browser"
        self.FormBorderStyle = getattr(WinForms.FormBorderStyle, "None")
        self.StartPosition = WinForms.FormStartPosition.CenterScreen
        self.MinimumSize = Size(580, 400)
        self.KeyPreview = True
        self.DoubleBuffered = True

        icon_file = resource_path("assets", "icon.ico")
        if os.path.isfile(icon_file):
            try:
                self.Icon = Icon(icon_file)
            except Exception:
                pass

class OverlayPopupForm(WinForms.Form):
    """Borderless owned popup window for floating menus, omnibox autocomplete, and find-in-page."""

    def __init__(self, owner: WinForms.Form):
        super().__init__()
        self.Owner = owner
        self.FormBorderStyle = getattr(WinForms.FormBorderStyle, "None")
        self.ShowInTaskbar = False
        self.StartPosition = WinForms.FormStartPosition.Manual
        self.TopMost = False
        self.DoubleBuffered = True
        self.Size = Size(320, 200)


class BrowserApp:
    """Orchestrates WinForms shell, shared WebView2 environment, single-row chrome, tabs, and storage."""

    def __init__(self) -> None:
        self.storage = BrowserStorage()
        self.settings: dict[str, Any] = self.storage.get_settings()

        self.proxy_router = LocalProxyRouter(self.settings)
        self.proxy_router.start()

        self.page_cache = CompressedPageCache()
        self.mod_manager = ModManager()

        self.server = LocalBrowserServer(
            storage=self.storage,
            on_action=self._on_http_action,
            get_telemetry=self.get_telemetry,
            proxy_router=self.proxy_router,
            page_cache=self.page_cache,
            mod_manager=self.mod_manager,
        )
        self.server.start()
        self.extension_bridge = ExtensionBridgeServer(
            storage=self.storage,
            on_import_bundle=self._on_extension_bundle,
        )
        self.extension_bridge.start()
        self.webview_env: Any = None
        self.webview_pids: set[int] = set()

        self.tabs: list[BrowserTab] = []
        self.active_tab: BrowserTab | None = None
        self.closed_tabs: list[dict[str, Any]] = []
        self.active_downloads: dict[str, dict[str, Any]] = {}
        self._dl_recent: bool = False

        self.is_fullscreen: bool = False
        self._pre_fs_state: Any = None
        self._pre_fs_bounds: Any = None
        self._window_active: bool = True

        self._chrome_ready: bool = False
        self._overlay_ready: bool = False
        self._chrome_queue: list[dict[str, Any]] = []
        self._overlay_mode: str | None = None
        self._overlay_gen: int = 0
        self._last_overlay_dismiss_ts: float = 0.0
        self._last_dismissed_mode: str | None = None
        self._state_dirty: bool = False
        self._last_status_text: str = ""
        self._closing: bool = False
        self._pending_import_cookies: list[dict[str, Any]] = []
        self._sync_timer: Any = None
        self._last_dwm_dark: bool | None = None
        # Build main WinForms shell
        self.form = MainBrowserForm(self)
        self._restore_window_bounds()
        self._apply_form_padding()

        # Root container panel inside resize padding
        self.root_panel = WinForms.Panel()
        self.root_panel.Dock = WinForms.DockStyle.Fill
        self.form.Controls.Add(self.root_panel)

        # Content panel (fills below top chrome bar)
        self.content_panel = WinForms.Panel()
        self.content_panel.Dock = WinForms.DockStyle.Fill
        self.root_panel.Controls.Add(self.content_panel)

        # Top single-row Chrome bar panel
        self.chrome_panel = WinForms.Panel()
        self.chrome_panel.Dock = WinForms.DockStyle.Top
        self.chrome_panel.Height = self._scaled_bar_height()
        self.root_panel.Controls.Add(self.chrome_panel)

        # Chrome WebView2
        self.chrome_webview = WebView2()
        self.chrome_webview.Dock = WinForms.DockStyle.Fill
        self.chrome_webview.CoreWebView2InitializationCompleted += self._on_chrome_ready
        self.chrome_webview.KeyDown += self._on_chrome_keydown
        self.chrome_panel.Controls.Add(self.chrome_webview)

        # Pre-warmed floating Overlay popup
        self.overlay_form = OverlayPopupForm(self.form)
        self.overlay_webview = WebView2()
        self.overlay_webview.Dock = WinForms.DockStyle.Fill
        self.overlay_webview.CoreWebView2InitializationCompleted += self._on_overlay_ready
        self.overlay_webview.KeyDown += self._on_overlay_keydown
        self.overlay_form.Controls.Add(self.overlay_webview)
        self.overlay_form.Deactivate += self._on_overlay_deactivate

        # Form lifecycle events
        self.form.Load += self._on_form_load
        self.form.Shown += self._on_form_shown
        self.form.Activated += self._on_form_activated
        self.form.Deactivate += self._on_form_deactivated
        self.form.Resize += self._on_form_resize
        self.form.Move += self._on_form_move
        self.form.FormClosing += self._on_form_closing

        # Periodic memory saver timer (every 15 seconds)
        self._mem_timer = WinForms.Timer()
        self._mem_timer.Interval = 15000
        self._mem_timer.Tick += self._on_memory_saver_tick

        # Debounced state push timer (16ms coalescing)
        self._emit_timer = WinForms.Timer()
        self._emit_timer.Interval = 16
        self._emit_timer.Tick += self._on_emit_timer_tick

        self._apply_theme_colors()

    # ---- Scaling & Colors ----

    def _dpi_scale(self) -> float:
        try:
            dpi = float(self.form.DeviceDpi)
            return max(1.0, dpi / 96.0)
        except Exception:
            return 1.0

    def _scaled_bar_height(self) -> int:
        override = int(self.settings.get("bar_height_override") or 0)
        if override >= 28:
            base = max(28, min(52, override))
        else:
            base = 36 if self.settings.get("theme") == "oneui" else 34
        return int(round(base * self._dpi_scale()))
    def get_chrome_color(self) -> Color:
        key = (self.settings.get("theme", "fluent"), self.settings.get("color_mode", "dark"))
        r, g, b = THEME_SURFACES.get(key, (31, 31, 31))
        return Color.FromArgb(255, r, g, b)

    def get_surface_color(self) -> Color:
        key = (self.settings.get("theme", "fluent"), self.settings.get("color_mode", "dark"))
        r, g, b = CONTENT_SURFACES.get(key, (25, 25, 25))
        return Color.FromArgb(255, r, g, b)
    def get_active_adaptive_theme(self) -> dict[str, Any] | None:
        if not self.settings.get("adaptive_theme", True):
            return None
        t = self.active_tab
        if t is None or t.is_internal():
            return None
        return t.site_theme

    def apply_active_site_theme(self) -> None:
        adaptive = self.get_active_adaptive_theme()
        if adaptive and isinstance(adaptive.get("chromeRgb"), list):
            r, g, b = adaptive["chromeRgb"]
            chrome_bg = Color.FromArgb(255, int(r), int(g), int(b))
            dark = bool(adaptive.get("isDark", True))
        else:
            chrome_bg = self.get_chrome_color()
            dark = self.settings.get("color_mode", "dark") == "dark"

        self.form.BackColor = chrome_bg
        self.root_panel.BackColor = chrome_bg
        self.chrome_panel.BackColor = chrome_bg
        self.overlay_form.BackColor = chrome_bg
        try:
            self.chrome_webview.BackColor = chrome_bg
            self.chrome_webview.DefaultBackgroundColor = chrome_bg
            self.overlay_webview.BackColor = chrome_bg
            self.overlay_webview.DefaultBackgroundColor = chrome_bg
        except Exception:
            pass
        try:
            if self._last_dwm_dark is not dark:
                self._last_dwm_dark = dark
                if self.form.IsHandleCreated:
                    apply_dwm_styling(int(self.form.Handle.ToInt64()), dark=dark, rounded=True)
                if self.overlay_form.IsHandleCreated:
                    apply_dwm_styling(int(self.overlay_form.Handle.ToInt64()), dark=dark, rounded=True, small_radius=True)
        except Exception:
            pass
        self.emit_state()

    def _apply_theme_colors(self) -> None:
        content_bg = self.get_surface_color()
        self.content_panel.BackColor = content_bg
        if not self.is_fullscreen:
            self.chrome_panel.Height = self._scaled_bar_height()

        for tab in self.tabs:
            tab.apply_color_scheme()
        self.apply_active_site_theme()

    def _apply_form_padding(self) -> None:
        if self.is_fullscreen or self.form.WindowState == WinForms.FormWindowState.Maximized:
            self.form.Padding = WinForms.Padding(0)
        else:
            self.form.Padding = WinForms.Padding(4, 2, 4, 4)
    def _restore_window_bounds(self) -> None:
        saved = self.storage.load_window_bounds()
        if saved:
            try:
                w = max(640, int(saved.get("width", 1280)))
                h = max(440, int(saved.get("height", 820)))
                x = int(saved.get("x", 80))
                y = int(saved.get("y", 60))
                # Ensure visible on at least one monitor
                rect_ok = False
                for scr in WinForms.Screen.AllScreens:
                    wa = scr.WorkingArea
                    if x + 120 > wa.Left and x < wa.Right - 120 and y + 60 > wa.Top and y < wa.Bottom - 60:
                        rect_ok = True
                        break
                self.form.Size = Size(w, h)
                if rect_ok:
                    self.form.StartPosition = WinForms.FormStartPosition.Manual
                    self.form.Location = Point(x, y)
                if saved.get("maximized"):
                    self.form.WindowState = WinForms.FormWindowState.Maximized
                return
            except Exception:
                pass
        self.form.Size = Size(1280, 820)

    # ---- UI Thread Marshaling ----

    def ui_invoke(self, fn: Any) -> None:
        if self._closing:
            return
        try:
            if self.form.IsDisposed or not self.form.IsHandleCreated:
                return
            if self.form.InvokeRequired:
                self.form.BeginInvoke(Action(fn))
            else:
                fn()
        except Exception:
            logger.exception("ui_invoke failed")

    # ---- Startup & Shared WebView2 Environment ----

    def run(self) -> None:
        WinForms.Application.EnableVisualStyles()
        WinForms.Application.Run(self.form)

    def _on_form_load(self, sender: Any, e: Any) -> None:
        hwnd = int(self.form.Handle.ToInt64())
        install_frameless_wndproc(
            hwnd,
            is_fullscreen_fn=lambda: self.is_fullscreen,
            get_scale_fn=self._dpi_scale,
            min_w=580,
            min_h=400,
        )
        enable_resizable_frameless_style(hwnd)
        dark = self.settings.get("color_mode", "dark") == "dark"
        apply_dwm_styling(hwnd, dark=dark, rounded=True)
        self._init_shared_webview_env()
    def _on_form_shown(self, sender: Any, e: Any) -> None:
        self._mem_timer.Start()

    def _init_shared_webview_env(self) -> None:
        userdata = get_webview_userdata_dir()
        opts = WVCore.CoreWebView2EnvironmentOptions()
        args_list = get_low_ram_chromium_args(self.settings) + [
            f"--proxy-server={self.proxy_router.local_proxy_url}",
            "--proxy-bypass-list=127.0.0.1;localhost;<-loopback>",
        ]
        if not self.settings.get("hardware_accel", True):
            args_list.append("--disable-gpu")
        opts.AdditionalBrowserArguments = " ".join(args_list)
        try:
            opts.EnableTrackingPrevention = True
        except Exception:
            pass

        task = WVCore.CoreWebView2Environment.CreateAsync(None, userdata, opts)

        def _on_env(t: Any) -> None:
            if self._closing:
                return
            try:
                if t.IsFaulted:
                    logger.error("CoreWebView2Environment creation failed: %s", t.Exception)
                    return
                self.webview_env = t.Result
                self._init_chrome_and_initial_tabs()
            except Exception:
                logger.exception("Failed handling CoreWebView2Environment")

        task.ContinueWith(
            Action[Task[WVCore.CoreWebView2Environment]](_on_env),
            TaskScheduler.FromCurrentSynchronizationContext(),
        )

    def _init_chrome_and_initial_tabs(self) -> None:
        bg = self.get_chrome_color()
        try:
            c_opts = self.webview_env.CreateCoreWebView2ControllerOptions()
            c_opts.DefaultBackgroundColor = bg
            self.chrome_webview.EnsureCoreWebView2Async(self.webview_env, c_opts)
        except Exception:
            self.chrome_webview.EnsureCoreWebView2Async(self.webview_env)

        # Pre-warm overlay form offscreen once so popups open instantaneously
        try:
            self.overlay_form.CreateControl()
            ov_hwnd = int(self.overlay_form.Handle.ToInt64())
            install_popup_wndproc(
                ov_hwnd,
                is_noactivate_fn=lambda: self._overlay_mode == "omnibox",
                on_deactivate_fn=self._on_popup_win32_deactivate,
            )
            dark = self.settings.get("color_mode", "dark") == "dark"
            apply_dwm_styling(ov_hwnd, dark=dark, rounded=True, small_radius=True)
            o_opts = self.webview_env.CreateCoreWebView2ControllerOptions()
            o_opts.DefaultBackgroundColor = bg
            self.overlay_webview.EnsureCoreWebView2Async(self.webview_env, o_opts)
        except Exception:
            try:
                self.overlay_webview.EnsureCoreWebView2Async(self.webview_env)
            except Exception:
                pass

        # Restore previous session lazily or open default home tab
        restored = False
        if self.settings.get("startup_mode", "restore") == "restore":
            sess = self.storage.load_session()
            if sess and sess.get("tabs"):
                saved_tabs = sess["tabs"]
                active_idx = int(sess.get("active_index", 0))
                active_idx = max(0, min(len(saved_tabs) - 1, active_idx))
                for idx, st in enumerate(saved_tabs):
                    is_act = idx == active_idx
                    self.create_tab(
                        url=st.get("url") or "lumen://newtab",
                        title=st.get("title") or "",
                        favicon=st.get("favicon") or "",
                        pinned=bool(st.get("pinned", False)),
                        activate=is_act,
                        lazy=not is_act,  # 0 MB RAM for inactive restored tabs!
                    )
                restored = True

        if not restored:
            if not self.settings.get("onboarding_done", False) and not os.environ.get("LUMEN_SKIP_WELCOME"):
                start_url = "lumen://welcome"
            elif self.settings.get("homepage_mode") == "google_web":
                start_url = "https://www.google.com"
            else:
                start_url = "lumen://newtab"
            self.create_tab(url=start_url, activate=True)

        self._startup_sync_pull()
    def _on_chrome_ready(self, sender: Any, args: Any) -> None:
        if not args.IsSuccess:
            logger.error("Chrome WebView2 failed: %s", args.InitializationException)
            return
        core = self.chrome_webview.CoreWebView2
        try:
            core.Settings.AreDefaultContextMenusEnabled = False
            core.Settings.IsStatusBarEnabled = False
            core.Settings.IsZoomControlEnabled = False
            core.Settings.IsPinchZoomEnabled = False
            core.Settings.AreDevToolsEnabled = False
            self.register_webview_pid(int(core.BrowserProcessId))
        except Exception:
            pass

        core.WebMessageReceived += self._on_chrome_message
        core.NavigationCompleted += self._on_chrome_nav_done
        core.Navigate(f"{self.server.base_url}/chrome/index.html")

    def _on_chrome_nav_done(self, sender: Any, args: Any) -> None:
        self._chrome_ready = True
        for msg in self._chrome_queue:
            self._post_to_chrome(msg)
        self._chrome_queue.clear()
        self._push_state_now()

    def _on_overlay_ready(self, sender: Any, args: Any) -> None:
        if not args.IsSuccess:
            return
        core = self.overlay_webview.CoreWebView2
        try:
            core.Settings.AreDefaultContextMenusEnabled = False
            core.Settings.IsStatusBarEnabled = False
            core.Settings.IsZoomControlEnabled = False
            core.Settings.IsPinchZoomEnabled = False
            core.Settings.AreDevToolsEnabled = False
        except Exception:
            pass
        core.WebMessageReceived += self._on_overlay_message
        core.NavigationCompleted += self._on_overlay_nav_done
        core.Navigate(f"{self.server.base_url}/overlay/index.html")

    def _on_overlay_nav_done(self, sender: Any, args: Any) -> None:
        self._overlay_ready = True
        try:
            self.overlay_webview.CoreWebView2.MemoryUsageTargetLevel = (
                WVCore.CoreWebView2MemoryUsageTargetLevel.Low
            )
        except Exception:
            pass

    # ---- Messaging Helpers ----

    def _post_to_chrome(self, payload: dict[str, Any]) -> None:
        if self._closing:
            return
        if not self._chrome_ready or self.chrome_webview.CoreWebView2 is None:
            self._chrome_queue.append(payload)
            return
        try:
            self.chrome_webview.CoreWebView2.PostWebMessageAsJson(
                json.dumps(payload, ensure_ascii=False)
            )
        except Exception:
            pass

    def _post_to_overlay(self, payload: dict[str, Any]) -> None:
        if self._closing or not self._overlay_ready or self.overlay_webview.CoreWebView2 is None:
            return
        try:
            self.overlay_webview.CoreWebView2.PostWebMessageAsJson(
                json.dumps(payload, ensure_ascii=False)
            )
        except Exception:
            pass

    def emit_state(self) -> None:
        """Coalesce rapid tab/nav events into one crisp UI push per frame."""
        if self._closing:
            return
        self._state_dirty = True
        if not self._emit_timer.Enabled:
            self._emit_timer.Start()

    def _on_emit_timer_tick(self, sender: Any, e: Any) -> None:
        self._emit_timer.Stop()
        if self._state_dirty:
            self._state_dirty = False
            self._push_state_now()

    def get_download_state(self) -> dict[str, Any]:
        in_prog = [d for d in self.active_downloads.values() if d.get("state") == "in_progress"]
        tot = sum(max(0, int(d.get("total_bytes") or 0)) for d in in_prog)
        rec = sum(max(0, int(d.get("received_bytes") or 0)) for d in in_prog)
        pct = min(100, round((rec / tot) * 100)) if tot > 0 else (45 if in_prog else 100)
        return {
            "activeCount": len(in_prog),
            "progress": pct,
            "hasRecent": self._dl_recent or len(in_prog) > 0,
        }

    def _push_state_now(self) -> None:
        active_id = self.active_tab.id if self.active_tab else None
        dl_state = self.get_download_state()
        override = int(self.settings.get("bar_height_override") or 0)
        bar_css_h = max(28, min(52, override)) if override >= 28 else (36 if self.settings.get("theme") == "oneui" else 34)
        payload = {
            "type": "state",
            "theme": self.settings.get("theme", "fluent"),
            "colorMode": self.settings.get("color_mode", "dark"),
            "windowActive": self._window_active,
            "maximized": self.form.WindowState == WinForms.FormWindowState.Maximized,
            "fullscreen": self.is_fullscreen,
            "activeTabId": active_id,
            "tabs": [t.to_state_dict() for t in self.tabs],
            "activeDownloads": dl_state["activeCount"],
            "downloadState": dl_state,
            "canReopenClosed": len(self.closed_tabs) > 0,
            "statusText": self._last_status_text,
            "proxy": self.get_proxy_state(),
            "adaptiveTheme": self.get_active_adaptive_theme(),
            "barHeight": bar_css_h,
            "modsCss": self.mod_manager.get_active_chrome_css(),
        }
        self._post_to_chrome(payload)

    def get_proxy_state(self) -> dict[str, Any]:
        t = self.active_tab
        active_host = ""
        if t and not t.is_internal() and t.url.startswith(("http://", "https://")):
            active_host = extract_host(t.url)
        active_bypassed = self.proxy_router.is_host_bypassed(active_host) if active_host else False
        host_val = str(self.settings.get("proxy_host", "") or "").strip()
        return {
            "enabled": bool(self.settings.get("proxy_enabled", False)),
            "type": str(self.settings.get("proxy_type", "socks5") or "socks5"),
            "host": host_val,
            "port": int(self.settings.get("proxy_port", 1080) or 1080),
            "configured": bool(host_val),
            "activeHost": active_host,
            "activeBypassed": active_bypassed,
        }

    # ---- Tab Management ----

    def create_tab(
        self,
        url: str = "lumen://newtab",
        title: str = "",
        favicon: str = "",
        pinned: bool = False,
        private: bool = False,
        activate: bool = True,
        lazy: bool = False,
        index: int | None = None,
        newwin_args: Any = None,
        newwin_deferral: Any = None,
    ) -> BrowserTab:
        tab = BrowserTab(
            app=self,
            url=url,
            title=title,
            favicon=favicon,
            pinned=pinned,
            private=private,
            lazy=lazy,
        )
        if index is not None and 0 <= index <= len(self.tabs):
            self.tabs.insert(index, tab)
        else:
            if pinned:
                pin_end = sum(1 for t in self.tabs if t.pinned)
                self.tabs.insert(pin_end, tab)
            else:
                self.tabs.append(tab)

        if activate:
            self.activate_tab(tab.id, newwin_args=newwin_args, newwin_deferral=newwin_deferral)
        elif not lazy:
            tab.ensure_created(visible=False, newwin_args=newwin_args, newwin_deferral=newwin_deferral)
        self.emit_state()
        return tab

    def get_tab(self, tab_id: str) -> BrowserTab | None:
        for t in self.tabs:
            if t.id == tab_id:
                return t
        return None

    def activate_tab(
        self,
        tab_id: str,
        newwin_args: Any = None,
        newwin_deferral: Any = None,
    ) -> None:
        target = self.get_tab(tab_id)
        if target is None:
            return
        self.dismiss_overlay()
        prev = self.active_tab
        if prev is not None and prev is not target:
            prev.hide()
        self.active_tab = target
        self._last_status_text = ""
        if target.webview is None:
            target.ensure_created(visible=True, newwin_args=newwin_args, newwin_deferral=newwin_deferral)
        else:
            target.show()
            try:
                fh = int(self.form.Handle.ToInt64()) if self.form.IsHandleCreated else 0
                if fh and is_foreground_in_hwnds(fh):
                    target.webview.Focus()
            except Exception:
                pass
        self.apply_active_site_theme()
        if self.settings.get("adaptive_theme", True) and not target.is_internal() and target.site_theme is None:
            target.sample_site_theme(schedule_spa_retry=False)

    def close_tab(self, tab_id: str, force: bool = False) -> None:
        idx = next((i for i, t in enumerate(self.tabs) if t.id == tab_id), -1)
        if idx < 0:
            return
        tab = self.tabs[idx]
        if tab.pinned and not force:
            return

        if not tab.private and tab.url != "lumen://newtab":
            self.closed_tabs.append(
                {"url": tab.url, "title": tab.title, "favicon": tab.favicon, "index": idx}
            )
            if len(self.closed_tabs) > 30:
                self.closed_tabs.pop(0)

        was_active = self.active_tab is tab
        self.tabs.pop(idx)

        if not self.tabs:
            self.active_tab = None
            start_url = (
                "https://www.google.com"
                if self.settings.get("homepage_mode") == "google_web"
                else "lumen://newtab"
            )
            self.create_tab(url=start_url, activate=True)
            tab.dispose()
            return

        if was_active:
            next_idx = min(idx, len(self.tabs) - 1)
            self.active_tab = None
            self.activate_tab(self.tabs[next_idx].id)
            tab.dispose()
        else:
            tab.dispose()
            self.emit_state()
    def close_other_tabs(self, keep_tab_id: str) -> None:
        to_close = [t.id for t in self.tabs if t.id != keep_tab_id and not t.pinned]
        for tid in to_close:
            self.close_tab(tid)

    def close_tabs_to_right(self, tab_id: str) -> None:
        idx = next((i for i, t in enumerate(self.tabs) if t.id == tab_id), -1)
        if idx < 0:
            return
        to_close = [t.id for t in self.tabs[idx + 1 :] if not t.pinned]
        for tid in to_close:
            self.close_tab(tid)

    def reopen_closed_tab(self) -> None:
        if not self.closed_tabs:
            return
        item = self.closed_tabs.pop()
        self.create_tab(
            url=item["url"],
            title=item.get("title", ""),
            favicon=item.get("favicon", ""),
            index=min(item.get("index", len(self.tabs)), len(self.tabs)),
            activate=True,
        )

    def duplicate_tab(self, tab_id: str) -> None:
        idx = next((i for i, t in enumerate(self.tabs) if t.id == tab_id), -1)
        if idx < 0:
            return
        src = self.tabs[idx]
        self.create_tab(url=src.url, private=src.private, index=idx + 1, activate=True)

    def toggle_pin_tab(self, tab_id: str) -> None:
        idx = next((i for i, t in enumerate(self.tabs) if t.id == tab_id), -1)
        if idx < 0:
            return
        tab = self.tabs.pop(idx)
        tab.pinned = not tab.pinned
        pin_count = sum(1 for t in self.tabs if t.pinned)
        if tab.pinned:
            self.tabs.insert(pin_count, tab)
        else:
            self.tabs.insert(pin_count, tab)
        self.emit_state()

    def reorder_tab(self, tab_id: str, to_index: int) -> None:
        from_idx = next((i for i, t in enumerate(self.tabs) if t.id == tab_id), -1)
        if from_idx < 0:
            return
        tab = self.tabs[from_idx]
        pin_count = sum(1 for t in self.tabs if t.pinned)
        if tab.pinned:
            to_index = max(0, min(pin_count - 1, to_index))
        else:
            to_index = max(pin_count, min(len(self.tabs) - 1, to_index))
        if from_idx == to_index:
            return
        self.tabs.pop(from_idx)
        self.tabs.insert(to_index, tab)
        self.emit_state()

    def cycle_tab(self, step: int = 1) -> None:
        if len(self.tabs) < 2 or self.active_tab is None:
            return
        idx = next((i for i, t in enumerate(self.tabs) if t.id == self.active_tab.id), 0)
        nxt = (idx + step) % len(self.tabs)
        self.activate_tab(self.tabs[nxt].id)

    def open_or_focus_internal(self, page: str) -> None:
        base_page = page.split("?", 1)[0]
        base_url = f"lumen://{base_page}"
        target_url = f"lumen://{page}"
        for t in self.tabs:
            if t.url == base_url:
                self.activate_tab(t.id)
                if "?" in page:
                    t.navigate(target_url)
                return
        self.create_tab(url=target_url, activate=True)

    # ---- Downloads ----

    def register_download(self, op: Any, filename: str, filepath: str) -> None:
        dl_id = uuid.uuid4().hex[:10]
        url = str(op.Uri or "")
        total = int(op.TotalBytesToReceive or 0)
        started_at = time.time()

        entry = {
            "id": dl_id,
            "op": op,
            "url": url,
            "filename": filename,
            "filepath": filepath,
            "total_bytes": total,
            "received_bytes": 0,
            "state": "in_progress",
            "started_at": started_at,
        }
        self.active_downloads[dl_id] = entry
        self.storage.upsert_download(dl_id, url, filename, filepath, total, 0, "in_progress", started_at)

        def _sync_state(sender: Any, args: Any) -> None:
            try:
                rec = int(op.BytesReceived or 0)
                tot = int(op.TotalBytesToReceive or 0)
                st_str = str(op.State).lower()
                if "completed" in st_str:
                    state = "completed"
                elif "interrupted" in st_str:
                    state = "paused" if bool(op.CanResume) else "interrupted"
                else:
                    state = "in_progress"
                entry["received_bytes"] = rec
                entry["total_bytes"] = tot
                entry["state"] = state
                fin = time.time() if state != "in_progress" else None
                self.storage.upsert_download(
                    dl_id, url, filename, filepath, tot, rec, state, started_at, fin
                )
                self.emit_state()
                if self._overlay_mode == "downloads":
                    self._refresh_downloads_overlay()
            except Exception:
                pass

        op.BytesReceivedChanged += _sync_state
        op.StateChanged += _sync_state
        self._dl_recent = True
        self.emit_state()
        self.show_overlay("downloads")
    def handle_download_action(self, body: dict[str, Any]) -> Any:
        dl_id = str(body.get("id", ""))
        cmd = str(body.get("cmd", ""))
        filepath = str(body.get("filepath", ""))
        entry = self.active_downloads.get(dl_id)
        op = entry["op"] if entry else None

        if cmd == "open":
            return open_file_native(filepath or (entry["filepath"] if entry else ""))
        if cmd == "reveal":
            return reveal_in_explorer(filepath or (entry["filepath"] if entry else ""))
        if cmd == "pause" and op is not None:
            try:
                op.Pause()
                return True
            except Exception:
                return False
        if cmd == "resume" and op is not None:
            try:
                op.Resume()
                return True
            except Exception:
                return False
        if cmd == "cancel" and op is not None:
            try:
                op.Cancel()
                return True
            except Exception:
                return False
        return False

    # ---- Overlays (Omnibox Dropdown, Menu, Tab Context Menu, Downloads, Find-in-Page) ----

    def show_overlay(self, mode: str, data: dict[str, Any] | None = None, anchor: dict[str, Any] | None = None) -> None:
        if not self._overlay_ready or self._closing:
            return
        scale = self._dpi_scale()
        top_left = self.root_panel.PointToScreen(Point(0, self.chrome_panel.Height))
        root_w = self.root_panel.ClientSize.Width
        root_h = self.root_panel.ClientSize.Height

        if mode == "omnibox":
            ax = int((anchor or {}).get("x", 0) * scale)
            aw = int((anchor or {}).get("w", 460) * scale)
            w = max(int(340 * scale), min(aw, root_w - int(16 * scale)))
            x = max(top_left.X + int(8 * scale), min(top_left.X + ax, top_left.X + root_w - w - int(8 * scale)))
            y = top_left.Y + int(4 * scale)
            h = int(280 * scale)
        elif mode == "menu":
            w = int(252 * scale)
            h = int(430 * scale)
            x = top_left.X + root_w - w - int(10 * scale)
            y = top_left.Y + int(4 * scale)
        elif mode == "downloads":
            w = int(340 * scale)
            h = int(320 * scale)
            x = top_left.X + root_w - w - int(10 * scale)
            y = top_left.Y + int(4 * scale)
        elif mode == "tab_context":
            ax = int((anchor or {}).get("x", 80) * scale)
            w = int(218 * scale)
            h = int(328 * scale)
            x = max(top_left.X + int(6 * scale), min(top_left.X + ax, top_left.X + root_w - w - int(6 * scale)))
            y = top_left.Y + int(4 * scale)
        elif mode == "proxy":
            w = int(288 * scale)
            h = int(220 * scale)
            ax = (anchor or {}).get("x")
            if ax is not None:
                x = max(top_left.X + int(8 * scale), min(top_left.X + int(ax * scale) - w + int(28 * scale), top_left.X + root_w - w - int(10 * scale)))
            else:
                x = top_left.X + root_w - w - int(10 * scale)
            y = top_left.Y + int(4 * scale)
        elif mode == "tools":
            w = int(292 * scale)
            h = int(420 * scale)
            ax = (anchor or {}).get("x")
            if ax is not None:
                x = max(top_left.X + int(8 * scale), min(top_left.X + int(ax * scale) - w + int(32 * scale), top_left.X + root_w - w - int(10 * scale)))
            else:
                x = top_left.X + root_w - w - int(10 * scale)
            y = top_left.Y + int(4 * scale)
        elif mode == "cookies":
            w = int(340 * scale)
            h = int(380 * scale)
            x = top_left.X + root_w - w - int(10 * scale)
            y = top_left.Y + int(4 * scale)
        elif mode == "find":
            w = int(336 * scale)
            h = int(52 * scale)
            x = top_left.X + root_w - w - int(16 * scale)
            y = top_left.Y + int(10 * scale)
        elif mode == "page_context":
            max_win_w = max(int(220 * scale), min(int(272 * scale), root_w - int(20 * scale)))
            w = max_win_w
            h = int(180 * scale)
            sx = int((anchor or {}).get("screen_x", top_left.X + 40))
            sy = int((anchor or {}).get("screen_y", top_left.Y + 40))
            scr = WinForms.Screen.FromPoint(Point(sx, sy))
            wa = scr.WorkingArea
            x = sx if (sx + w + 6 <= wa.Right) else max(wa.Left + 6, sx - w)
            x = max(wa.Left + 4, min(x, wa.Right - w - 4))
            y = max(wa.Top + 4, min(sy, wa.Bottom - int(100 * scale)))
            h = min(h, max(int(100 * scale), wa.Bottom - wa.Top - 12))
            self._overlay_mode = mode
            self.overlay_form.Location = Point(x, y)
            self.overlay_form.Size = Size(w, h)
        else:
            return

        if mode != "page_context":
            h = min(h, max(int(52 * scale), root_h - self.chrome_panel.Height - int(20 * scale)))
            self._overlay_mode = mode
            self.overlay_form.Location = Point(x, y)
            self.overlay_form.Size = Size(w, h)
        try:
            self.overlay_webview.CoreWebView2.MemoryUsageTargetLevel = (
                WVCore.CoreWebView2MemoryUsageTargetLevel.Normal
            )
        except Exception:
            pass

        payload = {
            "type": "open",
            "mode": mode,
            "theme": self.settings.get("theme", "fluent"),
            "colorMode": self.settings.get("color_mode", "dark"),
            "adaptiveTheme": self.get_active_adaptive_theme(),
            "modsCss": self.mod_manager.get_active_chrome_css(),
            "data": data or {},
        }
        if mode == "menu":
            t = self.active_tab
            payload["data"] = {
                "zoom": round(t.zoom_factor * 100) if t else 100,
                "theme": self.settings.get("theme", "fluent"),
                "colorMode": self.settings.get("color_mode", "dark"),
                "adaptive": bool(self.settings.get("adaptive_theme", True)),
                "adblock": bool(self.settings.get("adblock_enabled", False)),
                "proxy": self.get_proxy_state(),
                "telemetry": self.get_telemetry(),
            }
        elif mode == "tools":
            t = self.active_tab
            payload["data"] = {
                "url": t.url if t else "",
                "internal": t.is_internal() if t else True,
                "adaptive": bool(self.settings.get("adaptive_theme", True)),
                "autoDark": bool(self.settings.get("auto_dark_sites", True)),
                "adaptiveFont": bool(self.settings.get("adaptive_font", False)),
                "adblock": bool(self.settings.get("adblock_enabled", False)),
                "sponsorblock": bool(self.settings.get("sponsorblock_enabled", True)),
                "proxy": self.get_proxy_state(),
                "telemetry": self.get_telemetry(),
            }
        elif mode == "proxy":
            payload["data"] = self.get_proxy_state()
        elif mode == "downloads":
            payload["data"] = {"items": self.storage.get_downloads(20)}

        self._overlay_mode = mode
        self._overlay_gen += 1
        try:
            if self.overlay_form.IsHandleCreated:
                set_window_noactivate(int(self.overlay_form.Handle.ToInt64()), mode == "omnibox")
        except Exception:
            pass
        self._post_to_overlay(payload)

        if not self.overlay_form.Visible:
            if self.overlay_form.Owner is not self.form:
                self.overlay_form.Owner = self.form
            self.overlay_form.Show()
        if mode in ("find", "menu", "tab_context", "downloads", "proxy", "tools", "cookies", "page_context"):
            self.overlay_form.Activate()
            try:
                self.overlay_webview.Focus()
            except Exception:
                pass

    def resize_overlay_height(self, css_height: int) -> None:
        if not self._overlay_mode or not self.overlay_form.Visible:
            return
        scale = self._dpi_scale()
        if self._overlay_mode == "page_context":
            scr = WinForms.Screen.FromControl(self.overlay_form)
            wa = scr.WorkingArea
            win_max_h = max(int(140 * scale), self.form.Height - int(24 * scale))
            max_h = min(win_max_h, max(int(100 * scale), wa.Bottom - wa.Top - 12))
            target_h = max(int(48 * scale), min(int(round(css_height * scale)), max_h))
            if abs(self.overlay_form.Height - target_h) > 1:
                self.overlay_form.Height = target_h
            if self.overlay_form.Bottom > wa.Bottom - 4:
                self.overlay_form.Top = max(wa.Top + 4, wa.Bottom - target_h - 4)
            return
        max_h = max(int(60 * scale), self.content_panel.Height - int(24 * scale))
        target_h = max(int(48 * scale), min(int(round(css_height * scale)), max_h))
        if abs(self.overlay_form.Height - target_h) > 1:
            self.overlay_form.Height = target_h

    def _refresh_downloads_overlay(self) -> None:
        if self._overlay_mode == "downloads" and self.overlay_form.Visible:
            self._post_to_overlay({"type": "downloads_update", "items": self.storage.get_downloads(20)})

    def _schedule_deferred_overlay_deactivate(self, activating_hwnd: int = 0) -> None:
        if self._closing or self._overlay_mode not in (
            "menu",
            "tab_context",
            "downloads",
            "proxy",
            "tools",
            "cookies",
            "page_context",
        ):
            return
        gen = self._overlay_gen
        mode = self._overlay_mode

        def _finish() -> None:
            if self._closing or self._overlay_gen != gen or self._overlay_mode != mode:
                return
            if not self.overlay_form.Visible:
                self._overlay_mode = None
                return
            try:
                ov_hwnd = int(self.overlay_form.Handle.ToInt64()) if self.overlay_form.IsHandleCreated else 0
                if ov_hwnd and is_foreground_in_hwnds(ov_hwnd):
                    return
            except Exception:
                pass
            self.dismiss_overlay(from_deactivate=True, activating_hwnd=activating_hwnd)

        try:
            if self.form.IsHandleCreated and not self.form.IsDisposed:
                self.form.BeginInvoke(Action(_finish))
                return
        except Exception:
            pass
        _finish()

    def _on_popup_win32_deactivate(self, activating_hwnd: int) -> None:
        self._schedule_deferred_overlay_deactivate(activating_hwnd)

    def dismiss_overlay(
        self,
        keep_find: bool = False,
        from_deactivate: bool = False,
        activating_hwnd: int = 0,
    ) -> None:
        if keep_find and self._overlay_mode == "find":
            return
        prev_mode = self._overlay_mode
        was_omnibox = prev_mode == "omnibox"
        self._overlay_mode = None
        if prev_mode:
            self._last_dismissed_mode = prev_mode
            self._last_overlay_dismiss_ts = time.monotonic()
        if self.overlay_form.Visible:
            main_hwnd = int(self.form.Handle.ToInt64()) if self.form.IsHandleCreated else 0
            ov_hwnd = int(self.overlay_form.Handle.ToInt64()) if self.overlay_form.IsHandleCreated else 0
            in_app = False
            try:
                in_app = is_foreground_in_hwnds(main_hwnd, ov_hwnd)
                if not in_app and activating_hwnd and main_hwnd:
                    in_app = is_hwnd_in_targets(activating_hwnd, main_hwnd, ov_hwnd)
            except Exception:
                in_app = False

            # Hide with SWP_NOACTIVATE|SWP_NOZORDER after securing owner foreground so Windows never
            # drops the main browser behind other desktop windows when dismissing popups.
            hide_popup_preserve_owner(ov_hwnd, main_hwnd, keep_owner_foreground=in_app)
            self.overlay_form.Hide()
            if in_app and main_hwnd and not is_foreground_in_hwnds(main_hwnd):
                restore_foreground_hwnd(main_hwnd)
            try:
                if self.overlay_webview.CoreWebView2 is not None:
                    self.overlay_webview.CoreWebView2.MemoryUsageTargetLevel = (
                        WVCore.CoreWebView2MemoryUsageTargetLevel.Low
                    )
            except Exception:
                pass
        if was_omnibox:
            self._post_to_chrome({"type": "collapse_url"})

    def _on_overlay_deactivate(self, sender: Any, e: Any) -> None:
        self._schedule_deferred_overlay_deactivate(0)

    def _was_just_dismissed(self, *modes: str, window_sec: float = 0.28) -> bool:
        return (
            self._last_dismissed_mode in modes
            and (time.monotonic() - self._last_overlay_dismiss_ts) < window_sec
        )

    # ---- Chrome & Overlay WebMessage Dispatch ----

    def _on_chrome_message(self, sender: Any, args: Any) -> None:
        try:
            msg = json.loads(args.WebMessageAsJson)
        except Exception:
            return
        action = msg.get("action")
        if action == "drag_window":
            if self._overlay_mode is not None or (time.monotonic() - self._last_overlay_dismiss_ts) < 0.16:
                self.dismiss_overlay(keep_find=True)
                return
            begin_native_drag(int(self.form.Handle.ToInt64()))
        elif action == "toggle_maximize":
            self.toggle_maximize()
        elif action == "minimize":
            self.form.WindowState = WinForms.FormWindowState.Minimized
        elif action == "close_window":
            self.form.Close()
        elif action == "new_tab":
            start_url = (
                "https://www.google.com"
                if self.settings.get("homepage_mode") == "google_web"
                else "lumen://newtab"
            )
            self.create_tab(url=start_url, activate=True)
        elif action == "activate_tab":
            self.activate_tab(str(msg.get("tabId", "")))
        elif action == "close_tab":
            self.close_tab(str(msg.get("tabId", "")))
        elif action == "reorder_tab":
            self.reorder_tab(str(msg.get("tabId", "")), int(msg.get("toIndex", 0)))
        elif action == "toggle_mute":
            t = self.get_tab(str(msg.get("tabId", "")))
            if t:
                t.toggle_mute()
        elif action == "back":
            if self.active_tab:
                self.active_tab.go_back()
        elif action == "forward":
            if self.active_tab:
                self.active_tab.go_forward()
        elif action == "reload":
            if self.active_tab:
                if self.active_tab.is_loading:
                    self.active_tab.stop()
                else:
                    self.active_tab.reload(hard=bool(msg.get("hard")))
        elif action == "navigate":
            raw = str(msg.get("input", "")).strip()
            self.dismiss_overlay()
            if self.active_tab and raw:
                url = normalize_input_to_url(raw, self.settings.get("search_engine", "google"))
                self.active_tab.navigate(url)
                if self.active_tab.webview:
                    self.active_tab.webview.Focus()
        elif action == "toggle_bookmark":
            if self.active_tab and not self.active_tab.is_internal():
                self.storage.toggle_bookmark(
                    self.active_tab.url, self.active_tab.title, self.active_tab.favicon
                )
                self.emit_state()
                self._schedule_sync_push()
        elif action == "open_menu":
            if self._overlay_mode == "menu":
                self.dismiss_overlay()
            elif self._was_just_dismissed("menu"):
                self._last_dismissed_mode = None
            else:
                if self.get_download_state()["activeCount"] == 0 and self._dl_recent:
                    self._dl_recent = False
                    self.emit_state()
                self.show_overlay("menu")
        elif action == "open_tools":
            if self._overlay_mode in ("tools", "cookies"):
                self.dismiss_overlay()
            elif self._was_just_dismissed("tools", "cookies"):
                self._last_dismissed_mode = None
            else:
                self.show_overlay("tools", anchor=msg.get("anchor"))
        elif action == "open_proxy":
            if self._overlay_mode == "proxy":
                self.dismiss_overlay()
            elif self._was_just_dismissed("proxy"):
                self._last_dismissed_mode = None
            else:
                self.show_overlay("proxy", anchor=msg.get("anchor"))
        elif action == "open_downloads":
            if self._overlay_mode == "downloads":
                if self.get_download_state()["activeCount"] == 0:
                    self._dl_recent = False
                    self.emit_state()
                self.show_overlay("menu")
            elif self._was_just_dismissed("downloads"):
                self._last_dismissed_mode = None
            else:
                self.show_overlay("downloads")
        elif action == "open_tab_context":
            tid = str(msg.get("tabId", ""))
            t = self.get_tab(tid)
            if t:
                self.show_overlay(
                    "tab_context",
                    data={"tab": t.to_state_dict(), "canReopen": len(self.closed_tabs) > 0},
                    anchor={"x": msg.get("x", 80)},
                )
        elif action == "omnibox_query":
            q = str(msg.get("query", ""))
            anchor = msg.get("anchor") or {}
            if not q.strip():
                if self._overlay_mode == "omnibox":
                    self.dismiss_overlay()
            else:
                if self._overlay_mode != "omnibox":
                    self.show_overlay("omnibox", data={"query": q}, anchor=anchor)
                else:
                    self._post_to_overlay({"type": "omnibox_query", "query": q})
        elif action == "omnibox_key":
            if self._overlay_mode == "omnibox":
                self._post_to_overlay({"type": "omnibox_key", "key": msg.get("key", "")})
        elif action == "omnibox_close":
            if self._overlay_mode == "omnibox":
                self.dismiss_overlay()
        elif action == "zoom_reset":
            if self.active_tab:
                self.active_tab.zoom_reset()

    def _on_overlay_message(self, sender: Any, args: Any) -> None:
        try:
            msg = json.loads(args.WebMessageAsJson)
        except Exception:
            return
        action = msg.get("action")
        if action == "resize":
            self.resize_overlay_height(int(msg.get("height", 200)))
        elif action == "dismiss":
            self.dismiss_overlay()
        elif action == "omnibox_preview":
            self._post_to_chrome({"type": "omnibox_preview", "text": str(msg.get("text") or "")})
        elif action == "navigate":
            url = str(msg.get("url", "")).strip()
            self.dismiss_overlay()
            if self.active_tab and url:
                self.active_tab.navigate(normalize_input_to_url(url, self.settings.get("search_engine", "google")))
                if self.active_tab.webview:
                    self.active_tab.webview.Focus()
        elif action == "menu_cmd":
            cmd = str(msg.get("cmd", ""))
            self._execute_menu_cmd(cmd, msg)
        elif action == "tab_cmd":
            self._execute_tab_cmd(str(msg.get("cmd", "")), str(msg.get("tabId", "")))
        elif action == "proxy_cmd":
            self._execute_proxy_cmd(str(msg.get("cmd", "")), msg)
        elif action == "tools_cmd":
            self._execute_tools_cmd(str(msg.get("cmd", "")), msg)
        elif action == "page_ctx_cmd":
            execute_page_context_cmd(self, str(msg.get("cmd", "")), msg)
        elif action == "download_cmd":
            self.handle_download_action(msg)
            self._refresh_downloads_overlay()
        elif action == "switch_to_menu":
            if self.get_download_state()["activeCount"] == 0:
                self._dl_recent = False
                self.emit_state()
            self.show_overlay("menu")
        elif action == "find":
            q = str(msg.get("query", ""))
            backwards = bool(msg.get("backwards", False))
            if self.active_tab:
                self.active_tab.find_in_page(
                    q,
                    backwards=backwards,
                    callback=lambda res: self._post_to_overlay({"type": "find_result", **res}),
                )

    def _execute_menu_cmd(self, cmd: str, msg: dict[str, Any]) -> None:
        keep_open = cmd in ("zoom_in", "zoom_out", "zoom_reset")
        if not keep_open:
            self.dismiss_overlay()

        if cmd == "new_tab":
            self.create_tab("lumen://newtab", activate=True)
        elif cmd == "new_private_tab":
            self.create_tab("lumen://newtab", private=True, activate=True)
        elif cmd == "history":
            self.open_or_focus_internal("history")
        elif cmd == "downloads":
            self.open_or_focus_internal("downloads")
        elif cmd == "bookmarks":
            self.open_or_focus_internal("bookmarks")
        elif cmd == "settings":
            self.open_or_focus_internal("settings")
        elif cmd == "find":
            self.show_overlay("find")
        elif cmd == "print":
            if self.active_tab:
                self.active_tab.print_page()
        elif cmd == "devtools":
            if self.active_tab:
                self.active_tab.open_devtools()
        elif cmd == "zoom_in" and self.active_tab:
            self.active_tab.zoom_in()
            self._post_to_overlay({"type": "zoom_update", "zoom": round(self.active_tab.zoom_factor * 100)})
        elif cmd == "zoom_out" and self.active_tab:
            self.active_tab.zoom_out()
            self._post_to_overlay({"type": "zoom_update", "zoom": round(self.active_tab.zoom_factor * 100)})
        elif cmd == "zoom_reset" and self.active_tab:
            self.active_tab.zoom_reset()
            self._post_to_overlay({"type": "zoom_update", "zoom": 100})
        elif cmd == "switch_theme":
            order = ("fluent", "macos", "oneui")
            cur = self.settings.get("theme", "fluent")
            nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "fluent"
            self.apply_updated_settings(self.storage.update_settings({"theme": nxt}))
        elif cmd == "switch_color_mode":
            nxt = "light" if self.settings.get("color_mode") == "dark" else "dark"
            self.apply_updated_settings(self.storage.update_settings({"color_mode": nxt}))
        elif cmd == "toggle_adaptive":
            nxt = not bool(self.settings.get("adaptive_theme", True))
            self.apply_updated_settings(self.storage.update_settings({"adaptive_theme": nxt}))
        elif cmd == "toggle_auto_dark":
            nxt = not bool(self.settings.get("auto_dark_sites", True))
            self.apply_updated_settings(self.storage.update_settings({"auto_dark_sites": nxt}))
        elif cmd == "toggle_adaptive_font":
            nxt = not bool(self.settings.get("adaptive_font", False))
            self.apply_updated_settings(self.storage.update_settings({"adaptive_font": nxt}))
        elif cmd == "toggle_adblock":
            nxt = not bool(self.settings.get("adblock_enabled", False))
            self.apply_updated_settings(self.storage.update_settings({"adblock_enabled": nxt}))
        elif cmd == "toggle_sponsorblock":
            nxt = not bool(self.settings.get("sponsorblock_enabled", True))
            self.apply_updated_settings(self.storage.update_settings({"sponsorblock_enabled": nxt}))
        elif cmd == "toggle_proxy":
            nxt = not bool(self.settings.get("proxy_enabled", False))
            self.apply_updated_settings(self.storage.update_settings({"proxy_enabled": nxt}))
        elif cmd == "proxy_settings":
            self.open_or_focus_internal("settings?section=proxy")
        elif cmd == "free_memory":
            self.free_memory_now()

    def _execute_tools_cmd(self, cmd: str, msg: dict[str, Any]) -> None:
        if cmd in ("toggle_adaptive", "toggle_auto_dark", "toggle_adaptive_font", "toggle_adblock", "toggle_sponsorblock", "toggle_proxy"):
            key_map = {
                "toggle_adaptive": ("adaptive_theme", True),
                "toggle_auto_dark": ("auto_dark_sites", True),
                "toggle_adaptive_font": ("adaptive_font", False),
                "toggle_adblock": ("adblock_enabled", False),
                "toggle_sponsorblock": ("sponsorblock_enabled", True),
                "toggle_proxy": ("proxy_enabled", False),
            }
            k, default = key_map[cmd]
            nxt = not bool(self.settings.get(k, default))
            self.apply_updated_settings(self.storage.update_settings({k: nxt}))
            t = self.active_tab
            self._post_to_overlay(
                {
                    "type": "tools_update",
                    "adaptiveTheme": self.get_active_adaptive_theme(),
                    "url": t.url if t else "",
                    "internal": t.is_internal() if t else True,
                    "adaptive": bool(self.settings.get("adaptive_theme", True)),
                    "autoDark": bool(self.settings.get("auto_dark_sites", True)),
                    "adaptiveFont": bool(self.settings.get("adaptive_font", False)),
                    "adblock": bool(self.settings.get("adblock_enabled", False)),
                    "sponsorblock": bool(self.settings.get("sponsorblock_enabled", True)),
                    "proxy": self.get_proxy_state(),
                    "telemetry": self.get_telemetry(),
                }
            )
        elif cmd == "extract_cookies":
            self.open_cookie_extractor()
        elif cmd == "copy_cookies_json":
            self.copy_active_cookies("json")
        elif cmd == "copy_cookies_netscape":
            self.copy_active_cookies("netscape")
        elif cmd == "clear_site_cookies":
            self.clear_active_site_cookies()
        elif cmd == "unlock_copy":
            self.dismiss_overlay()
            if self.active_tab and self.active_tab.core is not None:
                try:
                    self.active_tab.core.ExecuteScriptAsync(UNLOCK_COPY_JS)
                except Exception:
                    pass
        elif cmd == "pip":
            self.dismiss_overlay()
            if self.active_tab and self.active_tab.core is not None:
                try:
                    self.active_tab.core.ExecuteScriptAsync(PIP_TOGGLE_JS)
                except Exception:
                    pass
        elif cmd == "toggle_bypass_host":
            self._execute_proxy_cmd("toggle_bypass_host", msg)
            self._execute_tools_cmd("_refresh", {})
        elif cmd == "free_memory":
            self.free_memory_now()
            self._execute_tools_cmd("_refresh", {})
        elif cmd == "_refresh":
            t = self.active_tab
            self._post_to_overlay(
                {
                    "type": "tools_update",
                    "adaptiveTheme": self.get_active_adaptive_theme(),
                    "url": t.url if t else "",
                    "internal": t.is_internal() if t else True,
                    "adaptive": bool(self.settings.get("adaptive_theme", True)),
                    "autoDark": bool(self.settings.get("auto_dark_sites", True)),
                    "adaptiveFont": bool(self.settings.get("adaptive_font", False)),
                    "adblock": bool(self.settings.get("adblock_enabled", False)),
                    "sponsorblock": bool(self.settings.get("sponsorblock_enabled", True)),
                    "proxy": self.get_proxy_state(),
                    "telemetry": self.get_telemetry(),
                }
            )
        elif cmd in ("find", "print", "devtools", "proxy_settings"):
            self._execute_menu_cmd(cmd, msg)

    def _collect_active_cookies(self, callback: Any) -> None:
        t = self.active_tab
        if t is None or t.core is None or t.is_internal():
            callback([], "")
            return
        url = t.url
        try:
            task = t.core.CookieManager.GetCookiesAsync(url)

            def _done(res_task: Any) -> None:
                items: list[dict[str, Any]] = []
                try:
                    cookie_list = res_task.Result
                    for c in cookie_list:
                        exp = 0
                        try:
                            dt = c.Expires
                            if dt is not None and dt.Year > 1970:
                                epoch = dt.ToUniversalTime()
                                import datetime
                                exp = int(
                                    datetime.datetime(
                                        epoch.Year, epoch.Month, epoch.Day,
                                        epoch.Hour, epoch.Minute, epoch.Second,
                                        tzinfo=datetime.timezone.utc,
                                    ).timestamp()
                                )
                        except Exception:
                            exp = 0
                        items.append(
                            {
                                "name": str(c.Name or ""),
                                "value": str(c.Value or ""),
                                "domain": str(c.Domain or ""),
                                "path": str(c.Path or "/"),
                                "httpOnly": bool(c.IsHttpOnly),
                                "secure": bool(c.IsSecure),
                                "session": bool(c.IsSession),
                                "expires": exp,
                            }
                        )
                except Exception:
                    logger.exception("GetCookiesAsync failed")
                callback(items, url)

            task.ContinueWith(
                Action[Any](_done),
                TaskScheduler.FromCurrentSynchronizationContext(),
            )
        except Exception:
            callback([], url)

    def open_cookie_extractor(self) -> None:
        def _show(items: list[dict[str, Any]], url: str) -> None:
            self.show_overlay(
                "cookies",
                data={
                    "url": url,
                    "host": extract_host(url),
                    "cookies": items,
                },
            )

        self._collect_active_cookies(_show)

    def copy_active_cookies(self, fmt: str = "json") -> None:
        def _copy(items: list[dict[str, Any]], url: str) -> None:
            text = format_cookies_netscape(items) if fmt == "netscape" else format_cookies_json(items)
            try:
                WinForms.Clipboard.SetText(text)
            except Exception:
                logger.exception("Clipboard SetText failed")
            if self._overlay_mode == "cookies":
                self._post_to_overlay({"type": "cookies_copied", "fmt": fmt, "count": len(items)})

        self._collect_active_cookies(_copy)

    def clear_active_site_cookies(self) -> None:
        t = self.active_tab
        if t is None or t.core is None or t.is_internal():
            return
        try:
            task = t.core.CookieManager.GetCookiesAsync(t.url)

            def _del(res_task: Any) -> None:
                try:
                    for c in list(res_task.Result):
                        t.core.CookieManager.DeleteCookie(c)
                except Exception:
                    pass
                if self._overlay_mode == "cookies":
                    self.open_cookie_extractor()

            task.ContinueWith(
                Action[Any](_del),
                TaskScheduler.FromCurrentSynchronizationContext(),
            )
        except Exception:
            pass
    def _execute_proxy_cmd(self, cmd: str, msg: dict[str, Any]) -> None:
        if cmd == "toggle_enabled":
            nxt = not bool(self.settings.get("proxy_enabled", False))
            self.apply_updated_settings(self.storage.update_settings({"proxy_enabled": nxt}))
            self._post_to_overlay({"type": "proxy_update", **self.get_proxy_state()})
        elif cmd == "toggle_bypass_host":
            host = extract_host(str(msg.get("host", "")))
            if not host and self.active_tab and not self.active_tab.is_internal():
                host = extract_host(self.active_tab.url)
            if host:
                bl = str(self.settings.get("proxy_blacklist", "") or "")
                currently = self.proxy_router.is_host_bypassed(host)
                new_bl = remove_host_from_blacklist(bl, host) if currently else add_host_to_blacklist(bl, host)
                self.apply_updated_settings(self.storage.update_settings({"proxy_blacklist": new_bl}))
                self._post_to_overlay({"type": "proxy_update", **self.get_proxy_state()})
                if self.active_tab and not self.active_tab.is_internal():
                    self.active_tab.reload()
        elif cmd == "open_settings":
            self.dismiss_overlay()
            self.open_or_focus_internal("settings?section=proxy")
    def _execute_tab_cmd(self, cmd: str, tab_id: str) -> None:
        self.dismiss_overlay()
        t = self.get_tab(tab_id)
        if cmd == "reopen_closed":
            self.reopen_closed_tab()
            return
        if t is None:
            return
        if cmd == "reload":
            t.reload()
        elif cmd == "duplicate":
            self.duplicate_tab(tab_id)
        elif cmd == "pin":
            self.toggle_pin_tab(tab_id)
        elif cmd == "mute":
            t.toggle_mute()
        elif cmd == "sleep":
            if self.active_tab is not t:
                t.suspend()
        elif cmd == "close":
            self.close_tab(tab_id, force=True)
        elif cmd == "close_others":
            self.close_other_tabs(tab_id)
        elif cmd == "close_right":
            self.close_tabs_to_right(tab_id)

    # ---- HTTP Server Actions (from internal pages) ----

    def _on_http_action(self, action: str, payload: dict[str, Any]) -> Any:
        if action == "settings_updated":
            self.ui_invoke(lambda: self.apply_updated_settings(payload))
            self._schedule_sync_push()
            return True
        if action == "bookmarks_changed":
            self.ui_invoke(self.emit_state)
            self._schedule_sync_push()
            return True
        if action == "apply_imported_cookies":
            cookies = payload.get("cookies") or []
            if isinstance(cookies, list) and cookies:
                self.ui_invoke(lambda: self.apply_imported_cookies(cookies))
            return True
        if action == "apply_extension_bundle":
            self.ui_invoke(lambda: self.apply_extension_bundle(payload))
            return True
        if action == "download_action":
            self.ui_invoke(lambda: self.handle_download_action(payload))
            return True
        if action == "navigate":
            url = str(payload.get("url", "")).strip()
            new_tab = bool(payload.get("new_tab", False))
            if url:
                def _go() -> None:
                    norm = normalize_input_to_url(url, self.settings.get("search_engine", "google"))
                    if new_tab or self.active_tab is None:
                        self.create_tab(norm, activate=True)
                    else:
                        self.active_tab.navigate(norm)
                self.ui_invoke(_go)
            return True
        if action == "open_internal":
            page = str(payload.get("page", "newtab"))
            self.ui_invoke(lambda: self.open_or_focus_internal(page))
            return True
        if action == "free_memory":
            self.ui_invoke(self.free_memory_now)
            return True
        if action == "clear_browsing_data":
            self.ui_invoke(lambda: self.clear_browsing_data(payload))
            return True
        if action == "clear_page_cache":
            self.page_cache.clear()
            return True
        if action == "mods_changed":
            self.ui_invoke(self.apply_mods_live)
            return True
        return None

    def apply_mods_live(self) -> None:
        """Push active UI/page mods immediately to chrome, overlays, internal pages, and active tabs."""
        self.emit_state()
        for t in self.tabs:
            if t.core is not None and not t._disposed:
                if t.is_internal():
                    t.notify_internal_theme()
                else:
                    t.apply_page_mods()
    def apply_updated_settings(self, updated: dict[str, Any]) -> None:
        self.settings = updated
        self.proxy_router.update_config(updated)
        self._apply_theme_colors()
        adaptive_on = bool(self.settings.get("adaptive_theme", True))
        font_on = bool(self.settings.get("adaptive_font", False))
        for t in self.tabs:
            t.sync_adblock_filter()
            if not adaptive_on and not font_on:
                t.site_theme = None
            if t.core is not None and not t.is_internal():
                t.apply_auto_dark(resample_after=(t is self.active_tab))
                t.apply_sponsorblock()
        if (adaptive_on or font_on) and self.active_tab and not self.active_tab.is_internal():
            self.active_tab.sample_site_theme(schedule_spa_retry=False)
        else:
            self.apply_active_site_theme()
        self.emit_state()

    def clear_browsing_data(self, opts: dict[str, Any]) -> None:
        if opts.get("history", True):
            self.storage.clear_history()
        if opts.get("downloads", False):
            self.storage.clear_downloads()

        # Clear Chromium WebView2 cache / cookies via CoreWebView2Profile
        target_core = None
        for t in self.tabs:
            if t.core is not None and not t.private:
                target_core = t.core
                break
        if target_core is not None:
            try:
                kinds = WVCore.CoreWebView2BrowsingDataKinds.DiskCache
                if opts.get("cookies", False):
                    kinds = kinds | WVCore.CoreWebView2BrowsingDataKinds.Cookies | WVCore.CoreWebView2BrowsingDataKinds.LocalStorage
                if opts.get("history", True):
                    kinds = kinds | WVCore.CoreWebView2BrowsingDataKinds.BrowsingHistory
                target_core.Profile.ClearBrowsingDataAsync(kinds)
            except Exception:
                logger.exception("ClearBrowsingDataAsync failed")

    # ---- Imported Cookies, Page Toasts & Cloud Sync ----

    def apply_imported_cookies(self, cookies: list[dict[str, Any]]) -> int:
        if not cookies:
            return 0
        target_core = None
        if self.active_tab and self.active_tab.core is not None and not self.active_tab.private:
            target_core = self.active_tab.core
        else:
            for t in self.tabs:
                if t.core is not None and not t.private:
                    target_core = t.core
                    break
        if target_core is None:
            self._pending_import_cookies.extend(cookies)
            return 0
        return inject_cookies_into_webview(target_core, cookies)

    def flush_pending_cookies(self, core: Any) -> None:
        if not self._pending_import_cookies or core is None:
            return
        batch = list(self._pending_import_cookies)
        self._pending_import_cookies.clear()
        inject_cookies_into_webview(core, batch)

    def _on_extension_bundle(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Called from ExtensionBridgeServer HTTP thread; marshals cookie/tab import onto UI thread."""
        import threading

        done = threading.Event()
        holder: dict[str, Any] = {"cookies_applied": 0, "tabs_opened": 0}

        def _apply() -> None:
            try:
                res = self.apply_extension_bundle(payload)
                holder.update(res)
            finally:
                done.set()

        self.ui_invoke(_apply)
        done.wait(timeout=15.0)
        return holder

    def apply_extension_bundle(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Inject transferred cookies, optionally open Chrome tabs lazily, sync, and toast on UI thread."""
        cookies = payload.get("cookies") or []
        cookies_applied = self.apply_imported_cookies(cookies) if isinstance(cookies, list) and cookies else 0

        tabs = payload.get("tabs") or []
        tabs_opened = 0
        if isinstance(tabs, list) and tabs:
            existing_urls = {t.url for t in self.tabs}
            active_created: BrowserTab | None = None
            for item in tabs:
                if not isinstance(item, dict):
                    continue
                url = str(item.get("url") or "").strip()
                if not url.startswith(("http://", "https://")) or url in existing_urls:
                    continue
                is_act = bool(item.get("active", False)) and active_created is None
                t = self.create_tab(
                    url=url,
                    title=str(item.get("title") or ""),
                    favicon=str(item.get("favicon") or ""),
                    pinned=bool(item.get("pinned", False)),
                    activate=False,
                    lazy=True,
                )
                existing_urls.add(url)
                tabs_opened += 1
                if is_act:
                    active_created = t
            if active_created is not None:
                self.activate_tab(active_created.id)

        self.emit_state()
        self._schedule_sync_push()

        parts: list[str] = []
        if cookies_applied:
            parts.append(f"куки: {cookies_applied}")
        bm_cnt = int(payload.get("bookmarks_imported") or 0)
        if bm_cnt:
            parts.append(f"закладок: {bm_cnt}")
        if tabs_opened:
            parts.append(f"вкладок: {tabs_opened}")
        if parts:
            self.show_page_toast("Перенесено из Chrome — " + ", ".join(parts), duration_ms=4200)
        return {"cookies_applied": cookies_applied, "tabs_opened": tabs_opened}

    def show_page_toast(self, text: str, duration_ms: int = 3200) -> None:
        if not text:
            return
        self.update_status_bar_text(text)
        t = self.active_tab
        if t is None or t.core is None or t._disposed:
            return
        js = f"""
        (() => {{
          try {{
            let el = document.getElementById('lumen-page-toast');
            if (!el) {{
              el = document.createElement('div');
              el.id = 'lumen-page-toast';
              el.style.cssText = 'position:fixed;left:14px;bottom:14px;z-index:2147483647;max-width:440px;padding:8px 12px;border-radius:8px;background:rgba(24,24,27,0.94);color:#f4f4f5;border:1px solid rgba(255,255,255,0.14);font:500 12.5px/1.35 "Segoe UI",Inter,sans-serif;pointer-events:none;transition:opacity 150ms ease;';
              (document.body || document.documentElement).appendChild(el);
            }}
            el.textContent = {json.dumps(text)};
            el.style.opacity = '1';
            clearTimeout(window.__lumenToastTimer);
            window.__lumenToastTimer = setTimeout(() => {{
              if (el) el.style.opacity = '0';
            }}, {int(duration_ms)});
          }} catch (e) {{}}
        }})()
        """
        try:
            t.core.ExecuteScriptAsync(js)
        except Exception:
            pass

    def _startup_sync_pull(self) -> None:
        if not (self.settings.get("sync_user") and self.settings.get("sync_token")):
            return
        import threading

        def _worker() -> None:
            proxy_url = self.server._get_sync_proxy_url()
            res = sync_pull_and_merge(self.storage, local_proxy_url=proxy_url)
            if res.get("ok") and res.get("settings"):
                self.ui_invoke(lambda: self.apply_updated_settings(res["settings"]))

        threading.Thread(target=_worker, name="LumenStartupSync", daemon=True).start()

    def _schedule_sync_push(self) -> None:
        if self._closing or not (self.settings.get("sync_user") and self.settings.get("sync_token")):
            return
        import threading

        if self._sync_timer is not None:
            try:
                self._sync_timer.cancel()
            except Exception:
                pass

        def _push() -> None:
            if self._closing:
                return
            proxy_url = self.server._get_sync_proxy_url()
            sync_push(self.storage, local_proxy_url=proxy_url)

        self._sync_timer = threading.Timer(2.5, _push)
        self._sync_timer.daemon = True
        self._sync_timer.start()

    # ---- Memory Saver & Telemetry ----
    def register_webview_pid(self, pid: int) -> None:
        if pid > 0:
            self.webview_pids.add(pid)

    def get_telemetry(self) -> dict[str, Any]:
        mem = get_browser_memory_mb(list(self.webview_pids))
        total = len(self.tabs)
        sleeping = sum(1 for t in self.tabs if t.is_sleeping)
        discarded = sum(1 for t in self.tabs if t.is_discarded)
        live = total - discarded
        return {
            **mem,
            "tabs_total": total,
            "tabs_live": live,
            "tabs_sleeping": sleeping,
            "tabs_discarded": discarded,
        }

    def free_memory_now(self) -> int:
        res = run_memory_saver_pass(self, force_deep=True)
        return int(res.get("discarded", 0)) + int(res.get("slept", 0))

    def _on_memory_saver_tick(self, sender: Any, e: Any) -> None:
        if self._closing:
            return
        run_memory_saver_pass(self, force_deep=False)
    # ---- Keyboard Shortcuts ----

    def _on_chrome_keydown(self, sender: Any, e: Any) -> None:
        if self.handle_winforms_keydown(e):
            e.Handled = True
            e.SuppressKeyPress = True

    def _on_overlay_keydown(self, sender: Any, e: Any) -> None:
        if e.KeyCode == WinForms.Keys.Escape:
            self.dismiss_overlay()
            e.Handled = True
            e.SuppressKeyPress = True
            return
        if self.handle_winforms_keydown(e):
            e.Handled = True
            e.SuppressKeyPress = True

    def handle_winforms_keydown(self, e: Any) -> bool:
        Keys = WinForms.Keys
        ctrl = bool(e.Control)
        shift = bool(e.Shift)
        alt = bool(e.Alt)
        code = e.KeyCode

        if code == Keys.Escape:
            if self._overlay_mode:
                self.dismiss_overlay()
                return True
            if self.is_fullscreen:
                self.set_html_fullscreen(False)
                return True
            if self.active_tab and self.active_tab.is_loading:
                self.active_tab.stop()
                return True
            return False

        if code == Keys.F5:
            if self.active_tab:
                self.active_tab.reload(hard=ctrl or shift)
            return True
        if code == Keys.F11:
            self.set_html_fullscreen(not self.is_fullscreen)
            return True
        if code == Keys.F12:
            if self.active_tab:
                self.active_tab.open_devtools()
            return True

        if alt and not ctrl:
            if code == Keys.Left and self.active_tab:
                self.active_tab.go_back()
                return True
            if code == Keys.Right and self.active_tab:
                self.active_tab.go_forward()
                return True
            if code == Keys.D:
                self.focus_url_bar()
                return True

        if ctrl and not alt:
            if code == Keys.T and not shift:
                self.create_tab("lumen://newtab", activate=True)
                return True
            if code == Keys.T and shift:
                self.reopen_closed_tab()
                return True
            if code == Keys.N and shift:
                self.create_tab("lumen://newtab", private=True, activate=True)
                return True
            if code == Keys.W:
                if self.active_tab:
                    self.close_tab(self.active_tab.id)
                return True
            if code == Keys.L:
                self.focus_url_bar()
                return True
            if code == Keys.R:
                if self.active_tab:
                    self.active_tab.reload(hard=shift)
                return True
            if code == Keys.F:
                self.show_overlay("find")
                return True
            if code == Keys.D:
                if self.active_tab and not self.active_tab.is_internal():
                    self.storage.toggle_bookmark(
                        self.active_tab.url, self.active_tab.title, self.active_tab.favicon
                    )
                    self.emit_state()
                    self._schedule_sync_push()
                return True
            if code == Keys.H:
                self.open_or_focus_internal("history")
                return True
            if code == Keys.J:
                self.open_or_focus_internal("downloads")
                return True
            if code == Keys.B:
                self.open_or_focus_internal("bookmarks")
                return True
            if code == Keys.Oemcomma:
                self.open_or_focus_internal("settings")
                return True
            if code == Keys.P:
                if self.active_tab:
                    self.active_tab.print_page()
                return True
            if code == Keys.I and shift:
                if self.active_tab:
                    self.active_tab.open_devtools()
                return True
            if code == Keys.Tab:
                self.cycle_tab(-1 if shift else 1)
                return True
            if code in (Keys.Oemplus, Keys.Add):
                if self.active_tab:
                    self.active_tab.zoom_in()
                return True
            if code in (Keys.OemMinus, Keys.Subtract):
                if self.active_tab:
                    self.active_tab.zoom_out()
                return True
            if code in (Keys.D0, Keys.NumPad0):
                if self.active_tab:
                    self.active_tab.zoom_reset()
                return True

            # Ctrl+1..9 tab switching
            num_map = {
                Keys.D1: 0, Keys.D2: 1, Keys.D3: 2, Keys.D4: 3, Keys.D5: 4,
                Keys.D6: 5, Keys.D7: 6, Keys.D8: 7, Keys.D9: -1,
            }
            if code in num_map and self.tabs:
                idx = num_map[code]
                target = self.tabs[-1] if idx == -1 else (self.tabs[idx] if idx < len(self.tabs) else None)
                if target:
                    self.activate_tab(target.id)
                return True

        return False

    def focus_url_bar(self) -> None:
        self.dismiss_overlay()
        try:
            self.chrome_webview.Focus()
        except Exception:
            pass
        self._post_to_chrome({"type": "focus_url"})

    # ---- Window State Events ----

    def toggle_maximize(self) -> None:
        if self.is_fullscreen:
            self.set_html_fullscreen(False)
            return
        if self.form.WindowState == WinForms.FormWindowState.Maximized:
            self.form.WindowState = WinForms.FormWindowState.Normal
        else:
            self.form.WindowState = WinForms.FormWindowState.Maximized
        self._apply_form_padding()
        self.emit_state()

    def set_html_fullscreen(self, enabled: bool) -> None:
        if enabled == self.is_fullscreen:
            return
        self.dismiss_overlay()
        self.is_fullscreen = enabled
        if enabled:
            self._pre_fs_state = self.form.WindowState
            self._pre_fs_bounds = self.form.Bounds
            self.chrome_panel.Visible = False
            self.form.Padding = WinForms.Padding(0)
            self.form.WindowState = WinForms.FormWindowState.Normal
            scr = WinForms.Screen.FromControl(self.form)
            self.form.Bounds = scr.Bounds
            self.form.TopMost = True
            self.form.TopMost = False
        else:
            hwnd = int(self.form.Handle.ToInt64())
            enable_resizable_frameless_style(hwnd)
            dark = self.settings.get("color_mode", "dark") == "dark"
            try:
                apply_dwm_styling(hwnd, dark=dark, rounded=True)
            except Exception:
                pass
            self.chrome_panel.Visible = True
            self.chrome_panel.Height = self._scaled_bar_height()
            if self._pre_fs_state == WinForms.FormWindowState.Maximized:
                self.form.WindowState = WinForms.FormWindowState.Maximized
            else:
                self.form.WindowState = WinForms.FormWindowState.Normal
                if self._pre_fs_bounds is not None:
                    self.form.Bounds = self._pre_fs_bounds
            self._apply_form_padding()
        self.emit_state()
    def update_status_bar_text(self, text: str) -> None:
        self._last_status_text = text
    def _on_form_activated(self, sender: Any, e: Any) -> None:
        self._window_active = True
        self.emit_state()

    def _on_form_deactivated(self, sender: Any, e: Any) -> None:
        # Don't dim traffic lights when focus moved to our own overlay popup
        if self.overlay_form.Visible:
            try:
                ov_hwnd = int(self.overlay_form.Handle.ToInt64()) if self.overlay_form.IsHandleCreated else 0
                if self.overlay_form.ContainsFocus or (ov_hwnd and is_foreground_in_hwnds(ov_hwnd)):
                    return
            except Exception:
                if self.overlay_form.ContainsFocus:
                    return
        self._window_active = False
        self.emit_state()

    def _on_form_resize(self, sender: Any, e: Any) -> None:
        self._apply_form_padding()
        if not self.is_fullscreen:
            self.chrome_panel.Height = self._scaled_bar_height()
        self.dismiss_overlay(keep_find=True)
        if self._overlay_mode == "find" and self.overlay_form.Visible:
            self.show_overlay("find")
        self.emit_state()

    def _on_form_move(self, sender: Any, e: Any) -> None:
        self.dismiss_overlay(keep_find=True)
        if self._overlay_mode == "find" and self.overlay_form.Visible:
            self.show_overlay("find")

    def _on_form_closing(self, sender: Any, e: Any) -> None:
        self._closing = True
        try:
            self._mem_timer.Stop()
            self._emit_timer.Stop()
        except Exception:
            pass

        # Persist open non-private tabs for next launch
        try:
            save_tabs = [
                {"url": t.url, "title": t.title, "favicon": t.favicon, "pinned": t.pinned}
                for t in self.tabs
                if not t.private
            ]
            active_idx = 0
            if self.active_tab and not self.active_tab.private:
                for i, t in enumerate([x for x in self.tabs if not x.private]):
                    if t.id == self.active_tab.id:
                        active_idx = i
                        break
            if save_tabs:
                self.storage.save_session(save_tabs, active_idx)

            bounds = self.form.RestoreBounds if self.form.WindowState != WinForms.FormWindowState.Normal else self.form.Bounds
            self.storage.save_window_bounds(
                {
                    "x": int(bounds.X),
                    "y": int(bounds.Y),
                    "width": int(bounds.Width),
                    "height": int(bounds.Height),
                    "maximized": self.form.WindowState == WinForms.FormWindowState.Maximized,
                }
            )
        except Exception:
            logger.exception("Failed saving session on exit")

        for t in list(self.tabs):
            t.dispose()
        self.tabs.clear()

        try:
            self.overlay_webview.Dispose()
            self.overlay_form.Dispose()
        except Exception:
            pass
        try:
            self.chrome_webview.Dispose()
        except Exception:
            pass
        self.page_cache.flush(force=True)
        self.extension_bridge.stop()
        self.server.stop()
        self.proxy_router.stop()
        self.storage.close()