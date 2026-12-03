"""Command dispatchers for chrome bar, overlays, menu items, tools, proxy, tab actions, and internal page HTTP actions."""

from __future__ import annotations

import datetime
import logging
import time
from typing import TYPE_CHECKING, Any

import System.Windows.Forms as WinForms
from System import Action
from System.Collections.Generic import List as ClrList
from System.Threading.Tasks import Task, TaskScheduler
import Microsoft.Web.WebView2.Core as WVCore

from ..chrome_parity.reader_mode import READER_MODE_TOGGLE_JS
from ..chrome_parity.screenshot import capture_tab_screenshot_png
from ..context_menu import execute_page_context_cmd
from ..proxy import ProxyRuleSet, add_host_to_blacklist, extract_host, remove_host_from_blacklist
from ..storage import normalize_input_to_url
from ..tools_features import (
    PIP_TOGGLE_JS,
    UNLOCK_COPY_JS,
    format_cookies_json,
    format_cookies_netscape,
)
from ..win32_window import begin_native_drag

if TYPE_CHECKING:
    from ..app import BrowserApp

logger = logging.getLogger("lumen.commands")


def handle_chrome_message(app: "BrowserApp", msg: dict[str, Any]) -> None:
    action = msg.get("action")
    if action == "drag_window":
        if app._overlay_mode is not None or (time.monotonic() - app.overlays.last_dismiss_ts) < 0.16:
            app.dismiss_overlay(keep_find=True)
            return
        begin_native_drag(int(app.form.Handle.ToInt64()))
    elif action == "toggle_maximize":
        app.toggle_maximize()
    elif action == "minimize":
        app.form.WindowState = WinForms.FormWindowState.Minimized
    elif action == "close_window":
        app.form.Close()
    elif action == "new_tab":
        start_url = (
            "https://www.google.com"
            if app.settings.get("homepage_mode") == "google_web"
            else "lumen://newtab"
        )
        app.create_tab(url=start_url, activate=True)
    elif action == "activate_tab":
        app.activate_tab(str(msg.get("tabId", "")))
    elif action == "close_tab":
        app.close_tab(str(msg.get("tabId", "")))
    elif action == "reorder_tab":
        app.reorder_tab(str(msg.get("tabId", "")), int(msg.get("toIndex", 0)))
    elif action == "detach_tab":
        tid = str(msg.get("tabId", ""))
        sx = int(msg.get("screenX", 0) or 0)
        sy = int(msg.get("screenY", 0) or 0)
        app.detach_tab(tid, sx, sy)
    elif action == "toggle_mute":
        t = app.get_tab(str(msg.get("tabId", "")))
        if t:
            t.toggle_mute()
    elif action == "back":
        if app.active_tab:
            app.active_tab.go_back()
    elif action == "forward":
        if app.active_tab:
            app.active_tab.go_forward()
    elif action == "reload":
        if app.active_tab:
            if app.active_tab.is_loading:
                app.active_tab.stop()
            else:
                app.active_tab.reload(hard=bool(msg.get("hard")))
    elif action == "navigate":
        raw = str(msg.get("input", "")).strip()
        app.dismiss_overlay()
        if app.active_tab and raw:
            url = normalize_input_to_url(raw, app.settings.get("search_engine", "google"))
            app.active_tab.navigate(url)
            if app.active_tab.webview:
                app.active_tab.webview.Focus()
    elif action == "toggle_bookmark":
        if app.active_tab and not app.active_tab.is_internal():
            app.storage.toggle_bookmark(
                app.active_tab.url, app.active_tab.title, app.active_tab.favicon
            )
            app.emit_state()
            app._schedule_sync_push()
    elif action == "open_menu":
        if app._overlay_mode == "menu":
            app.dismiss_overlay()
        elif app._was_just_dismissed("menu"):
            app.overlays.last_dismissed_mode = None
        else:
            if app.get_download_state()["activeCount"] == 0 and app.downloads_manager.has_recent:
                app.downloads_manager.has_recent = False
                app.emit_state()
            app.show_overlay("menu")
    elif action == "open_tools":
        if app._overlay_mode in ("tools", "cookies"):
            app.dismiss_overlay()
        elif app._was_just_dismissed("tools", "cookies"):
            app.overlays.last_dismissed_mode = None
        else:
            app.show_overlay("tools", anchor=msg.get("anchor"))
    elif action == "open_proxy":
        if app._overlay_mode == "proxy":
            app.dismiss_overlay()
        elif app._was_just_dismissed("proxy"):
            app.overlays.last_dismissed_mode = None
        else:
            app.show_overlay("proxy", anchor=msg.get("anchor"))
    elif action == "open_downloads":
        if app._overlay_mode == "downloads":
            if app.get_download_state()["activeCount"] == 0:
                app.downloads_manager.has_recent = False
                app.emit_state()
            app.show_overlay("menu")
        elif app._was_just_dismissed("downloads"):
            app.overlays.last_dismissed_mode = None
        else:
            app.show_overlay("downloads")
    elif action == "open_tab_context":
        tid = str(msg.get("tabId", ""))
        t = app.get_tab(tid)
        if t:
            app.show_overlay(
                "tab_context",
                data={
                    "tab": t.to_state_dict(),
                    "canReopen": len(app.closed_tabs) > 0,
                    "canDetach": len(app.tabs) > 1,
                },
                anchor={"x": msg.get("x", 80)},
            )
    elif action == "omnibox_query":
        q = str(msg.get("query", ""))
        anchor = msg.get("anchor") or {}
        if not q.strip():
            if app._overlay_mode == "omnibox":
                app.dismiss_overlay()
        else:
            if app._overlay_mode != "omnibox":
                app.show_overlay("omnibox", data={"query": q}, anchor=anchor)
            else:
                app._post_to_overlay({"type": "omnibox_query", "query": q})
    elif action == "omnibox_key":
        if app._overlay_mode == "omnibox":
            app._post_to_overlay({"type": "omnibox_key", "key": msg.get("key", "")})
    elif action == "omnibox_close":
        if app._overlay_mode == "omnibox":
            app.dismiss_overlay()
    elif action == "zoom_reset":
        if app.active_tab:
            app.active_tab.zoom_reset()


