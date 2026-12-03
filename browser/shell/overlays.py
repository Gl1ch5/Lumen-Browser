"""Overlay popup form and controller (omnibox, menu, tools, downloads, cookies, passwords, find, context menus)."""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING, Any

import System.Windows.Forms as WinForms
from System import Action
from System.Drawing import Color, Point, Size
import Microsoft.Web.WebView2.Core as WVCore
from Microsoft.Web.WebView2.WinForms import WebView2

from .shortcuts import on_overlay_keydown
from ..win32_window import (
    apply_dwm_styling,
    hide_popup_preserve_owner,
    install_popup_wndproc,
    is_foreground_in_hwnds,
    is_hwnd_in_targets,
    restore_foreground_hwnd,
    set_window_noactivate,
)

if TYPE_CHECKING:
    from ..app import BrowserApp

logger = logging.getLogger("lumen.overlays")

_AUTO_DISMISS_MODES = (
    "menu",
    "tab_context",
    "downloads",
    "proxy",
    "tools",
    "cookies",
    "page_context",
    "password_save",
    "tab_search",
)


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


class OverlayController:
    """Encapsulates creation, positioning, focus-safe dismissal, and messaging for BrowserApp overlays."""

    def __init__(self, app: "BrowserApp") -> None:
        self.app = app
        self.form = OverlayPopupForm(app.form)
        self.webview = WebView2()
        self.webview.Dock = WinForms.DockStyle.Fill
        self.webview.CoreWebView2InitializationCompleted += self._on_ready
        self.webview.KeyDown += lambda s, e: on_overlay_keydown(self.app, s, e)
        self.form.Controls.Add(self.webview)
        self.form.Deactivate += self._on_deactivate

        self.ready: bool = False
        self.mode: str | None = None
        self._gen: int = 0
        self.last_dismiss_ts: float = 0.0
        self.last_dismissed_mode: str | None = None

    def prewarm(self, webview_env: Any, bg: Color, dark: bool) -> None:
        try:
            self.form.CreateControl()
            ov_hwnd = int(self.form.Handle.ToInt64())
            install_popup_wndproc(
                ov_hwnd,
                is_noactivate_fn=lambda: self.mode == "omnibox",
                on_deactivate_fn=self._on_win32_deactivate,
            )
            apply_dwm_styling(ov_hwnd, dark=dark, rounded=True, small_radius=True)
            o_opts = webview_env.CreateCoreWebView2ControllerOptions()
            o_opts.DefaultBackgroundColor = bg
            self.webview.EnsureCoreWebView2Async(webview_env, o_opts)
        except Exception:
            try:
                self.webview.EnsureCoreWebView2Async(webview_env)
            except Exception:
                pass

    def _on_ready(self, sender: Any, args: Any) -> None:
        if not args.IsSuccess:
            return
        core = self.webview.CoreWebView2
        try:
            core.Settings.AreDefaultContextMenusEnabled = False
            core.Settings.IsStatusBarEnabled = False
            core.Settings.IsZoomControlEnabled = False
            core.Settings.IsPinchZoomEnabled = False
            core.Settings.AreDevToolsEnabled = False
        except Exception:
            pass
        core.WebMessageReceived += self.app._on_overlay_message
        core.NavigationCompleted += self._on_nav_done
        core.Navigate(f"{self.app.server.base_url}/overlay/index.html")

    def _on_nav_done(self, sender: Any, args: Any) -> None:
        self.ready = True
        try:
            self.webview.CoreWebView2.MemoryUsageTargetLevel = (
                WVCore.CoreWebView2MemoryUsageTargetLevel.Low
            )
        except Exception:
            pass

    def apply_surface(self, bg: Color, dark: bool, dwm_changed: bool) -> None:
        self.form.BackColor = bg
        try:
            self.webview.BackColor = bg
            self.webview.DefaultBackgroundColor = bg
        except Exception:
            pass
        if dwm_changed:
            try:
                if self.form.IsHandleCreated:
                    apply_dwm_styling(
                        int(self.form.Handle.ToInt64()),
                        dark=dark,
                        rounded=True,
                        small_radius=True,
                    )
            except Exception:
                pass

    def post(self, payload: dict[str, Any]) -> None:
        if self.app._closing or not self.ready or self.webview.CoreWebView2 is None:
            return
        try:
            self.webview.CoreWebView2.PostWebMessageAsJson(
                json.dumps(payload, ensure_ascii=False)
            )
        except Exception:
            pass

    def show(
        self,
        mode: str,
        data: dict[str, Any] | None = None,
        anchor: dict[str, Any] | None = None,
    ) -> None:
        app = self.app
        if not self.ready or app._closing:
            return
        scale = app._dpi_scale()
        top_left = app.root_panel.PointToScreen(Point(0, app.chrome_panel.Height))
        root_w = app.root_panel.ClientSize.Width
        root_h = app.root_panel.ClientSize.Height

        if mode == "omnibox":
            ax = int((anchor or {}).get("x", 0) * scale)
            aw = int((anchor or {}).get("w", 460) * scale)
            w = max(int(340 * scale), min(aw, root_w - int(16 * scale)))
            x = max(top_left.X + int(8 * scale), min(top_left.X + ax, top_left.X + root_w - w - int(8 * scale)))
            y = top_left.Y + int(4 * scale)
            h = int(280 * scale)
        elif mode == "menu":
            w = int(258 * scale)
            h = int(470 * scale)
            x = top_left.X + root_w - w - int(10 * scale)
            y = top_left.Y + int(4 * scale)
        elif mode == "downloads":
            w = int(360 * scale)
            h = int(360 * scale)
            x = top_left.X + root_w - w - int(10 * scale)
            y = top_left.Y + int(4 * scale)
        elif mode == "tab_context":
            ax = int((anchor or {}).get("x", 80) * scale)
            w = int(226 * scale)
            h = int(350 * scale)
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
            w = int(316 * scale)
            h = int(450 * scale)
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
        elif mode == "password_save":
            w = int(320 * scale)
            h = int(220 * scale)
            x = top_left.X + root_w - w - int(12 * scale)
            y = top_left.Y + int(8 * scale)
        elif mode == "tab_search":
            w = int(380 * scale)
            h = int(420 * scale)
            x = max(top_left.X + int(10 * scale), top_left.X + (root_w - w) // 2)
            y = top_left.Y + int(8 * scale)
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
            self.mode = mode
            self.form.Location = Point(x, y)
            self.form.Size = Size(w, h)
        else:
            return

        if mode != "page_context":
            h = min(h, max(int(52 * scale), root_h - app.chrome_panel.Height - int(20 * scale)))
            self.mode = mode
            self.form.Location = Point(x, y)
            self.form.Size = Size(w, h)

        try:
            self.webview.CoreWebView2.MemoryUsageTargetLevel = (
                WVCore.CoreWebView2MemoryUsageTargetLevel.Normal
            )
        except Exception:
            pass

        payload: dict[str, Any] = {
            "type": "open",
            "mode": mode,
            "theme": app.settings.get("theme", "fluent"),
            "colorMode": app.settings.get("color_mode", "dark"),
            "lang": app.settings.get("ui_lang", "ru"),
            "adaptiveTheme": app.get_active_adaptive_theme(),
            "modsCss": app.mod_manager.get_active_chrome_css(),
            "data": data or {},
        }
        if mode == "menu":
            t = app.active_tab
            upd = app.updater.get_status() if app.updater else {}
            payload["data"] = {
                "zoom": round(t.zoom_factor * 100) if t else 100,
                "theme": app.settings.get("theme", "fluent"),
                "colorMode": app.settings.get("color_mode", "dark"),
                "adaptive": bool(app.settings.get("adaptive_theme", True)),
                "adblock": bool(app.settings.get("adblock_enabled", False)),
                "proxy": app.get_proxy_state(),
                "telemetry": app.get_telemetry(),
                "updateAvailable": upd.get("status") in ("available", "ready"),
                "latestVersion": upd.get("latest_version", ""),
            }
        elif mode == "tools":
            t = app.active_tab
            payload["data"] = {
                "url": t.url if t else "",
                "internal": t.is_internal() if t else True,
                "adaptive": bool(app.settings.get("adaptive_theme", True)),
                "autoDark": bool(app.settings.get("auto_dark_sites", True)),
                "adaptiveFont": bool(app.settings.get("adaptive_font", False)),
                "adblock": bool(app.settings.get("adblock_enabled", False)),
                "sponsorblock": bool(app.settings.get("sponsorblock_enabled", True)),
                "proxy": app.get_proxy_state(),
                "telemetry": app.get_telemetry(),
            }
        elif mode == "proxy":
            payload["data"] = app.get_proxy_state()
        elif mode == "downloads":
            payload["data"] = {"items": app.downloads_manager.list_enriched(limit=20)}
        elif mode == "tab_search":
            from ..chrome_parity.tab_search import search_open_and_closed_tabs

            payload["data"] = search_open_and_closed_tabs(app.window_manager, "")

        self.mode = mode
        self._gen += 1
        try:
            if self.form.IsHandleCreated:
                set_window_noactivate(int(self.form.Handle.ToInt64()), mode == "omnibox")
        except Exception:
            pass
        self.post(payload)

        if not self.form.Visible:
            if self.form.Owner is not app.form:
                self.form.Owner = app.form
            self.form.Show()
        if mode in (
            "find",
            "menu",
            "tab_context",
            "downloads",
            "proxy",
            "tools",
            "cookies",
            "page_context",
            "password_save",
            "tab_search",
        ):
            self.form.Activate()
            try:
                self.webview.Focus()
            except Exception:
                pass

    def resize_height(self, css_height: int) -> None:
        if not self.mode or not self.form.Visible:
            return
        scale = self.app._dpi_scale()
        if self.mode == "page_context":
            scr = WinForms.Screen.FromControl(self.form)
            wa = scr.WorkingArea
            win_max_h = max(int(140 * scale), self.app.form.Height - int(24 * scale))
            max_h = min(win_max_h, max(int(100 * scale), wa.Bottom - wa.Top - 12))
            target_h = max(int(48 * scale), min(int(round(css_height * scale)), max_h))
            if abs(self.form.Height - target_h) > 1:
                self.form.Height = target_h
            if self.form.Bottom > wa.Bottom - 4:
                self.form.Top = max(wa.Top + 4, wa.Bottom - target_h - 4)
            return
        max_h = max(int(60 * scale), self.app.content_panel.Height - int(24 * scale))
        target_h = max(int(48 * scale), min(int(round(css_height * scale)), max_h))
        if abs(self.form.Height - target_h) > 1:
            self.form.Height = target_h

    def refresh_downloads(self) -> None:
        if self.mode == "downloads" and self.form.Visible:
            self.post(
                {
                    "type": "downloads_update",
                    "items": self.app.downloads_manager.list_enriched(limit=20),
                }
            )

    def _schedule_deferred_deactivate(self, activating_hwnd: int = 0) -> None:
        if self.app._closing or self.mode not in _AUTO_DISMISS_MODES:
            return
        gen = self._gen
        mode = self.mode

        def _finish() -> None:
            if self.app._closing or self._gen != gen or self.mode != mode:
                return
            if not self.form.Visible:
                self.mode = None
                return
            try:
                ov_hwnd = int(self.form.Handle.ToInt64()) if self.form.IsHandleCreated else 0
                if ov_hwnd and is_foreground_in_hwnds(ov_hwnd):
                    return
            except Exception:
                pass
            self.dismiss(from_deactivate=True, activating_hwnd=activating_hwnd)

        try:
            if self.app.form.IsHandleCreated and not self.app.form.IsDisposed:
                self.app.form.BeginInvoke(Action(_finish))
                return
        except Exception:
            pass
        _finish()

    def _on_win32_deactivate(self, activating_hwnd: int) -> None:
        self._schedule_deferred_deactivate(activating_hwnd)

    def _on_deactivate(self, sender: Any, e: Any) -> None:
        self._schedule_deferred_deactivate(0)

    def dismiss(
        self,
        keep_find: bool = False,
        from_deactivate: bool = False,
        activating_hwnd: int = 0,
    ) -> None:
        if keep_find and self.mode == "find":
            return
        prev_mode = self.mode
        was_omnibox = prev_mode == "omnibox"
        self.mode = None
        if prev_mode:
            self.last_dismissed_mode = prev_mode
            self.last_dismiss_ts = time.monotonic()

        if self.form.Visible:
            main_hwnd = int(self.app.form.Handle.ToInt64()) if self.app.form.IsHandleCreated else 0
            ov_hwnd = int(self.form.Handle.ToInt64()) if self.form.IsHandleCreated else 0
            in_app = False
            try:
                in_app = is_foreground_in_hwnds(main_hwnd, ov_hwnd)
                if not in_app and activating_hwnd and main_hwnd:
                    in_app = is_hwnd_in_targets(activating_hwnd, main_hwnd, ov_hwnd)
            except Exception:
                in_app = False

            hide_popup_preserve_owner(ov_hwnd, main_hwnd, keep_owner_foreground=in_app)
            self.form.Hide()
            if in_app and main_hwnd and not is_foreground_in_hwnds(main_hwnd):
                restore_foreground_hwnd(main_hwnd)
            try:
                if self.webview.CoreWebView2 is not None:
                    self.webview.CoreWebView2.MemoryUsageTargetLevel = (
                        WVCore.CoreWebView2MemoryUsageTargetLevel.Low
                    )
            except Exception:
                pass
        if was_omnibox:
            self.app._post_to_chrome({"type": "collapse_url"})

    def was_just_dismissed(self, *modes: str, window_sec: float = 0.28) -> bool:
        return (
            self.last_dismissed_mode in modes
            and (time.monotonic() - self.last_dismiss_ts) < window_sec
        )

    def dispose(self) -> None:
        try:
            self.webview.Dispose()
            self.form.Dispose()
        except Exception:
            pass
