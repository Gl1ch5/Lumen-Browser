"""Lumen Browser entry point."""

from __future__ import annotations

import logging
import os
import sys
from typing import Any

from browser.paths import get_log_path
from browser.system.single_instance import parse_launch_argv, try_forward_to_running_instance
from browser.system.win32_process import setup_task_manager_identity
from browser.win32_window import enable_dpi_awareness


def _configure_logging() -> None:
    level = logging.DEBUG if os.environ.get("LUMEN_DEBUG") else logging.INFO
    handlers: list[logging.Handler] = [logging.FileHandler(get_log_path(), encoding="utf-8")]
    if not getattr(sys, "frozen", False):
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )


def _run_self_test(app, out_dir: str) -> None:
    """Automated GUI/WebView2 verification sequence (runs only when --self-test is passed)."""
    import ctypes
    from ctypes import wintypes
    import json
    import time
    from pathlib import Path
    import System.Windows.Forms as WinForms
    from System.Drawing import Bitmap, Graphics, Imaging

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report: dict = {"steps": [], "errors": []}

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    PW_RENDERFULLCONTENT = 0x00000002

    def capture_form(name: str, target_form: Any = None) -> bool:
        try:
            tf = target_form or app.form
            w = max(1, int(tf.Width))
            h = max(1, int(tf.Height))
            bmp = Bitmap(w, h)
            g = Graphics.FromImage(bmp)
            hdc = g.GetHdc()
            hwnd = int(tf.Handle.ToInt64())
            ok = bool(user32.PrintWindow(wintypes.HWND(hwnd), ctypes.c_void_p(hdc.ToInt64()), PW_RENDERFULLCONTENT))
            g.ReleaseHdc(hdc)
            g.Dispose()
            bmp.Save(str(out / f"{name}.png"), Imaging.ImageFormat.Png)
            bmp.Dispose()
            return ok
        except Exception as exc:
            report["errors"].append(f"capture {name}: {exc}")
            return False

    state = {"stage": 0, "t0": time.time()}
    timer = WinForms.Timer()
    timer.Interval = 900

    def step(sender, e):
        try:
            st = state["stage"]
            if st == 0:
                if not app._chrome_ready or not app.active_tab or not app.active_tab._ready:
                    if time.time() - state["t0"] > 45:
                        report["errors"].append("Timeout waiting for WebView2 ready")
                        timer.Stop()
                        (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
                        app.form.Close()
                    return
                report["steps"].append({"stage": "ready", "tabs": len(app.tabs), "telemetry": app.get_telemetry()})
                state["stage"] = 1
                return

            if st == 1:
                capture_form("01_fluent_dark_home")
                sample_urls = [
                    "lumen://settings",
                    "lumen://history",
                    "lumen://bookmarks",
                    "lumen://downloads",
                ]
                for u in sample_urls:
                    app.create_tab(url=u, activate=False, lazy=True)
                for i in range(12):
                    app.create_tab(url="lumen://newtab", title=f"Tab {i+1}", activate=False, lazy=True)
                app.toggle_pin_tab(app.tabs[1].id)
                app.reorder_tab(app.tabs[4].id, 2)
                report["steps"].append({"stage": "many_tabs", "tabs": len(app.tabs), "telemetry": app.get_telemetry()})
                state["stage"] = 2
                return

            if st == 2:
                capture_form("02_fluent_many_tabs_icon_only")
                app.open_or_focus_internal("settings")
                report["steps"].append({"stage": "fluent_dark_settings", "theme": app.settings["theme"], "bar_h": app.chrome_panel.Height})
                state["stage"] = 3
                return

            if st == 3:
                capture_form("03_fluent_dark_settings")
                app.apply_updated_settings(app.storage.update_settings({"theme": "fluent", "color_mode": "light"}))
                home_tab = next((t for t in app.tabs if t.url == "lumen://newtab"), app.tabs[0])
                app.activate_tab(home_tab.id)
                freed = app.free_memory_now()
                report["steps"].append({"stage": "fluent_light", "freed": freed, "telemetry": app.get_telemetry()})
                state["stage"] = 4
                return

            if st == 4:
                capture_form("04_fluent_light_home")
                app.apply_updated_settings(app.storage.update_settings({"theme": "oneui", "color_mode": "dark"}))
                app.show_overlay("proxy")
                report["steps"].append({"stage": "overlay_proxy", "visible": bool(app.overlay_form.Visible), "proxy_port": app.proxy_router.port})
                state["stage"] = 5
                return

            if st == 5:
                app.dismiss_overlay()
                app.apply_updated_settings(app.storage.update_settings({"theme": "macos", "color_mode": "dark"}))
                app.show_overlay("menu")
                report["steps"].append({"stage": "overlay_menu", "visible": bool(app.overlay_form.Visible)})
                state["stage"] = 6
                return

            if st == 6:
                capture_form("05_macos_dark_menu")
                capture_form("05b_overlay_menu", app.overlay_form)
                app.dismiss_overlay()
                app.apply_updated_settings(app.storage.update_settings({"theme": "fluent", "color_mode": "dark", "adaptive_theme": True}))
                sample_html = 'data:text/html,<body style="margin:0;background:%230f0f0f;color:%23fff;font-family:sans-serif"><header style="height:56px;background:%230f0f0f;display:flex;align-items:center;padding:0 20px"><a href="%23" style="color:%23ff2d55;font-weight:700;text-decoration:none">Adaptive YouTube-style Header</a></header><main style="padding:30px">Content</main></body>'
                app.create_tab(url=sample_html, title="YouTube", activate=True)
                state["stage"] = 7
                return

            if st == 7:
                capture_form("06_adaptive_site_tint")
                report["steps"].append({"stage": "adaptive_site_tint", "site_theme": app.active_tab.site_theme if app.active_tab else None})
                # Test auto-dark on a pure white Gmail-like page + Tools overlay + taskbar-safe maximize
                white_html = 'data:text/html,<body style="margin:0;background:%23ffffff;color:%23111111;font-family:Georgia,serif"><header style="height:56px;background:%23ffffff;padding:0 20px;display:flex;align-items:center"><b>Gmail Light Page</b></header><main style="padding:30px">White inbox body</main></body>'
                app.apply_updated_settings(app.storage.update_settings({"auto_dark_sites": True, "adaptive_font": True}))
                app.create_tab(url=white_html, title="Gmail", activate=True)
                app.toggle_maximize()
                from System.Drawing import Point as DrawingPoint
                scr = WinForms.Screen.FromControl(app.form)
                wa = scr.WorkingArea
                c0 = app.form.PointToScreen(DrawingPoint(0, 0))
                cs = app.form.ClientSize
                if c0.Y + cs.Height > wa.Bottom or cs.Height > wa.Height:
                    report["errors"].append(f"Maximized client {(c0.X, c0.Y, cs.Width, cs.Height)} exceeded WorkingArea {wa}")
                report["steps"].append({"stage": "maximize_check", "client_rect": [c0.X, c0.Y, cs.Width, cs.Height], "work_area": [wa.X, wa.Y, wa.Width, wa.Height]})
                app.toggle_maximize()
                state["stage"] = 8
                return

            if st == 8:
                capture_form("07_auto_dark_and_adaptive_font")
                app.show_overlay("tools")
                report["steps"].append({"stage": "overlay_tools", "visible": bool(app.overlay_form.Visible), "site_theme": app.active_tab.site_theme if app.active_tab else None})
                state["stage"] = 9
                return

            if st == 9:
                capture_form("08_overlay_tools", app.overlay_form)
                app.dismiss_overlay()
                app.apply_updated_settings(app.storage.update_settings({"theme": "fluent", "color_mode": "dark", "adaptive_font": False}))
                app.open_or_focus_internal("welcome")
                report["steps"].append({"stage": "welcome_page"})
                state["stage"] = 10
                return

            if st == 10:
                capture_form("09_welcome")
                app.show_overlay(
                    "page_context",
                    data={
                        "internal": False,
                        "canGoBack": True,
                        "canGoForward": False,
                        "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                        "host": "youtube.com",
                        "hasLink": True,
                        "linkUri": "https://www.youtube.com",
                        "hasMedia": True,
                        "mediaKind": "video",
                        "mediaSrc": "",
                        "hasSelection": True,
                        "selectionText": "Пример выделения",
                        "translated": False,
                        "translateBlocked": False,
                        "targetLang": "ru",
                    },
                    anchor={"screen_x": 380, "screen_y": 240},
                )
                report["steps"].append({"stage": "page_context", "visible": bool(app.overlay_form.Visible)})
                state["stage"] = 11
                return

            if st == 11:
                capture_form("10_page_context", app.overlay_form)
                app.dismiss_overlay()
                app.open_or_focus_internal("passwords")
                app.show_overlay("tab_search")
                report["steps"].append({"stage": "passwords_and_tab_search", "visible": bool(app.overlay_form.Visible)})
                state["stage"] = 12
                return

            if st == 12:
                capture_form("11_passwords_tab_search", app.overlay_form)
                app.dismiss_overlay()
                # Verify App Icon category + live icon switching
                app.open_or_focus_internal("settings?section=icon")
                app.apply_updated_settings(app.storage.update_settings({"app_icon": "obsidian"}))
                report["steps"].append({"stage": "app_icon_live_switch", "app_icon": app.settings.get("app_icon")})
                state["stage"] = 13
                return

            if st == 13:
                capture_form("12_settings_app_icon")
                app.apply_updated_settings(app.storage.update_settings({"app_icon": "default"}))
                # Verify Save Media as JPEG end-to-end on a live data-URI image page
                img_html = (
                    'data:text/html,<body style="margin:0;background:#111">'
                    '<canvas id="c" width="240" height="160"></canvas>'
                    '<script>const ctx=document.getElementById("c").getContext("2d");'
                    'ctx.fillStyle="#2563eb";ctx.fillRect(0,0,240,160);'
                    'ctx.fillStyle="#fff";ctx.fillRect(40,40,160,80);</script></body>'
                )
                media_tab = app.create_tab(url=img_html, title="MediaTest", activate=True)
                state["media_tab"] = media_tab
                state["dl_before"] = len(app.downloads_manager.list_enriched(limit=20))
                state["stage"] = 14
                return

            if st == 14:
                from browser.media_save import save_media_at_point
                mt = state.get("media_tab")
                if mt is not None:
                    save_media_at_point(mt, client_x=80, client_y=60, media_kind="canvas")
                state["stage"] = 15
                return

            if st == 15:
                dl_after = app.downloads_manager.list_enriched(limit=20)
                jpg_saved = any(str(d.get("filename", "")).endswith(".jpg") and d.get("exists") for d in dl_after)
                if not jpg_saved:
                    report["errors"].append("Save media as JPEG did not record an existing .jpg in DownloadsManager")
                report["steps"].append({"stage": "save_media_jpg", "jpg_saved": jpg_saved, "downloads_count": len(dl_after)})
                app.open_or_focus_internal("settings?section=privacy")
                state["stage"] = 16
                return

            if st == 16:
                capture_form("13_settings_sponsorblock")
                app.open_or_focus_internal("taskmanager")
                # Verify multi-window tear-off on hidden desktop and close the detached window cleanly
                extra_tab = app.create_tab(url="lumen://downloads", activate=False, lazy=True)
                detached = app.window_manager.detach_tab_to_new_window(app, extra_tab.id, 120, 120)
                win_cnt = len(app.window_manager.windows)
                if detached is not None and detached is not app:
                    detached.form.Close()
                report["steps"].append({"stage": "multi_window_detach", "windows_peak": win_cnt, "windows_after": len(app.window_manager.windows)})
                report["ok"] = len(report["errors"]) == 0
                (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
                timer.Stop()
                app.form.Close()
        except Exception as exc:
            report["errors"].append(f"stage {state['stage']}: {exc}")
            (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            timer.Stop()
            app.form.Close()

    timer.Tick += step
    app.form.Shown += lambda s, e: timer.Start()


def main() -> int:
    setup_task_manager_identity()
    enable_dpi_awareness()
    _configure_logging()
    try:
        argv = sys.argv[1:]
        self_test_dir = sys.argv[2] if (len(sys.argv) >= 3 and sys.argv[1] == "--self-test") else None
        no_ipc = bool(self_test_dir) or ("--no-single-instance" in argv)

        if not no_ipc and try_forward_to_running_instance(argv):
            return 0

        launch = parse_launch_argv(argv)
        from browser.app import BrowserApp
        from System.Threading import ApartmentState, Thread, ThreadStart

        if self_test_dir:
            os.environ["LUMEN_SKIP_WELCOME"] = "1"
        err_box: list[BaseException] = []

        def _sta_entry() -> None:
            try:
                app = BrowserApp(
                    initial_urls=launch["urls"] if launch["urls"] else None,
                    restore_session=not bool(launch["urls"]),
                    enable_single_instance=not no_ipc,
                )
                if self_test_dir:
                    _run_self_test(app, self_test_dir)
                app.run()
            except BaseException as exc:
                logging.exception("Fatal STA UI error")
                err_box.append(exc)

        t = Thread(ThreadStart(_sta_entry))
        t.SetApartmentState(ApartmentState.STA)
        t.Start()
        while t.IsAlive:
            t.Join(200)
        if err_box:
            raise err_box[0]
        return 0
    except Exception:
        logging.exception("Fatal startup error")
        raise


if __name__ == "__main__":
    raise SystemExit(main())