def handle_overlay_message(app: "BrowserApp", msg: dict[str, Any]) -> None:
    action = msg.get("action")
    if action == "resize":
        app.resize_overlay_height(int(msg.get("height", 200)))
    elif action == "dismiss":
        app.dismiss_overlay()
    elif action == "omnibox_preview":
        app._post_to_chrome({"type": "omnibox_preview", "text": str(msg.get("text") or "")})
    elif action == "navigate":
        url = str(msg.get("url", "")).strip()
        app.dismiss_overlay()
        if app.active_tab and url:
            app.active_tab.navigate(normalize_input_to_url(url, app.settings.get("search_engine", "google")))
            if app.active_tab.webview:
                app.active_tab.webview.Focus()
    elif action == "menu_cmd":
        execute_menu_cmd(app, str(msg.get("cmd", "")), msg)
    elif action == "tab_cmd":
        execute_tab_cmd(app, str(msg.get("cmd", "")), str(msg.get("tabId", "")))
    elif action == "proxy_cmd":
        execute_proxy_cmd(app, str(msg.get("cmd", "")), msg)
    elif action == "tools_cmd":
        execute_tools_cmd(app, str(msg.get("cmd", "")), msg)
    elif action == "page_ctx_cmd":
        execute_page_context_cmd(app, str(msg.get("cmd", "")), msg)
    elif action == "password_cmd":
        execute_password_cmd(app, str(msg.get("cmd", "")), msg)
    elif action == "tab_search_select":
        tid = str(msg.get("tabId") or "")
        win_idx = int(msg.get("windowIndex", 0) or 0)
        url = str(msg.get("url") or "")
        app.dismiss_overlay()
        if tid:
            app.window_manager.focus_tab_by_id(tid, win_idx)
        elif url:
            app.create_tab(url=url, activate=True)
    elif action == "download_cmd":
        app.handle_download_action(msg)
        app._refresh_downloads_overlay()
    elif action == "switch_to_menu":
        if app.get_download_state()["activeCount"] == 0:
            app.downloads_manager.has_recent = False
            app.emit_state()
        app.show_overlay("menu")
    elif action == "find":
        q = str(msg.get("query", ""))
        backwards = bool(msg.get("backwards", False))
        if app.active_tab:
            app.active_tab.find_in_page(
                q,
                backwards=backwards,
                callback=lambda res: app._post_to_overlay({"type": "find_result", **res}),
            )


