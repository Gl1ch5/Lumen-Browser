"""Capture fresh v7.0.0 README screenshots invisibly on an isolated Windows desktop (CreateDesktopW)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.test_hidden_gui import CREATE_NO_WINDOW, GENERIC_ALL, PROCESS_INFORMATION, STARTUPINFOW


def _run_capture_worker(out_dir: str) -> int:
    """Runs inside the hidden desktop process to populate demo data and capture PNG screenshots."""
    from browser.app import BrowserApp
    from browser.system.win32_process import setup_task_manager_identity
    from browser.win32_window import enable_dpi_awareness

    import System.Windows.Forms as WinForms
    from System.Drawing import Bitmap, Graphics, Imaging
    from System.Threading import ApartmentState, Thread, ThreadStart

    setup_task_manager_identity()
    enable_dpi_awareness()
    os.environ["LUMEN_SKIP_WELCOME"] = "1"

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    PW_RENDERFULLCONTENT = 0x00000002

    def capture(name: str, form: object) -> None:
        w = max(1, int(form.Width))
        h = max(1, int(form.Height))
        bmp = Bitmap(w, h)
        g = Graphics.FromImage(bmp)
        hdc = g.GetHdc()
        hwnd = int(form.Handle.ToInt64())
        user32.PrintWindow(wintypes.HWND(hwnd), ctypes.c_void_p(hdc.ToInt64()), PW_RENDERFULLCONTENT)
        g.ReleaseHdc(hdc)
        g.Dispose()
        bmp.Save(str(out / f"{name}.png"), Imaging.ImageFormat.Png)
        bmp.Dispose()

    err_box: list[BaseException] = []

    def _sta() -> None:
        try:
            app = BrowserApp(restore_session=False, enable_single_instance=False)
            app.storage.update_settings({"theme": "fluent", "color_mode": "dark", "newtab_bg_mode": "ambient"})
            app.apply_updated_settings(app.storage.get_settings())

            # Seed realistic demo data into temporary profile
            app.password_manager.upsert("https://github.com/login", "gl1ch5@github.com", "Lumen!Vault#2026", notes="GitHub main")
            app.password_manager.upsert("https://accounts.google.com", "user@gmail.com", "G00gle!Pass99", notes="Google Account")
            app.password_manager.upsert("https://grzxk.ru/lumen-sync", "lumen_user", "Sync!Vault42", notes="Lumen Cloud Sync")

            app.permissions_manager.set_decision("https://meet.google.com", "microphone", "allow")
            app.permissions_manager.set_decision("https://meet.google.com", "camera", "allow")
            app.permissions_manager.set_decision("https://news.example.com", "notifications", "deny")

            app.reading_list.add("https://developer.mozilla.org/en-US/docs/Web/API", "MDN Web APIs Reference")
            app.reading_list.add("https://github.com/Gl1ch5/Lumen-Browser", "Lumen Browser Repository")

            # Seed demo downloads using real icon.png and a sample text/pdf file
            demo_dir = Path(os.environ["LUMEN_DATA_DIR"]) / "demo_dl"
            demo_dir.mkdir(parents=True, exist_ok=True)
            img_dst = demo_dir / "Lumen_Screenshot_2026.png"
            shutil.copy2(ROOT / "assets" / "icon.png", img_dst)
            note_dst = demo_dir / "ReleaseNotes_v7.0.0.md"
            note_dst.write_text("# Lumen Browser v7.0.0\n\n- Windows Setup.exe Installer\n- Auto-Updater (GitHub Releases)\n- DPAPI + AES-256-GCM Password Manager\n- Multi-Window & Tab Tear-Off\n- Crash Recovery (scroll + forms)\n", encoding="utf-8")
            pdf_dst = demo_dir / "Lumen_Architecture_Guide.pdf"
            pdf_dst.write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n%%EOF\n")

            now = time.time()
            app.storage.upsert_download("dl_img", "https://github.com/Gl1ch5/Lumen-Browser/icon.png", img_dst.name, str(img_dst), img_dst.stat().st_size, img_dst.stat().st_size, "completed", now - 20, now - 19)
            app.storage.upsert_download("dl_pdf", "https://github.com/Gl1ch5/Lumen-Browser/guide.pdf", pdf_dst.name, str(pdf_dst), 184200, 184200, "completed", now - 60, now - 58)
            app.storage.upsert_download("dl_md", "https://github.com/Gl1ch5/Lumen-Browser/notes.md", note_dst.name, str(note_dst), note_dst.stat().st_size, note_dst.stat().st_size, "completed", now - 120, now - 119)
            app.storage.upsert_download("dl_setup", "https://github.com/Gl1ch5/Lumen-Browser/releases/download/v7.0.0/LumenBrowserSetup.exe", "LumenBrowserSetup.exe", str(demo_dir / "LumenBrowserSetup.exe"), 27990000, 27990000, "completed", now - 240, now - 230)

            # Wait slightly on home so cached favicons finish first-time disk fetch before screenshot
            state = {"stage": 0, "t0": time.time(), "home_wait": 0}
            timer = WinForms.Timer()
            timer.Interval = 950

            def tick(sender, e):
                st = state["stage"]
                try:
                    if st == 0:
                        if not app._chrome_ready or not app.active_tab or not app.active_tab._ready:
                            if time.time() - state["t0"] > 20:
                                timer.Stop()
                                app.form.Close()
                            return
                        # Create a few background tabs for realistic tab strip
                        app.create_tab("lumen://passwords", title="Пароли", activate=False, lazy=True)
                        app.create_tab("lumen://downloads", title="Загрузки", activate=False, lazy=True)
                        app.create_tab("lumen://settings?section=system", title="Настройки", activate=False, lazy=True)
                        state["stage"] = 1
                        return

                    if st == 1:
                        if state["home_wait"] < 2:
                            state["home_wait"] += 1
                            return
                        capture("home", app.form)
                        app.open_or_focus_internal("passwords")
                        state["stage"] = 2
                        return

                    if st == 2:
                        capture("passwords", app.form)
                        app.open_or_focus_internal("downloads")
                        state["stage"] = 3
                        return

                    if st == 3:
                        # Trigger inline preview of the release notes file on Downloads page
                        if app.active_tab and app.active_tab.core is not None:
                            app.active_tab.core.ExecuteScriptAsync("document.querySelector('[data-preview=\"dl_img\"]')?.click();")
                        state["stage"] = 4
                        return

                    if st == 4:
                        capture("downloads", app.form)
                        app.open_or_focus_internal("settings?section=system")
                        state["stage"] = 5
                        return

                    if st == 5:
                        capture("settings_system", app.form)
                        app.open_or_focus_internal("settings")
                        state["stage"] = 6
                        return

                    if st == 6:
                        capture("settings", app.form)
                        app.open_or_focus_internal("taskmanager")
                        state["stage"] = 7
                        return

                    if st == 7:
                        capture("taskmanager", app.form)
                        app.open_or_focus_internal("welcome")
                        state["stage"] = 8
                        return

                    if st == 8:
                        capture("welcome", app.form)
                        app.show_overlay("menu")
                        state["stage"] = 9
                        return

                    if st == 9:
                        capture("menu", app.overlay_form)
                        app.dismiss_overlay()
                        app.show_overlay("tools")
                        state["stage"] = 10
                        return

                    if st == 10:
                        capture("tools", app.overlay_form)
                        app.dismiss_overlay()
                        app.show_overlay("tab_search")
                        state["stage"] = 11
                        return

                    if st == 11:
                        capture("tab_search", app.overlay_form)
                        app.dismiss_overlay()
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
                                "selectionText": "Lumen Browser",
                                "translated": False,
                                "translateBlocked": False,
                                "targetLang": "ru",
                            },
                            anchor={"screen_x": 380, "screen_y": 240},
                        )
                        state["stage"] = 12
                        return

                    if st == 12:
                        capture("context_menu", app.overlay_form)
                        app.dismiss_overlay()
                        timer.Stop()
                        app.form.Close()
                except Exception as exc:
                    err_box.append(exc)
                    timer.Stop()
                    app.form.Close()

            timer.Tick += tick
            app.form.Shown += lambda s, e: timer.Start()
            app.run()
        except BaseException as exc:
            err_box.append(exc)

    t = Thread(ThreadStart(_sta))
    t.SetApartmentState(ApartmentState.STA)
    t.Start()
    while t.IsAlive:
        t.Join(200)
    if err_box:
        raise err_box[0]
    return 0


def _capture_setup_window(out_dir: str) -> int:
    """Capture Setup.exe GUI screenshot inside the hidden desktop."""
    import clr
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    import System.Windows.Forms as WinForms
    from System.Drawing import Bitmap, Color, Font, FontStyle, Graphics, Icon, Imaging, Point, Size
    from browser import APP_NAME, __version__
    from browser.system.windows_integration import get_default_install_dir

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    PW_RENDERFULLCONTENT = 0x00000002
    WinForms.Application.EnableVisualStyles()

    form = WinForms.Form()
    form.Text = f"Установка {APP_NAME} v{__version__}"
    form.Size = Size(480, 410)
    form.FormBorderStyle = WinForms.FormBorderStyle.FixedDialog
    form.MaximizeBox = False
    form.StartPosition = WinForms.FormStartPosition.CenterScreen
    form.BackColor = Color.FromArgb(24, 24, 27)
    form.ForeColor = Color.FromArgb(244, 244, 245)
    ico_path = ROOT / "assets" / "icon.ico"
    if ico_path.is_file():
        form.Icon = Icon(str(ico_path))

    f_title = Font("Segoe UI", 14.0, FontStyle.Bold)
    f_body = Font("Segoe UI", 9.5, FontStyle.Regular)

    lbl_title = WinForms.Label()
    lbl_title.Text = f"{APP_NAME} {__version__}"
    lbl_title.Font = f_title
    lbl_title.Location = Point(24, 20)
    lbl_title.AutoSize = True
    form.Controls.Add(lbl_title)

    lbl_sub = WinForms.Label()
    lbl_sub.Text = "Установка без прав администратора · Быстрый запуск и единая группа RAM в Диспетчере задач"
    lbl_sub.Font = f_body
    lbl_sub.ForeColor = Color.FromArgb(161, 161, 170)
    lbl_sub.Location = Point(24, 52)
    lbl_sub.Size = Size(424, 34)
    form.Controls.Add(lbl_sub)

    lbl_dir = WinForms.Label()
    lbl_dir.Text = "Папка установки:"
    lbl_dir.Font = f_body
    lbl_dir.Location = Point(24, 94)
    lbl_dir.AutoSize = True
    form.Controls.Add(lbl_dir)

    txt_dir = WinForms.TextBox()
    txt_dir.Text = r"C:\Users\User\AppData\Local\Programs\LumenBrowser"
    txt_dir.Font = f_body
    txt_dir.Location = Point(24, 116)
    txt_dir.Size = Size(340, 24)
    txt_dir.BackColor = Color.FromArgb(36, 36, 40)
    txt_dir.ForeColor = Color.FromArgb(244, 244, 245)
    txt_dir.BorderStyle = WinForms.BorderStyle.FixedSingle
    txt_dir.TabStop = False
    form.Controls.Add(txt_dir)

    btn_browse = WinForms.Button()
    btn_browse.Text = "Обзор..."
    btn_browse.Font = f_body
    btn_browse.Location = Point(372, 115)
    btn_browse.Size = Size(76, 26)
    btn_browse.FlatStyle = WinForms.FlatStyle.Flat
    btn_browse.BackColor = Color.FromArgb(44, 44, 50)
    form.Controls.Add(btn_browse)

    for text, y in (
        ("Сделать браузером по умолчанию (http, https, HTML, PDF)", 154),
        ("Создать ярлык в меню Пуск", 182),
        ("Создать ярлык на рабочем столе", 210),
        ("Запускать Lumen Browser при входе в Windows (автозапуск)", 238),
        ("Запустить Lumen Browser после установки", 266),
    ):
        cb = WinForms.CheckBox()
        cb.Text = text
        cb.Font = f_body
        cb.Checked = True
        cb.Location = Point(24, y)
        cb.Size = Size(424, 24)
        form.Controls.Add(cb)

    bar = WinForms.ProgressBar()
    bar.Location = Point(24, 304)
    bar.Size = Size(424, 14)
    bar.Value = 100
    form.Controls.Add(bar)

    lbl_status = WinForms.Label()
    lbl_status.Text = "Готово к установке"
    lbl_status.Font = f_body
    lbl_status.ForeColor = Color.FromArgb(161, 161, 170)
    lbl_status.Location = Point(24, 326)
    lbl_status.Size = Size(290, 24)
    form.Controls.Add(lbl_status)

    btn_install = WinForms.Button()
    btn_install.Text = "Установить"
    btn_install.Font = f_body
    btn_install.Location = Point(332, 322)
    btn_install.Size = Size(116, 32)
    btn_install.FlatStyle = WinForms.FlatStyle.Flat
    btn_install.BackColor = Color.FromArgb(37, 99, 235)
    btn_install.ForeColor = Color.White
    form.Controls.Add(btn_install)

    t = WinForms.Timer()
    t.Interval = 500

    def _snap(s, e):
        t.Stop()
        bmp = Bitmap(int(form.Width), int(form.Height))
        g = Graphics.FromImage(bmp)
        hdc = g.GetHdc()
        user32.PrintWindow(wintypes.HWND(int(form.Handle.ToInt64())), ctypes.c_void_p(hdc.ToInt64()), PW_RENDERFULLCONTENT)
        g.ReleaseHdc(hdc)
        g.Dispose()
        bmp.Save(str(Path(out_dir) / "setup_installer.png"), Imaging.ImageFormat.Png)
        bmp.Dispose()
        form.Close()

    t.Tick += _snap
    form.Shown += lambda s, e: t.Start()
    WinForms.Application.Run(form)
    return 0


def launch_on_hidden_desktop(worker_flag: str, out_dir: str) -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    user32.CloseDesktop.restype = wintypes.BOOL

    desk_name = "LumenReadmeShotDesk"
    hdesk = user32.CreateDesktopW(desk_name, None, None, 0, GENERIC_ALL, None)
    assert hdesk, f"CreateDesktopW failed: {ctypes.get_last_error()}"
    temp_profile = tempfile.mkdtemp(prefix="lumen_shot_profile_")
    os.environ["LUMEN_DATA_DIR"] = temp_profile

    try:
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        si.lpDesktop = f"WinSta0\\{desk_name}"
        pi = PROCESS_INFORMATION()
        cmd = f'"{sys.executable}" "{Path(__file__).resolve()}" {worker_flag} "{out_dir}"'
        ok = kernel32.CreateProcessW(
            None, ctypes.create_unicode_buffer(cmd), None, None, False, CREATE_NO_WINDOW, None, str(ROOT), ctypes.byref(si), ctypes.byref(pi)
        )
        assert ok, f"CreateProcessW failed: {ctypes.get_last_error()}"
        try:
            wait = kernel32.WaitForSingleObject(pi.hProcess, 60000)
            if wait != 0:
                kernel32.TerminateProcess(pi.hProcess, 1)
                raise TimeoutError(f"Capture worker {worker_flag} timed out")
            code = wintypes.DWORD()
            kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
            assert code.value == 0, f"Worker {worker_flag} exited with {code.value}"
        finally:
            kernel32.CloseHandle(pi.hThread)
            kernel32.CloseHandle(pi.hProcess)
    finally:
        user32.CloseDesktop(hdesk)
        os.environ.pop("LUMEN_DATA_DIR", None)
        shutil.rmtree(temp_profile, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--worker-browser":
        raise SystemExit(_run_capture_worker(sys.argv[2]))
    if len(sys.argv) >= 3 and sys.argv[1] == "--worker-setup":
        raise SystemExit(_capture_setup_window(sys.argv[2]))

    target = str(ROOT / "docs" / "screenshots")
    os.makedirs(target, exist_ok=True)
    launch_on_hidden_desktop("--worker-browser", target)
    launch_on_hidden_desktop("--worker-setup", target)
    print("CAPTURED:", sorted(p.name for p in Path(target).glob("*.png")))
