"""Main Lumen Browser window shell (WinForms + shared WebView2 environment + single-row chrome)."""

from __future__ import annotations

import json
import logging
import os
from typing import TYPE_CHECKING, Any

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
from System import Action
from System.Drawing import Color, Icon, Point, Size
from System.Threading.Tasks import Task, TaskScheduler
import Microsoft.Web.WebView2.Core as WVCore
from Microsoft.Web.WebView2.WinForms import WebView2

from .chrome_import import inject_cookies_into_webview
from .memory_control import (
    TabSnapshotPresenter,
    get_low_ram_chromium_args,
    run_memory_saver_pass,
)
from .paths import get_webview_userdata_dir, resource_path
from .proxy import ProxyRuleSet, extract_host
from .shell.commands import (
    handle_chrome_message,
    handle_http_action,
    handle_overlay_message,
)
from .shell.overlays import OverlayController
from .shell.shortcuts import handle_winforms_keydown, on_chrome_keydown
from .system.app_icon import apply_icon_to_form, resolve_active_icon_paths
from .tab import BrowserTab
from .win32_window import (
    apply_dwm_styling,
    enable_resizable_frameless_style,
    install_frameless_wndproc,
    is_foreground_in_hwnds,
)

if TYPE_CHECKING:
    from .shell.window_manager import WindowManager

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
        try:
            ico_path, _ = resolve_active_icon_paths(getattr(app, "settings", None))
            if ico_path.is_file():
                self.Icon = Icon(str(ico_path))
        except Exception:
            icon_file = resource_path("assets", "icon.ico")
            if os.path.isfile(icon_file):
                try:
                    self.Icon = Icon(icon_file)
                except Exception:
                    pass