def execute_password_cmd(app: "BrowserApp", cmd: str, msg: dict[str, Any]) -> None:
    app.dismiss_overlay()
    origin = str(msg.get("origin") or msg.get("url") or "")
    username = str(msg.get("username") or "")
    password = str(msg.get("password") or "")
    title = str(msg.get("title") or "")
    if cmd == "save" and origin and password:
        try:
            app.password_manager.upsert(origin, username, password, title=title)
            app._schedule_sync_push()
            app.show_page_toast("Пароль сохранён в зашифрованное хранилище")
            if app.active_tab and not app.active_tab.is_internal():
                app.active_tab.push_saved_passwords()
        except Exception:
            logger.exception("Failed saving password")
    elif cmd == "never" and origin:
        app.password_manager.mark_never_save(origin)
        app.show_page_toast("Для этого сайта пароли предлагаться не будут")


def execute_menu_cmd(app: "BrowserApp", cmd: str, msg: dict[str, Any]) -> None:
    keep_open = cmd in ("zoom_in", "zoom_out", "zoom_reset")
    if not keep_open:
        app.dismiss_overlay()

    if cmd == "new_tab":
        app.create_tab("lumen://newtab", activate=True)
    elif cmd == "new_window":
        app.open_new_window()
    elif cmd == "new_private_tab":
        app.create_tab("lumen://newtab", private=True, activate=True)
    elif cmd == "history":
        app.open_or_focus_internal("history")
    elif cmd == "downloads":
        app.open_or_focus_internal("downloads")
    elif cmd == "bookmarks":
        app.open_or_focus_internal("bookmarks")
    elif cmd == "passwords":
        app.open_or_focus_internal("passwords")
    elif cmd == "reading_list":
        app.open_or_focus_internal("reading")
    elif cmd == "taskmanager":
        app.open_or_focus_internal("taskmanager")
    elif cmd == "tab_search":
        app.show_overlay("tab_search")
    elif cmd == "settings":
        app.open_or_focus_internal("settings")
    elif cmd == "updates":
        app.open_or_focus_internal("settings?section=system")
    elif cmd == "find":
        app.show_overlay("find")
    elif cmd == "print":
        if app.active_tab:
            app.active_tab.print_page()
    elif cmd == "devtools":
        if app.active_tab:
            app.active_tab.open_devtools()
    elif cmd == "zoom_in" and app.active_tab:
        app.active_tab.zoom_in()
        app._post_to_overlay({"type": "zoom_update", "zoom": round(app.active_tab.zoom_factor * 100)})
    elif cmd == "zoom_out" and app.active_tab:
        app.active_tab.zoom_out()
        app._post_to_overlay({"type": "zoom_update", "zoom": round(app.active_tab.zoom_factor * 100)})
    elif cmd == "zoom_reset" and app.active_tab:
        app.active_tab.zoom_reset()
        app._post_to_overlay({"type": "zoom_update", "zoom": 100})
    elif cmd == "switch_theme":
        order = ("fluent", "macos", "oneui")
        cur = app.settings.get("theme", "fluent")
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "fluent"
        app.apply_updated_settings(app.storage.update_settings({"theme": nxt}))
    elif cmd == "switch_color_mode":
        nxt = "light" if app.settings.get("color_mode") == "dark" else "dark"
        app.apply_updated_settings(app.storage.update_settings({"color_mode": nxt}))
    elif cmd == "toggle_adaptive":
        nxt = not bool(app.settings.get("adaptive_theme", True))
        app.apply_updated_settings(app.storage.update_settings({"adaptive_theme": nxt}))
    elif cmd == "toggle_auto_dark":
        nxt = not bool(app.settings.get("auto_dark_sites", True))
        app.apply_updated_settings(app.storage.update_settings({"auto_dark_sites": nxt}))
    elif cmd == "toggle_adaptive_font":
        nxt = not bool(app.settings.get("adaptive_font", False))
        app.apply_updated_settings(app.storage.update_settings({"adaptive_font": nxt}))
    elif cmd == "toggle_adblock":
        nxt = not bool(app.settings.get("adblock_enabled", False))
        app.apply_updated_settings(app.storage.update_settings({"adblock_enabled": nxt}))
    elif cmd == "toggle_sponsorblock":
        nxt = not bool(app.settings.get("sponsorblock_enabled", True))
        app.apply_updated_settings(app.storage.update_settings({"sponsorblock_enabled": nxt}))
    elif cmd == "toggle_proxy":
        nxt = not bool(app.settings.get("proxy_enabled", False))
        app.apply_updated_settings(app.storage.update_settings({"proxy_enabled": nxt}))
    elif cmd == "proxy_settings":
        app.open_or_focus_internal("settings?section=proxy")
    elif cmd == "free_memory":
        app.free_memory_now()


