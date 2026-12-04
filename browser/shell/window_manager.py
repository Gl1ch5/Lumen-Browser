"""Multi-window coordinator: shared WebView2 environment, services, tab tear-off, and external URL IPC."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any

import System.Windows.Forms as WinForms
from System.Drawing import Point

from ..chrome_parity.permissions import SitePermissionsManager
from ..chrome_parity.reader_mode import ReadingListManager
from ..extension_bridge import ExtensionBridgeServer
from ..media.crash_recovery import CrashRecoveryManager
from ..media.downloads_manager import DownloadsManager
from ..memory_control import MemoryControlManager, get_browser_memory_mb
from ..mods import ModManager
from ..page_cache import CompressedPageCache
from ..proxy import LocalProxyRouter
from ..server import LocalBrowserServer
from ..storage import BrowserStorage
from ..sync_client import sync_pull_and_merge, sync_push
from ..system.single_instance import SingleInstanceServer
from ..system.updater import UpdateManager
from ..vault.passwords import PasswordManager
from ..win32_window import restore_foreground_hwnd

if TYPE_CHECKING:
    from ..app import BrowserApp
    from ..tab import BrowserTab

logger = logging.getLogger("lumen.windows")


class WindowManager:
    """Owns shared browser services and coordinates multiple BrowserApp windows in a single STA process."""

    def __init__(self, enable_single_instance: bool = True) -> None:
        self.storage = BrowserStorage()
        self.settings: dict[str, Any] = self.storage.get_settings()

        self.proxy_router = LocalProxyRouter(self.settings)
        self.proxy_router.start()

        self.page_cache = CompressedPageCache()
        self.memory_control = MemoryControlManager()
        self.mod_manager = ModManager()
        self.password_manager = PasswordManager(self.storage.db_path)
        self.downloads_manager = DownloadsManager(self.storage)
        self.crash_recovery = CrashRecoveryManager()
        self.updater = UpdateManager()
        self.permissions_manager = SitePermissionsManager(self.storage.db_path)
        self.reading_list = ReadingListManager(self.storage.db_path)

        self.windows: list["BrowserApp"] = []
        self.active_window: "BrowserApp | None" = None
        self.webview_env: Any = None
        self.webview_pids: set[int] = set()
        self._shutdown_done: bool = False
        self._sync_timer: Any = None
        self._app_context: WinForms.ApplicationContext | None = None

        self.server = LocalBrowserServer(
            storage=self.storage,
            on_action=self._dispatch_http_action,
            get_telemetry=self.get_telemetry,
            proxy_router=self.proxy_router,
            page_cache=self.page_cache,
            mod_manager=self.mod_manager,
            password_manager=self.password_manager,
            downloads_manager=self.downloads_manager,
            updater=self.updater,
            permissions_manager=self.permissions_manager,
            reading_list=self.reading_list,
            window_manager=self,
        )
        self.server.start()

        self.extension_bridge = ExtensionBridgeServer(
            storage=self.storage,
            on_import_bundle=self._on_extension_bundle,
        )
        self.extension_bridge.start()

        self.single_instance: SingleInstanceServer | None = None
        if enable_single_instance:
            self.single_instance = SingleInstanceServer(on_message=self._on_ipc_message)
            try:
                self.single_instance.start()
            except Exception:
                logger.exception("SingleInstanceServer failed to start")
                self.single_instance = None

    def register_window(self, win: "BrowserApp") -> None:
        if win not in self.windows:
            self.windows.append(win)
        if self.active_window is None:
            self.active_window = win

    def mark_window_active(self, win: "BrowserApp") -> None:
        if win in self.windows:
            self.active_window = win

    def get_target_window(self) -> "BrowserApp | None":
        if self.active_window is not None and self.active_window in self.windows and not self.active_window._closing:
            return self.active_window
        for w in self.windows:
            if not w._closing:
                return w
        return None

    def register_webview_pid(self, pid: int) -> None:
        if pid > 0:
            self.webview_pids.add(pid)

    def get_telemetry(self) -> dict[str, Any]:
        mem = get_browser_memory_mb(list(self.webview_pids))
        all_tabs = [t for w in self.windows for t in w.tabs]
        total = len(all_tabs)
        sleeping = sum(1 for t in all_tabs if t.is_sleeping)
        discarded = sum(1 for t in all_tabs if t.is_discarded)
        live = total - discarded
        mc_status = self.memory_control.get_status(self.windows)
        return {
            **mem,
            **mc_status,
            "windows_count": len(self.windows),
            "tabs_total": total,
            "tabs_live": live,
            "tabs_sleeping": sleeping,
            "tabs_discarded": discarded,
        }

    def broadcast_settings(self, updated: dict[str, Any]) -> None:
        prev_icon = self.settings.get("app_icon")
        self.settings = updated
        self.proxy_router.update_config(updated)
        icon_changed = updated.get("app_icon") != prev_icon
        for w in list(self.windows):
            if not w._closing:
                w._apply_settings_local(updated)
                if icon_changed:
                    w.apply_app_icon()

    def broadcast_app_icon(self) -> None:
        self.settings = self.storage.get_settings()
        for w in list(self.windows):
            if not w._closing:
                w.settings = self.settings
                w.apply_app_icon()

    def broadcast_mods(self) -> None:
        for w in list(self.windows):
            if not w._closing:
                w._apply_mods_local()

    def broadcast_state(self) -> None:
        for w in list(self.windows):
            if not w._closing:
                w.emit_state()

    def broadcast_downloads_overlay(self) -> None:
        for w in list(self.windows):
            if not w._closing:
                w._refresh_downloads_overlay()

    def open_window(
        self,
        initial_urls: list[str] | None = None,
        initial_tab: "BrowserTab | None" = None,
        position: tuple[int, int] | None = None,
        restore_session: bool = False,
    ) -> "BrowserApp":
        from ..app import BrowserApp

        win = BrowserApp(
            window_manager=self,
            initial_urls=initial_urls,
            initial_tab=initial_tab,
            window_pos=position,
            restore_session=restore_session,
        )
        if self._app_context is not None:
            win.form.Show()
            try:
                win.form.Activate()
                if win.form.IsHandleCreated:
                    restore_foreground_hwnd(int(win.form.Handle.ToInt64()))
            except Exception:
                pass
        return win

    def detach_tab_to_new_window(
        self,
        src_win: "BrowserApp",
        tab_id: str,
        screen_x: int = 0,
        screen_y: int = 0,
    ) -> "BrowserApp | None":
        """Tear a tab off src_win into a fresh BrowserApp window, preserving live WebView2 & session."""
        idx = next((i for i, t in enumerate(src_win.tabs) if t.id == tab_id), -1)
        if idx < 0:
            return None

        # If this is the only tab in the window, just move the window to drop point
        if len(src_win.tabs) <= 1:
            if screen_x or screen_y:
                try:
                    if src_win.form.WindowState == WinForms.FormWindowState.Maximized:
                        src_win.form.WindowState = WinForms.FormWindowState.Normal
                    src_win.form.Location = Point(max(0, screen_x - 180), max(0, screen_y - 18))
                except Exception:
                    pass
            return src_win

        tab = src_win.tabs.pop(idx)
        was_active = src_win.active_tab is tab

        # Detach live WebView2 control from src_win without disposing it
        if tab.webview is not None:
            try:
                src_win.content_panel.Controls.Remove(tab.webview)
            except Exception:
                logger.exception("Failed detaching WebView2 control from source window")

        if was_active:
            next_idx = min(idx, len(src_win.tabs) - 1)
            src_win.active_tab = None
            src_win.activate_tab(src_win.tabs[next_idx].id)
        else:
            src_win.emit_state()

        pos: tuple[int, int] | None = None
        if screen_x or screen_y:
            pos = (max(0, screen_x - 180), max(0, screen_y - 18))
        else:
            pos = (int(src_win.form.Left) + 34, int(src_win.form.Top) + 34)

        return self.open_window(initial_tab=tab, position=pos, restore_session=False)

    def handle_external_urls(self, urls: list[str], new_window: bool = False) -> None:
        """Open URLs forwarded from another instance (external app links / .html files)."""
        target = self.get_target_window()
        if new_window or target is None:
            # This runs on the IPC socket thread; creating a WinForms window here
            # is cross-thread. Marshal onto an existing window's UI thread.
            host = target or self.get_target_window()
            if host is not None:
                host.ui_invoke(lambda: self.open_window(initial_urls=urls or ["lumen://newtab"], restore_session=False))
            else:
                self.open_window(initial_urls=urls or ["lumen://newtab"], restore_session=False)
            return

        def _open_on_ui() -> None:
            try:
                if target.form.WindowState == WinForms.FormWindowState.Minimized:
                    target.form.WindowState = WinForms.FormWindowState.Normal
                target.form.Show()
                target.form.Activate()
                if target.form.IsHandleCreated:
                    restore_foreground_hwnd(int(target.form.Handle.ToInt64()))
            except Exception:
                pass
            if urls:
                for u in urls:
                    target.create_tab(url=u, activate=True)
            else:
                target.emit_state()

        target.ui_invoke(_open_on_ui)

    def _on_ipc_message(self, msg: dict[str, Any]) -> dict[str, Any]:
        action = str(msg.get("action") or "")
        if action == "open_urls":
            urls = [str(u) for u in (msg.get("urls") or []) if str(u).strip()]
            new_win = bool(msg.get("new_window", False))
            self.handle_external_urls(urls, new_window=new_win)
            return {"ok": True, "opened": len(urls)}
        return {"ok": True}

    def _dispatch_http_action(self, action: str, payload: dict[str, Any]) -> Any:
        target = self.get_target_window()
        if target is None:
            return None
        return target._on_http_action(action, payload)

    def _on_extension_bundle(self, payload: dict[str, Any]) -> dict[str, Any]:
        target = self.get_target_window()
        if target is None:
            return {"cookies_applied": 0, "tabs_opened": 0}
        return target._on_extension_bundle(payload)

    def schedule_sync_push(self) -> None:
        if self._shutdown_done or not (self.settings.get("sync_user") and self.settings.get("sync_token")):
            return
        if self._sync_timer is not None:
            try:
                self._sync_timer.cancel()
            except Exception:
                pass

        def _push() -> None:
            if self._shutdown_done:
                return
            proxy_url = self.server._get_sync_proxy_url()
            sync_push(
                self.storage,
                local_proxy_url=proxy_url,
                password_manager=self.password_manager,
            )

        self._sync_timer = threading.Timer(2.5, _push)
        self._sync_timer.daemon = True
        self._sync_timer.start()

    def startup_sync_pull(self) -> None:
        if not (self.settings.get("sync_user") and self.settings.get("sync_token")):
            return

        def _worker() -> None:
            proxy_url = self.server._get_sync_proxy_url()
            res = sync_pull_and_merge(
                self.storage,
                local_proxy_url=proxy_url,
                password_manager=self.password_manager,
            )
            if res.get("ok") and res.get("settings"):
                target = self.get_target_window()
                if target is not None:
                    target.ui_invoke(lambda: self.broadcast_settings(res["settings"]))

        threading.Thread(target=_worker, name="LumenStartupSync", daemon=True).start()

    def startup_update_check(self) -> None:
        if not self.settings.get("auto_update_enabled", True):
            return

        def _worker() -> None:
            proxy_url = self.server._get_sync_proxy_url()
            st = self.updater.check_for_updates(local_proxy_url=proxy_url)
            if st.get("status") == "available":
                target = self.get_target_window()
                if target is not None:
                    ver = st.get("latest_version") or ""
                    target.ui_invoke(
                        lambda: target.show_page_toast(
                            f"Доступно обновление Lumen Browser v{ver} (Настройки -> Система)",
                            duration_ms=5200,
                        )
                    )

        threading.Timer(4.0, _worker).start()

    def run_message_loop(self, primary_window: "BrowserApp") -> None:
        WinForms.Application.EnableVisualStyles()
        ctx = WinForms.ApplicationContext()
        self._app_context = ctx
        primary_window.form.Show()
        WinForms.Application.Run(ctx)

    def focus_tab_by_id(self, tab_id: str, hint_win_idx: int = 0) -> bool:
        for w in list(self.windows):
            if w._closing:
                continue
            t = w.get_tab(tab_id)
            if t is not None:
                try:
                    if w.form.WindowState == WinForms.FormWindowState.Minimized:
                        w.form.WindowState = WinForms.FormWindowState.Normal
                    w.form.Activate()
                    if w.form.IsHandleCreated:
                        restore_foreground_hwnd(int(w.form.Handle.ToInt64()))
                except Exception:
                    pass
                w.activate_tab(tab_id)
                return True
        return False

    def execute_taskmanager_cmd(self, tab_id: str, cmd: str) -> None:
        for w in list(self.windows):
            if w._closing:
                continue
            t = w.get_tab(tab_id)
            if t is None:
                continue
            if cmd == "focus":
                self.focus_tab_by_id(tab_id)
            elif cmd == "sleep":
                if w.active_tab is not t:
                    t.suspend()
            elif cmd == "discard":
                if w.active_tab is not t:
                    t.discard()
            elif cmd == "close":
                w.close_tab(tab_id, force=True)
            w.emit_state()
            return

    def close_all_windows(self) -> None:
        for w in list(self.windows):
            try:
                w.form.Close()
            except Exception:
                pass

    def on_window_closed(self, win: "BrowserApp") -> None:
        if win in self.windows:
            self.windows.remove(win)
        if self.active_window is win:
            self.active_window = self.windows[-1] if self.windows else None

        if not self.windows:
            self.shutdown()
            if self._app_context is not None:
                try:
                    self._app_context.ExitThread()
                except Exception:
                    try:
                        WinForms.Application.ExitThread()
                    except Exception:
                        pass

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        if self._sync_timer is not None:
            try:
                self._sync_timer.cancel()
            except Exception:
                pass
        if self.single_instance is not None:
            self.single_instance.stop()
        self.crash_recovery.flush()
        self.page_cache.flush(force=True)
        self.extension_bridge.stop()
        self.server.stop()
        self.proxy_router.stop()
        self.permissions_manager.close()
        self.reading_list.close()
        self.password_manager.close()
        self.storage.close()