class BrowserApp:
    """Single browser window backed by a shared WindowManager (supports multi-window & tab tear-off)."""

    def __init__(
        self,
        window_manager: "WindowManager | None" = None,
        initial_urls: list[str] | None = None,
        initial_tab: BrowserTab | None = None,
        window_pos: tuple[int, int] | None = None,
        restore_session: bool = True,
        enable_single_instance: bool = True,
    ) -> None:
        if window_manager is None:
            from .shell.window_manager import WindowManager

            window_manager = WindowManager(enable_single_instance=enable_single_instance)
            self._is_primary_window = True
        else:
            self._is_primary_window = len(window_manager.windows) == 0

        self.window_manager = window_manager
        self.storage = window_manager.storage
        self.settings = window_manager.settings
        self.proxy_router = window_manager.proxy_router
        self.page_cache = window_manager.page_cache
        self.memory_control = window_manager.memory_control
        self.mod_manager = window_manager.mod_manager
        self.password_manager = window_manager.password_manager
        self.downloads_manager = window_manager.downloads_manager
        self.crash_recovery = window_manager.crash_recovery
        self.updater = window_manager.updater
        self.permissions_manager = window_manager.permissions_manager
        self.reading_list = window_manager.reading_list
        self.server = window_manager.server
        self.extension_bridge = window_manager.extension_bridge
        self.webview_pids = window_manager.webview_pids

        self._initial_urls = list(initial_urls or [])
        self._initial_tab = initial_tab
        self._window_pos = window_pos
        self._restore_session = restore_session

        self.tabs: list[BrowserTab] = []
        self.active_tab: BrowserTab | None = None
        self.closed_tabs: list[dict[str, Any]] = []
        self.active_downloads = self.downloads_manager.active

        self.is_fullscreen: bool = False
        self._pre_fs_state: Any = None
        self._pre_fs_bounds: Any = None
        self._window_active: bool = True

        self._chrome_ready: bool = False
        self._chrome_queue: list[dict[str, Any]] = []
        self._state_dirty: bool = False
        self._last_status_text: str = ""
        self._closing: bool = False
        self._pending_import_cookies: list[dict[str, Any]] = []
        self._last_dwm_dark: bool | None = None

        # Build main WinForms shell
        self.form = MainBrowserForm(self)
        self._restore_window_bounds()
        self._apply_form_padding()

        self.root_panel = WinForms.Panel()
        self.root_panel.Dock = WinForms.DockStyle.Fill
        self.form.Controls.Add(self.root_panel)

        self.content_panel = WinForms.Panel()
        self.content_panel.Dock = WinForms.DockStyle.Fill
        self.root_panel.Controls.Add(self.content_panel)

        self.chrome_panel = WinForms.Panel()
        self.chrome_panel.Dock = WinForms.DockStyle.Top
        self.chrome_panel.Height = self._scaled_bar_height()
        self.root_panel.Controls.Add(self.chrome_panel)

        self.chrome_webview = WebView2()
        self.chrome_webview.Dock = WinForms.DockStyle.Fill
        self.chrome_webview.CoreWebView2InitializationCompleted += self._on_chrome_ready
        self.chrome_webview.KeyDown += lambda s, e: on_chrome_keydown(self, s, e)
        self.chrome_panel.Controls.Add(self.chrome_webview)

        self.overlays = OverlayController(self)
        self.snapshot_presenter = TabSnapshotPresenter(self)

        self.form.Load += self._on_form_load
        self.form.Shown += self._on_form_shown
        self.form.Activated += self._on_form_activated
        self.form.Deactivate += self._on_form_deactivated
        self.form.Resize += self._on_form_resize
        self.form.Move += self._on_form_move
        self.form.FormClosing += self._on_form_closing

        self._mem_timer = WinForms.Timer()
        self._mem_timer.Interval = 15000
        self._mem_timer.Tick += self._on_memory_saver_tick

        self._emit_timer = WinForms.Timer()
        self._emit_timer.Interval = 16
        self._emit_timer.Tick += self._on_emit_timer_tick

        self.window_manager.register_window(self)
        self._apply_theme_colors()

    # ---- Compatibility properties for overlays & shared env ----

    @property
    def webview_env(self) -> Any:
        return self.window_manager.webview_env

    @webview_env.setter
    def webview_env(self, value: Any) -> None:
        self.window_manager.webview_env = value

    @property
    def overlay_form(self) -> Any:
        return self.overlays.form

    @property
    def overlay_webview(self) -> Any:
        return self.overlays.webview

    @property
    def _overlay_mode(self) -> str | None:
        return self.overlays.mode

    @property
    def _overlay_ready(self) -> bool:
        return self.overlays.ready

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
        try:
            self.chrome_webview.BackColor = chrome_bg
            self.chrome_webview.DefaultBackgroundColor = chrome_bg
        except Exception:
            pass
        dwm_changed = self._last_dwm_dark is not dark
        if dwm_changed:
            self._last_dwm_dark = dark
            try:
                if self.form.IsHandleCreated:
                    apply_dwm_styling(int(self.form.Handle.ToInt64()), dark=dark, rounded=True)
            except Exception:
                pass
        self.overlays.apply_surface(chrome_bg, dark=dark, dwm_changed=dwm_changed)
        self.emit_state()

    def _apply_theme_colors(self) -> None:
        self.content_panel.BackColor = self.get_surface_color()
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
        if self._window_pos is not None:
            saved = self.storage.load_window_bounds() or {}
            w = max(640, int(saved.get("width", 1200)))
            h = max(440, int(saved.get("height", 780)))
            self.form.Size = Size(w, h)
            self.form.StartPosition = WinForms.FormStartPosition.Manual
            self.form.Location = Point(int(self._window_pos[0]), int(self._window_pos[1]))
            return

        saved = self.storage.load_window_bounds()
        if saved:
            try:
                w = max(640, int(saved.get("width", 1280)))
                h = max(440, int(saved.get("height", 820)))
                x = int(saved.get("x", 80))
                y = int(saved.get("y", 60))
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
                if saved.get("maximized") and self._is_primary_window:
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
        self.window_manager.run_message_loop(self)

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
        self.apply_app_icon()
        if self.webview_env is not None:
            self._init_chrome_and_initial_tabs()
        else:
            self._init_shared_webview_env()

    def apply_app_icon(self) -> None:
        """Apply the selected built-in preset or custom .ico/.png icon live to this window & taskbar."""
        try:
            ico_path, _ = resolve_active_icon_paths(self.settings)
            apply_icon_to_form(self.form, ico_path)
        except Exception:
            logger.debug("apply_app_icon failed", exc_info=True)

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

        dark = self.settings.get("color_mode", "dark") == "dark"
        self.overlays.prewarm(self.webview_env, bg, dark=dark)

        # Case 1: Tear-off tab transferred from another window
        if self._initial_tab is not None:
            tab = self._initial_tab
            self._initial_tab = None
            tab.reattach_to_app(self)
            self.tabs.append(tab)
            self.activate_tab(tab.id)
            return

        # Case 2: Explicit startup URLs (external link / CLI argv / New Window)
        if self._initial_urls:
            for i, u in enumerate(self._initial_urls):
                self.create_tab(url=u, activate=(i == len(self._initial_urls) - 1), lazy=False)
            self._initial_urls.clear()
            if self._is_primary_window:
                self.window_manager.startup_sync_pull()
                self.window_manager.startup_update_check()
            return

        # Case 3: Primary window session restore or welcome/newtab
        restored = False
        if self._restore_session and self.settings.get("startup_mode", "restore") == "restore":
            sess = self.storage.load_session()
            if sess and sess.get("tabs"):
                saved_tabs = sess["tabs"]
                active_idx = max(0, min(len(saved_tabs) - 1, int(sess.get("active_index", 0))))
                for idx, st in enumerate(saved_tabs):
                    is_act = idx == active_idx
                    self.create_tab(
                        url=st.get("url") or "lumen://newtab",
                        title=st.get("title") or "",
                        favicon=st.get("favicon") or "",
                        pinned=bool(st.get("pinned", False)),
                        activate=is_act,
                        lazy=not is_act,
                    )
                restored = True

        if not restored:
            if (
                self._is_primary_window
                and not self.settings.get("onboarding_done", False)
                and not os.environ.get("LUMEN_SKIP_WELCOME")
            ):
                start_url = "lumen://welcome"
            elif self.settings.get("homepage_mode") == "google_web":
                start_url = "https://www.google.com"
            else:
                start_url = "lumen://newtab"
            self.create_tab(url=start_url, activate=True)

        if self._is_primary_window:
            self.window_manager.startup_sync_pull()
            self.window_manager.startup_update_check()

    def _on_chrome_ready(self, sender: Any, args: Any) -> None:
        if self._closing:
            return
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

    # ---- Messaging & State Push ----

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
        self.overlays.post(payload)

    def emit_state(self) -> None:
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
        return self.downloads_manager.get_summary_state()

    def _push_state_now(self) -> None:
        active_id = self.active_tab.id if self.active_tab else None
        dl_state = self.get_download_state()
        override = int(self.settings.get("bar_height_override") or 0)
        bar_css_h = max(28, min(52, override)) if override >= 28 else (36 if self.settings.get("theme") == "oneui" else 34)
        payload = {
            "type": "state",
            "theme": self.settings.get("theme", "fluent"),
            "colorMode": self.settings.get("color_mode", "dark"),
            "lang": self.settings.get("ui_lang", "ru"),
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
        bl_text = str(self.settings.get("proxy_blacklist", "") or "")
        active_whitelisted = (
            ProxyRuleSet(bl_text, bypass_local=False).is_bypassed(active_host)
            if active_host
            else False
        )
        host_val = str(self.settings.get("proxy_host", "") or "").strip()
        return {
            "enabled": bool(self.settings.get("proxy_enabled", False)),
            "type": str(self.settings.get("proxy_type", "socks5") or "socks5"),
            "host": host_val,
            "port": int(self.settings.get("proxy_port", 1080) or 1080),
            "configured": bool(host_val),
            "activeHost": active_host,
            "activeBypassed": active_bypassed,
            "activeWhitelisted": active_whitelisted,
        }

    # ---- Tab & Multi-Window Operations ----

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
            snap_path = self.memory_control.get_snapshot_for_restore(target) if newwin_args is None else None
            shown_snap = bool(snap_path and self.snapshot_presenter.show_for_tab(target, snap_path))
            if shown_snap:
                target.ensure_created(
                    visible=False,
                    wake_behind_snapshot=True,
                    newwin_args=newwin_args,
                    newwin_deferral=newwin_deferral,
                )
            else:
                self.snapshot_presenter.hide()
                target.ensure_created(visible=True, newwin_args=newwin_args, newwin_deferral=newwin_deferral)
        else:
            if not getattr(target, "_waking_behind_snapshot", False):
                self.snapshot_presenter.hide()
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

        self.crash_recovery.clear_tab(tab.id)
        self.memory_control.on_tab_closed(tab.id)
        if self.snapshot_presenter.active_tab_id == tab.id:
            self.snapshot_presenter.hide()
        was_active = self.active_tab is tab
        self.tabs.pop(idx)

        if not self.tabs:
            self.active_tab = None
            # If secondary window has no tabs left, close the window cleanly
            if len(self.window_manager.windows) > 1:
                tab.dispose()
                self.form.Close()
                return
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
        for tid in [t.id for t in self.tabs if t.id != keep_tab_id and not t.pinned]:
            self.close_tab(tid)

    def close_tabs_to_right(self, tab_id: str) -> None:
        idx = next((i for i, t in enumerate(self.tabs) if t.id == tab_id), -1)
        if idx < 0:
            return
        for tid in [t.id for t in self.tabs[idx + 1 :] if not t.pinned]:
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

    def detach_tab(self, tab_id: str, screen_x: int = 0, screen_y: int = 0) -> None:
        self.dismiss_overlay()
        self.window_manager.detach_tab_to_new_window(self, tab_id, screen_x, screen_y)

    def open_new_window(self, initial_urls: list[str] | None = None) -> "BrowserApp":
        self.dismiss_overlay()
        pos = (int(self.form.Left) + 32, int(self.form.Top) + 32)
        return self.window_manager.open_window(
            initial_urls=initial_urls or ["lumen://newtab"],
            position=pos,
            restore_session=False,
        )

    def toggle_pin_tab(self, tab_id: str) -> None:
        idx = next((i for i, t in enumerate(self.tabs) if t.id == tab_id), -1)
        if idx < 0:
            return
        tab = self.tabs.pop(idx)
        tab.pinned = not tab.pinned
        pin_count = sum(1 for t in self.tabs if t.pinned)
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
        self.activate_tab(self.tabs[(idx + step) % len(self.tabs)].id)

    def open_or_focus_internal(self, page: str) -> None:
        base_page = page.split("?", 1)[0]
        base_url = f"lumen://{base_page}"
        target_url = f"lumen://{page}"
        for t in self.tabs:
            if t.url.split("?", 1)[0] == base_url:
                self.activate_tab(t.id)
                if "?" in page or t.url != target_url:
                    t.navigate(target_url)
                return
        self.create_tab(url=target_url, activate=True)

    # ---- Downloads ----

    def register_download(self, op: Any, filename: str, filepath: str) -> None:
        def _on_upd() -> None:
            self.window_manager.broadcast_state()
            self.window_manager.broadcast_downloads_overlay()

        self.downloads_manager.register_operation(op, filename, filepath, on_update=_on_upd)
        self.window_manager.broadcast_state()
        self.show_overlay("downloads")

    def handle_download_action(self, body: dict[str, Any]) -> Any:
        return self.downloads_manager.handle_action(
            body,
            on_open_url=lambda u: self.create_tab(url=u, activate=True),
        )

    # ---- Overlay Delegators ----

    def show_overlay(self, mode: str, data: dict[str, Any] | None = None, anchor: dict[str, Any] | None = None) -> None:
        self.overlays.show(mode, data=data, anchor=anchor)

    def resize_overlay_height(self, css_height: int) -> None:
        self.overlays.resize_height(css_height)

    def _refresh_downloads_overlay(self) -> None:
        self.overlays.refresh_downloads()

    def dismiss_overlay(self, keep_find: bool = False, from_deactivate: bool = False, activating_hwnd: int = 0) -> None:
        self.overlays.dismiss(keep_find=keep_find, from_deactivate=from_deactivate, activating_hwnd=activating_hwnd)

    def _was_just_dismissed(self, *modes: str, window_sec: float = 0.28) -> bool:
        return self.overlays.was_just_dismissed(*modes, window_sec=window_sec)

    # ---- Message & Command Dispatchers ----

    def _on_chrome_message(self, sender: Any, args: Any) -> None:
        try:
            msg = json.loads(args.WebMessageAsJson)
        except Exception:
            return
        if isinstance(msg, dict):
            handle_chrome_message(self, msg)

    def _on_overlay_message(self, sender: Any, args: Any) -> None:
        try:
            msg = json.loads(args.WebMessageAsJson)
        except Exception:
            return
        if isinstance(msg, dict):
            handle_overlay_message(self, msg)

    def _on_http_action(self, action: str, payload: dict[str, Any]) -> Any:
        return handle_http_action(self, action, payload)

    def handle_winforms_keydown(self, e: Any) -> bool:
        return handle_winforms_keydown(self, e)

    # ---- Settings, Mods, Cookies, Toasts & Sync ----

    def apply_mods_live(self) -> None:
        self.window_manager.broadcast_mods()

    def _apply_mods_local(self) -> None:
        self.emit_state()
        for t in self.tabs:
            if t.core is not None and not t._disposed:
                if t.is_internal():
                    t.notify_internal_theme()
                else:
                    t.apply_page_mods()

    def apply_updated_settings(self, updated: dict[str, Any]) -> None:
        self.window_manager.broadcast_settings(updated)

    def _apply_settings_local(self, updated: dict[str, Any]) -> None:
        self.settings = updated
        self._apply_theme_colors()
        adaptive_on = bool(self.settings.get("adaptive_theme", True))
        font_on = bool(self.settings.get("adaptive_font", False))
        for t in self.tabs:
            t.sync_adblock_filter()
            if not adaptive_on and not font_on:
                t.site_theme = None
            if t.core is not None:
                if t.is_internal():
                    t.notify_internal_theme()
                else:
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
        target_core = next((t.core for t in self.tabs if t.core is not None and not t.private), None)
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

    def apply_imported_cookies(self, cookies: list[dict[str, Any]]) -> int:
        if not cookies:
            return 0
        target_core = None
        if self.active_tab and self.active_tab.core is not None and not self.active_tab.private:
            target_core = self.active_tab.core
        else:
            target_core = next((t.core for t in self.tabs if t.core is not None and not t.private), None)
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
        import threading

        done = threading.Event()
        holder: dict[str, Any] = {"cookies_applied": 0, "tabs_opened": 0}

        def _apply() -> None:
            try:
                holder.update(self.apply_extension_bundle(payload))
            finally:
                done.set()

        self.ui_invoke(_apply)
        done.wait(timeout=15.0)
        return holder

    def apply_extension_bundle(self, payload: dict[str, Any]) -> dict[str, Any]:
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
            self.show_page_toast("Перенесено из Chrome: " + ", ".join(parts), duration_ms=4200)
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

    def _schedule_sync_push(self) -> None:
        self.window_manager.schedule_sync_push()

    # ---- Memory Saver & Telemetry ----

    def register_webview_pid(self, pid: int) -> None:
        self.window_manager.register_webview_pid(pid)

    def get_telemetry(self) -> dict[str, Any]:
        return self.window_manager.get_telemetry()

    def free_memory_now(self) -> int:
        res = self.memory_control.run_pass(self, force_deep=True)
        return int(res.get("discarded", 0)) + int(res.get("slept", 0))

    def _on_memory_saver_tick(self, sender: Any, e: Any) -> None:
        if self._closing:
            return
        # Silently refresh the active external tab's freeze-snapshot if stale (>22s) so discard is always 0ms-ready
        act = self.active_tab
        if act is not None and not act.is_internal() and not act.private and act.core is not None and not act.is_loading:
            if not self.memory_control.snapshots.has_fresh_snapshot(act.id, act.url, max_age_sec=22.0):
                self.memory_control.schedule_tab_snapshot(act)
        self.memory_control.run_pass(self, force_deep=False)

    # ---- Focus & Window State Events ----

    def focus_url_bar(self) -> None:
        self.dismiss_overlay()
        try:
            self.chrome_webview.Focus()
        except Exception:
            pass
        self._post_to_chrome({"type": "focus_url"})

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
        self.window_manager.mark_window_active(self)
        self.emit_state()

    def _on_form_deactivated(self, sender: Any, e: Any) -> None:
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

        # Save session & window bounds when the last window closes
        if len(self.window_manager.windows) <= 1:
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
        self.snapshot_presenter.dispose()
        self.overlays.dispose()
        try:
            self.chrome_webview.Dispose()
        except Exception:
            pass

        self.window_manager.on_window_closed(self)
