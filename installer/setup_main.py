"""Lumen Browser Windows Installer (Setup.exe) — GUI & silent/update/uninstall CLI modes.

Installs the --onedir LumenBrowser build into %LOCALAPPDATA%\\Programs\\LumenBrowser so Windows
Task Manager groups LumenBrowser.exe and all child msedgewebview2.exe processes under a single
'Lumen Browser' row showing total combined RAM, registers http/https/.html/.pdf defaults, creates
Start Menu / Desktop shortcuts, and configures Windows logon autostart.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import APP_NAME, __version__
from browser.system.win32_process import is_pid_alive
from browser.system.windows_integration import (
    create_desktop_shortcut,
    create_start_menu_shortcut,
    get_default_install_dir,
    open_windows_default_apps_settings,
    register_as_browser,
    register_uninstall_entry,
    remove_shortcuts,
    set_autostart_enabled,
    unregister_browser,
    unregister_uninstall_entry,
)


def _bundle_base_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return ROOT


def find_payload_source() -> tuple[str, Path] | None:
    """Locate bundled payload.zip or nearby dist_app/LumenBrowser folder."""
    base = _bundle_base_dir()
    candidates = [
        base / "payload.zip",
        ROOT / "build" / "payload.zip",
        Path(sys.executable).resolve().parent / "payload.zip",
    ]
    for p in candidates:
        if p.is_file():
            return ("zip", p)

    dir_candidates = [
        ROOT / "dist_app" / "LumenBrowser",
        ROOT / "dist" / "LumenBrowser",
    ]
    for d in dir_candidates:
        if (d / "LumenBrowser.exe").is_file():
            return ("dir", d)
    return None


def wait_for_pid_exit(pid: int, timeout_sec: float = 25.0) -> None:
    if not pid or pid <= 0:
        return
    deadline = time.time() + timeout_sec
    while time.time() < deadline and is_pid_alive(pid):
        time.sleep(0.2)
    time.sleep(0.3)


def perform_install(
    install_dir: Path,
    register_default: bool = True,
    start_menu: bool = True,
    desktop: bool = True,
    autostart: bool = True,
    open_default_ui: bool = False,
    wait_pid: int = 0,
    on_progress: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    """Extract Lumen Browser files, register Windows defaults/shortcuts/autostart/uninstall."""
    def _step(pct: int, msg: str) -> None:
        if on_progress:
            on_progress(pct, msg)

    if wait_pid:
        _step(5, "Ожидание закрытия Lumen Browser...")
        wait_for_pid_exit(wait_pid)

    src = find_payload_source()
    if src is None:
        return {"ok": False, "error": "Не найден пакет установки (payload.zip или dist_app/LumenBrowser)"}

    kind, src_path = src
    install_dir = install_dir.resolve()
    install_dir.mkdir(parents=True, exist_ok=True)

    _step(15, "Копирование файлов Lumen Browser...")
    if kind == "zip":
        with zipfile.ZipFile(src_path, "r") as zf:
            members = zf.infolist()
            total = max(1, len(members))
            for idx, m in enumerate(members, 1):
                zf.extract(m, install_dir)
                if idx % 20 == 0 or idx == total:
                    pct = 15 + int((idx / total) * 55)
                    _step(pct, f"Распаковка ({idx}/{total})...")
    else:
        files = [p for p in src_path.rglob("*") if p.is_file()]
        total = max(1, len(files))
        for idx, f in enumerate(files, 1):
            rel = f.relative_to(src_path)
            dst = install_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
            if idx % 15 == 0 or idx == total:
                pct = 15 + int((idx / total) * 55)
                _step(pct, f"Копирование ({idx}/{total})...")

    exe_path = install_dir / "LumenBrowser.exe"
    if not exe_path.is_file():
        return {"ok": False, "error": f"Не найден {exe_path} после распаковки"}

    # Copy this installer as Uninstall.exe inside install_dir if frozen
    uninstall_cmd = f'"{sys.executable}" --uninstall --dir="{install_dir}"'
    if getattr(sys, "frozen", False):
        uninst_copy = install_dir / "LumenUninstall.exe"
        try:
            if Path(sys.executable).resolve() != uninst_copy.resolve():
                shutil.copy2(sys.executable, uninst_copy)
            uninstall_cmd = f'"{uninst_copy}" --uninstall --dir="{install_dir}"'
        except Exception:
            pass

    _step(76, "Регистрация в Windows (http, https, HTML, PDF)...")
    if register_default:
        register_as_browser(str(exe_path))

    _step(84, "Создание ярлыков...")
    if start_menu:
        create_start_menu_shortcut(str(exe_path))
    if desktop:
        create_desktop_shortcut(str(exe_path))

    _step(90, "Настройка автозапуска и записи удаления...")
    set_autostart_enabled(bool(autostart), exe_path=str(exe_path))

    total_kb = sum(p.stat().st_size for p in install_dir.rglob("*") if p.is_file()) // 1024
    register_uninstall_entry(
        install_dir=install_dir,
        exe_path=exe_path,
        uninstaller_cmd=uninstall_cmd,
        version=__version__,
        estimated_kb=max(1024, int(total_kb)),
    )

    if register_default and open_default_ui:
        open_windows_default_apps_settings()

    _step(100, "Установка завершена")
    return {"ok": True, "exe_path": str(exe_path), "install_dir": str(install_dir)}


def perform_uninstall(install_dir: Path, purge_data: bool = False) -> dict[str, Any]:
    """Remove shortcuts, registry keys, autostart, and installation directory."""
    set_autostart_enabled(False)
    unregister_browser()
    unregister_uninstall_entry()
    remove_shortcuts()

    install_dir = install_dir.resolve()
    if install_dir.is_dir():
        # If running from inside install_dir (LumenUninstall.exe), schedule self-delete after exit
        me = Path(sys.executable).resolve() if getattr(sys, "frozen", False) else None
        if me and str(me).lower().startswith(str(install_dir).lower()):
            ps = (
                f"Start-Sleep -Milliseconds 900; "
                f"Remove-Item -LiteralPath '{str(install_dir).replace(chr(39), chr(39)*2)}' -Recurse -Force -ErrorAction SilentlyContinue"
            )
            subprocess.Popen(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                creationflags=0x08000000 | 0x00000008,
                close_fds=True,
            )
        else:
            shutil.rmtree(install_dir, ignore_errors=True)

    if purge_data:
        from browser.paths import get_data_dir

        shutil.rmtree(get_data_dir(), ignore_errors=True)

    return {"ok": True}


def _launch_browser(exe_path: str) -> None:
    try:
        subprocess.Popen([exe_path], creationflags=0x01000000 | 0x00000200 | 0x00000008, close_fds=True)
    except OSError:
        try:
            subprocess.Popen([exe_path], creationflags=0x00000200 | 0x00000008, close_fds=True)
        except Exception:
            pass
    except Exception:
        pass


def run_gui_installer(args: argparse.Namespace) -> int:
    try:
        import clr
    except Exception:
        os.environ["PYTHONNET_RUNTIME"] = "coreclr"
        import clr

    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")

    import System.Windows.Forms as WinForms
    from System import Action
    from System.Drawing import Color, Font, FontStyle, Icon, Point, Size

    WinForms.Application.EnableVisualStyles()

    form = WinForms.Form()
    form.Text = f"Установка {APP_NAME} v{__version__}"
    form.Size = Size(480, 410)
    form.FormBorderStyle = WinForms.FormBorderStyle.FixedDialog
    form.MaximizeBox = False
    form.StartPosition = WinForms.FormStartPosition.CenterScreen
    form.BackColor = Color.FromArgb(24, 24, 27)
    form.ForeColor = Color.FromArgb(244, 244, 245)

    ico_path = _bundle_base_dir() / "assets" / "icon.ico"
    if ico_path.is_file():
        try:
            form.Icon = Icon(str(ico_path))
        except Exception:
            pass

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
    txt_dir.Text = str(Path(args.dir) if args.dir else get_default_install_dir())
    txt_dir.Font = f_body
    txt_dir.Location = Point(24, 116)
    txt_dir.Size = Size(340, 24)
    txt_dir.BackColor = Color.FromArgb(36, 36, 40)
    txt_dir.ForeColor = Color.FromArgb(244, 244, 245)
    txt_dir.BorderStyle = WinForms.BorderStyle.FixedSingle
    form.Controls.Add(txt_dir)

    btn_browse = WinForms.Button()
    btn_browse.Text = "Обзор..."
    btn_browse.Font = f_body
    btn_browse.Location = Point(372, 115)
    btn_browse.Size = Size(76, 26)
    btn_browse.FlatStyle = WinForms.FlatStyle.Flat
    btn_browse.BackColor = Color.FromArgb(44, 44, 50)

    def _on_browse(s: Any, e: Any) -> None:
        dlg = WinForms.FolderBrowserDialog()
        dlg.SelectedPath = txt_dir.Text
        if dlg.ShowDialog() == WinForms.DialogResult.OK:
            txt_dir.Text = dlg.SelectedPath

    btn_browse.Click += _on_browse
    form.Controls.Add(btn_browse)

    def _mk_chk(text: str, y: int, checked: bool = True) -> WinForms.CheckBox:
        cb = WinForms.CheckBox()
        cb.Text = text
        cb.Font = f_body
        cb.Checked = checked
        cb.Location = Point(24, y)
        cb.Size = Size(424, 24)
        form.Controls.Add(cb)
        return cb

    chk_default = _mk_chk("Сделать браузером по умолчанию (http, https, HTML, PDF)", 154, True)
    chk_start = _mk_chk("Создать ярлык в меню Пуск", 182, True)
    chk_desk = _mk_chk("Создать ярлык на рабочем столе", 210, True)
    chk_auto = _mk_chk("Запускать Lumen Browser при входе в Windows (автозапуск)", 238, True)
    chk_launch = _mk_chk("Запустить Lumen Browser после установки", 266, True)

    bar = WinForms.ProgressBar()
    bar.Location = Point(24, 304)
    bar.Size = Size(424, 14)
    bar.Minimum = 0
    bar.Maximum = 100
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

    def _start_install(s: Any, e: Any) -> None:
        btn_install.Enabled = False
        target = Path(txt_dir.Text.strip() or str(get_default_install_dir()))

        def _prog(pct: int, msg: str) -> None:
            def _u() -> None:
                bar.Value = max(0, min(100, int(pct)))
                lbl_status.Text = msg
            form.BeginInvoke(Action(_u))

        def _worker() -> None:
            try:
                res = perform_install(
                    install_dir=target,
                    register_default=bool(chk_default.Checked),
                    start_menu=bool(chk_start.Checked),
                    desktop=bool(chk_desk.Checked),
                    autostart=bool(chk_auto.Checked),
                    open_default_ui=bool(chk_default.Checked),
                    wait_pid=int(args.wait_pid or 0),
                    on_progress=_prog,
                )
            except Exception as exc:
                # Without this the worker thread dies silently and the UI hangs
                # forever on "Установка..." with the button disabled.
                res = {"ok": False, "error": f"Ошибка установки: {exc}"}

            def _done() -> None:
                if res.get("ok"):
                    lbl_status.Text = "Установка завершена"
                    if chk_launch.Checked:
                        _launch_browser(res["exe_path"])
                    form.Close()
                else:
                    btn_install.Enabled = True
                    lbl_status.Text = str(res.get("error") or "Ошибка установки")
                    WinForms.MessageBox.Show(lbl_status.Text, APP_NAME)

            form.BeginInvoke(Action(_done))

        threading.Thread(target=_worker, daemon=True).start()

    btn_install.Click += _start_install
    WinForms.Application.Run(form)
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=f"{APP_NAME} Installer", prefix_chars="-/")
    p.add_argument("--silent", "/S", action="store_true", help="Silent installation without GUI")
    p.add_argument("--update", action="store_true", help="Silent in-place update mode")
    p.add_argument("--uninstall", action="store_true", help="Uninstall Lumen Browser")
    p.add_argument("--purge-data", action="store_true", help="Also delete user profile data on uninstall")
    p.add_argument("--dir", default="", help="Target installation directory")
    p.add_argument("--wait-pid", type=int, default=0, help="Wait for given PID to exit before copying")
    p.add_argument("--autostart", dest="autostart", action="store_true", default=True)
    p.add_argument("--no-autostart", dest="autostart", action="store_false")
    p.add_argument("--default-browser", dest="default_browser", action="store_true", default=True)
    p.add_argument("--no-default-browser", dest="default_browser", action="store_false")
    p.add_argument("--no-shortcuts", action="store_true", default=False)
    p.add_argument("--launch", action="store_true", default=False)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    target_dir = Path(args.dir) if args.dir else get_default_install_dir()

    if args.uninstall:
        perform_uninstall(target_dir, purge_data=bool(args.purge_data))
        return 0

    if args.silent or args.update:
        res = perform_install(
            install_dir=target_dir,
            register_default=bool(args.default_browser),
            start_menu=not bool(args.no_shortcuts),
            desktop=not bool(args.no_shortcuts) and not bool(args.update),
            autostart=bool(args.autostart),
            open_default_ui=False,
            wait_pid=int(args.wait_pid or 0),
        )
        if not res.get("ok"):
            print(res.get("error"), file=sys.stderr)
            return 1
        if args.launch:
            _launch_browser(res["exe_path"])
        return 0

    return run_gui_installer(args)


if __name__ == "__main__":
    raise SystemExit(main())