def _push_tools_update(app: "BrowserApp") -> None:
    t = app.active_tab
    app._post_to_overlay(
        {
            "type": "tools_update",
            "adaptiveTheme": app.get_active_adaptive_theme(),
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
    )


def execute_tools_cmd(app: "BrowserApp", cmd: str, msg: dict[str, Any]) -> None:
    if cmd in (
        "toggle_adaptive",
        "toggle_auto_dark",
        "toggle_adaptive_font",
        "toggle_adblock",
        "toggle_sponsorblock",
        "toggle_proxy",
    ):
        key_map = {
            "toggle_adaptive": ("adaptive_theme", True),
            "toggle_auto_dark": ("auto_dark_sites", True),
            "toggle_adaptive_font": ("adaptive_font", False),
            "toggle_adblock": ("adblock_enabled", False),
            "toggle_sponsorblock": ("sponsorblock_enabled", True),
            "toggle_proxy": ("proxy_enabled", False),
        }
        k, default = key_map[cmd]
        nxt = not bool(app.settings.get(k, default))
        app.apply_updated_settings(app.storage.update_settings({k: nxt}))
        _push_tools_update(app)
    elif cmd == "extract_cookies":
        open_cookie_extractor(app)
    elif cmd == "copy_cookies_json":
        copy_active_cookies(app, "json")
    elif cmd == "copy_cookies_netscape":
        copy_active_cookies(app, "netscape")
    elif cmd == "clear_site_cookies":
        clear_active_site_cookies(app)
    elif cmd == "unlock_copy":
        app.dismiss_overlay()
        if app.active_tab and app.active_tab.core is not None:
            try:
                app.active_tab.core.ExecuteScriptAsync(UNLOCK_COPY_JS)
            except Exception:
                pass
    elif cmd == "pip":
        app.dismiss_overlay()
        if app.active_tab and app.active_tab.core is not None:
            try:
                app.active_tab.core.ExecuteScriptAsync(PIP_TOGGLE_JS)
            except Exception:
                pass
    elif cmd == "reader_mode":
        app.dismiss_overlay()
        if app.active_tab and app.active_tab.core is not None and not app.active_tab.is_internal():
            try:
                app.active_tab.core.ExecuteScriptAsync(READER_MODE_TOGGLE_JS)
            except Exception:
                pass
    elif cmd == "add_reading_list":
        app.dismiss_overlay()
        if app.active_tab and not app.active_tab.is_internal():
            app.reading_list.add(app.active_tab.url, app.active_tab.title, app.active_tab.favicon)
            app.show_page_toast("Добавлено в список для чтения")
    elif cmd == "screenshot":
        app.dismiss_overlay()
        if app.active_tab and app.active_tab.core is not None:
            capture_tab_screenshot_png(app.active_tab)
    elif cmd == "toggle_bypass_host":
        execute_proxy_cmd(app, "toggle_bypass_host", msg)
        _push_tools_update(app)
    elif cmd == "free_memory":
        app.free_memory_now()
        _push_tools_update(app)
    elif cmd == "_refresh":
        _push_tools_update(app)
    elif cmd in ("find", "print", "devtools", "proxy_settings", "passwords"):
        execute_menu_cmd(app, cmd, msg)


def collect_active_cookies(app: "BrowserApp", callback: Any) -> None:
    t = app.active_tab
    if t is None or t.core is None or t.is_internal():
        callback([], "")
        return
    url = t.url
    try:
        task = t.core.CookieManager.GetCookiesAsync(url)

        def _done(res_task: Any) -> None:
            items: list[dict[str, Any]] = []
            try:
                for c in res_task.Result:
                    exp = 0
                    try:
                        dt = c.Expires
                        if dt is not None and dt.Year > 1970:
                            epoch = dt.ToUniversalTime()
                            exp = int(
                                datetime.datetime(
                                    epoch.Year,
                                    epoch.Month,
                                    epoch.Day,
                                    epoch.Hour,
                                    epoch.Minute,
                                    epoch.Second,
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
            Action[Task[ClrList[WVCore.CoreWebView2Cookie]]](_done),
            TaskScheduler.FromCurrentSynchronizationContext(),
        )
    except Exception:
        callback([], url)


def open_cookie_extractor(app: "BrowserApp") -> None:
    def _show(items: list[dict[str, Any]], url: str) -> None:
        app.show_overlay(
            "cookies",
            data={"url": url, "host": extract_host(url), "cookies": items},
        )

    collect_active_cookies(app, _show)


def copy_active_cookies(app: "BrowserApp", fmt: str = "json") -> None:
    def _copy(items: list[dict[str, Any]], url: str) -> None:
        text = format_cookies_netscape(items) if fmt == "netscape" else format_cookies_json(items)
        try:
            WinForms.Clipboard.SetText(text)
        except Exception:
            logger.exception("Clipboard SetText failed")
        if app._overlay_mode == "cookies":
            app._post_to_overlay({"type": "cookies_copied", "fmt": fmt, "count": len(items)})

    collect_active_cookies(app, _copy)


def clear_active_site_cookies(app: "BrowserApp") -> None:
    t = app.active_tab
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
            if app._overlay_mode == "cookies":
                open_cookie_extractor(app)

        task.ContinueWith(
            Action[Task[ClrList[WVCore.CoreWebView2Cookie]]](_del),
            TaskScheduler.FromCurrentSynchronizationContext(),
        )
    except Exception:
        pass


def execute_proxy_cmd(app: "BrowserApp", cmd: str, msg: dict[str, Any]) -> None:
    if cmd == "toggle_enabled":
        nxt = not bool(app.settings.get("proxy_enabled", False))
        app.apply_updated_settings(app.storage.update_settings({"proxy_enabled": nxt}))
        app._post_to_overlay({"type": "proxy_update", **app.get_proxy_state()})
    elif cmd == "toggle_bypass_host":
        host = extract_host(str(msg.get("host", "")))
        if not host and app.active_tab and not app.active_tab.is_internal():
            host = extract_host(app.active_tab.url)
        if host:
            bl = str(app.settings.get("proxy_blacklist", "") or "")
            explicit_rules = ProxyRuleSet(bl, bypass_local=False)
            currently = explicit_rules.is_bypassed(host)
            new_bl = remove_host_from_blacklist(bl, host) if currently else add_host_to_blacklist(bl, host)
            app.apply_updated_settings(app.storage.update_settings({"proxy_blacklist": new_bl}))
            app._post_to_overlay({"type": "proxy_update", **app.get_proxy_state()})
            lang = str(app.settings.get("ui_lang", "ru") or "ru")
            if currently:
                toast_msg = (
                    f"{host} удалён из белого списка прокси"
                    if lang == "ru"
                    else f"Removed {host} from proxy whitelist"
                )
            else:
                toast_msg = (
                    f"{host} добавлен в белый список прокси (без прокси)"
                    if lang == "ru"
                    else f"Added {host} to proxy whitelist (direct)"
                )
            app.show_page_toast(toast_msg)
            if app.settings.get("proxy_enabled") and app.active_tab and not app.active_tab.is_internal():
                app.active_tab.reload()
    elif cmd == "open_settings":
        app.dismiss_overlay()
        app.open_or_focus_internal("settings?section=proxy")


def execute_tab_cmd(app: "BrowserApp", cmd: str, tab_id: str) -> None:
    app.dismiss_overlay()
    t = app.get_tab(tab_id)
    if cmd == "reopen_closed":
        app.reopen_closed_tab()
        return
    if t is None:
        return
    if cmd == "reload":
        t.reload()
    elif cmd == "duplicate":
        app.duplicate_tab(tab_id)
    elif cmd == "detach":
        app.detach_tab(tab_id)
    elif cmd == "pin":
        app.toggle_pin_tab(tab_id)
    elif cmd == "mute":
        t.toggle_mute()
    elif cmd == "sleep":
        if app.active_tab is not t:
            t.suspend()
    elif cmd == "close":
        app.close_tab(tab_id, force=True)
    elif cmd == "close_others":
        app.close_other_tabs(tab_id)
    elif cmd == "close_right":
        app.close_tabs_to_right(tab_id)


def handle_http_action(app: "BrowserApp", action: str, payload: dict[str, Any]) -> Any:
    if action == "settings_updated":
        app.ui_invoke(lambda: app.apply_updated_settings(payload))
        app._schedule_sync_push()
        return True
    if action == "bookmarks_changed":
        app.ui_invoke(app.emit_state)
        app._schedule_sync_push()
        return True
    if action == "passwords_changed":
        app._schedule_sync_push()
        return True
    if action == "apply_imported_cookies":
        cookies = payload.get("cookies") or []
        if isinstance(cookies, list) and cookies:
            app.ui_invoke(lambda: app.apply_imported_cookies(cookies))
        return True
    if action == "apply_extension_bundle":
        app.ui_invoke(lambda: app.apply_extension_bundle(payload))
        return True
    if action == "download_action":
        app.ui_invoke(lambda: app.handle_download_action(payload))
        return True
    if action == "navigate":
        url = str(payload.get("url", "")).strip()
        new_tab = bool(payload.get("new_tab", False))
        if url:
            def _go() -> None:
                norm = normalize_input_to_url(url, app.settings.get("search_engine", "google"))
                if new_tab or app.active_tab is None:
                    app.create_tab(norm, activate=True)
                else:
                    app.active_tab.navigate(norm)
            app.ui_invoke(_go)
        return True
    if action == "open_internal":
        page = str(payload.get("page", "newtab"))
        app.ui_invoke(lambda: app.open_or_focus_internal(page))
        return True
    if action == "new_window":
        url = str(payload.get("url") or "").strip()
        app.ui_invoke(lambda: app.open_new_window(initial_urls=[url] if url else None))
        return True
    if action == "free_memory":
        app.ui_invoke(app.free_memory_now)
        return True
    if action == "app_icon_changed":
        app.ui_invoke(app.window_manager.broadcast_app_icon)
        return True
    if action == "clear_browsing_data":
        app.ui_invoke(lambda: app.clear_browsing_data(payload))
        return True
    if action == "clear_page_cache":
        app.page_cache.clear()
        return True
    if action == "clear_tab_snapshots":
        app.window_manager.memory_control.clear_snapshots()
        return True
    if action == "mods_changed":
        app.ui_invoke(app.apply_mods_live)
        return True
    if action == "exit_for_update":
        app.ui_invoke(lambda: app.window_manager.close_all_windows() if app.window_manager else app.form.Close())
        return True
    if action == "task_tab_cmd":
        sub = str(payload.get("cmd") or "")
        tid = str(payload.get("tabId") or "")
        if tid and sub:
            app.ui_invoke(lambda: app.window_manager.execute_taskmanager_cmd(tid, sub))
        return True
    return None
