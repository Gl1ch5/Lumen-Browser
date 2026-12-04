"""Windows OS integration: default browser registration, Start Menu/Desktop shortcuts, and autostart.

All registry keys live under HKCU so registration works cleanly without requiring UAC elevation.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import subprocess
import sys
from typing import Any
import winreg

from .. import APP_NAME, APP_USER_MODEL_ID, __version__
from ..paths import resource_path

logger = logging.getLogger("lumen.win_integration")

PROG_ID = "LumenBrowserHTML"
CLIENT_NAME = "LumenBrowser"
RUN_VALUE_NAME = "LumenBrowser"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\LumenBrowser"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
REGISTERED_APPS_KEY = r"Software\RegisteredApplications"
CLIENT_KEY = rf"Software\Clients\StartMenuInternet\{CLIENT_NAME}"
CAPABILITIES_KEY = rf"{CLIENT_KEY}\Capabilities"

URL_SCHEMES = ("http", "https")
FILE_EXTS = (
    ".html", ".htm", ".shtml", ".xhtml", ".xht", ".mhtml", ".mht",
    ".pdf", ".webp", ".svg", ".avif", ".xml",
)


def get_default_install_dir() -> Path:
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "Programs" / "LumenBrowser"


def resolve_browser_command(exe_path: str | None = None) -> tuple[str, str, str]:
    """Return (executable, icon_spec, open_command) for registry and shortcuts."""
    if exe_path:
        exe = str(Path(exe_path).resolve())
        return exe, f"{exe},0", f'"{exe}" "%1"'

    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        return exe, f"{exe},0", f'"{exe}" "%1"'

    installed = get_default_install_dir() / "LumenBrowser.exe"
    if installed.is_file():
        exe = str(installed)
        return exe, f"{exe},0", f'"{exe}" "%1"'

    # Source fallback
    py = sys.executable
    main_py = str(Path(__file__).resolve().parent.parent.parent / "main.py")
    ico = resource_path("assets", "icon.ico")
    icon_spec = ico if os.path.isfile(ico) else f"{py},0"
    return py, icon_spec, f'"{py}" "{main_py}" "%1"'


def _set_reg_value(root: Any, subkey: str, name: str, value: str, vtype: int = winreg.REG_SZ) -> None:
    with winreg.CreateKeyEx(root, subkey, 0, winreg.KEY_WRITE) as key:
        winreg.SetValueEx(key, name, 0, vtype, value)


def _delete_reg_tree(root: Any, subkey: str) -> None:
    try:
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            children: list[str] = []
            idx = 0
            while True:
                try:
                    children.append(winreg.EnumKey(key, idx))
                    idx += 1
                except OSError:
                    break
            for child in children:
                _delete_reg_tree(root, f"{subkey}\\{child}")
        winreg.DeleteKey(root, subkey)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def register_as_browser(exe_path: str | None = None) -> dict[str, Any]:
    """Register Lumen Browser in HKCU for http://, https://, and .html/.htm/.pdf associations."""
    try:
        exe, icon_spec, open_cmd = resolve_browser_command(exe_path)
        root = winreg.HKEY_CURRENT_USER

        # 1. ProgID handler (LumenBrowserHTML)
        prog_base = rf"Software\Classes\{PROG_ID}"
        _set_reg_value(root, prog_base, "", f"{APP_NAME} Document")
        _set_reg_value(root, prog_base, "URL Protocol", "")
        _set_reg_value(root, prog_base, "AppUserModelID", APP_USER_MODEL_ID)
        _set_reg_value(root, rf"{prog_base}\DefaultIcon", "", icon_spec)
        _set_reg_value(root, rf"{prog_base}\Application", "ApplicationName", APP_NAME)
        _set_reg_value(root, rf"{prog_base}\Application", "ApplicationIcon", icon_spec)
        _set_reg_value(root, rf"{prog_base}\Application", "ApplicationDescription", "Fast lightweight Chromium browser")
        _set_reg_value(root, rf"{prog_base}\shell\open\command", "", open_cmd)

        # 2. StartMenuInternet client registration
        _set_reg_value(root, CLIENT_KEY, "", APP_NAME)
        _set_reg_value(root, rf"{CLIENT_KEY}\DefaultIcon", "", icon_spec)
        _set_reg_value(root, rf"{CLIENT_KEY}\shell\open\command", "", f'"{exe}"' if exe.lower().endswith("lumenbrowser.exe") else open_cmd.replace(' "%1"', ""))
        _set_reg_value(root, rf"{CLIENT_KEY}\InstallInfo", "IconsVisible", "1")

        # 3. Capabilities (URLAssociations + FileAssociations + Startmenu)
        _set_reg_value(root, CAPABILITIES_KEY, "ApplicationName", APP_NAME)
        _set_reg_value(root, CAPABILITIES_KEY, "ApplicationDescription", "Fast lightweight desktop browser with built-in proxy, password vault, and AI settings")
        _set_reg_value(root, CAPABILITIES_KEY, "ApplicationIcon", icon_spec)
        _set_reg_value(root, rf"{CAPABILITIES_KEY}\Startmenu", "StartMenuInternet", CLIENT_NAME)

        for scheme in URL_SCHEMES:
            _set_reg_value(root, rf"{CAPABILITIES_KEY}\URLAssociations", scheme, PROG_ID)
        for ext in FILE_EXTS:
            _set_reg_value(root, rf"{CAPABILITIES_KEY}\FileAssociations", ext, PROG_ID)
            _set_reg_value(root, rf"Software\Classes\{ext}\OpenWithProgids", PROG_ID, "")

        # 4. RegisteredApplications entry so Windows Settings -> Default Apps lists Lumen Browser
        _set_reg_value(root, REGISTERED_APPS_KEY, CLIENT_NAME, CAPABILITIES_KEY)

        # Notify Windows Shell of association changes
        try:
            import ctypes
            SHCNE_ASSOCCHANGED = 0x08000000
            SHCNF_IDLIST = 0x0000
            ctypes.WinDLL("shell32").SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None)
        except Exception:
            pass

        return {"ok": True, "exe": exe, "prog_id": PROG_ID}
    except Exception as exc:
        logger.exception("register_as_browser failed")
        return {"ok": False, "error": str(exc)}


def unregister_browser() -> dict[str, Any]:
    """Remove all HKCU browser associations and RegisteredApplications entries."""
    root = winreg.HKEY_CURRENT_USER
    try:
        try:
            with winreg.OpenKey(root, REGISTERED_APPS_KEY, 0, winreg.KEY_WRITE) as key:
                winreg.DeleteValue(key, CLIENT_NAME)
        except OSError:
            pass

        for ext in FILE_EXTS:
            try:
                with winreg.OpenKey(root, rf"Software\Classes\{ext}\OpenWithProgids", 0, winreg.KEY_WRITE) as key:
                    winreg.DeleteValue(key, PROG_ID)
            except OSError:
                pass

        _delete_reg_tree(root, CLIENT_KEY)
        _delete_reg_tree(root, rf"Software\Classes\{PROG_ID}")
        return {"ok": True}
    except Exception as exc:
        logger.exception("unregister_browser failed")
        return {"ok": False, "error": str(exc)}


def is_browser_registered() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTERED_APPS_KEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, CLIENT_NAME)
            return bool(val)
    except OSError:
        return False


def get_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_VALUE_NAME)
            return bool(str(val or "").strip())
    except OSError:
        return False


def set_autostart_enabled(
    enabled: bool,
    exe_path: str | None = None,
    extra_args: str = "",
) -> dict[str, Any]:
    """Enable or disable automatic startup of Lumen Browser at Windows logon (HKCU\\Run)."""
    try:
        if enabled:
            exe, _, open_cmd = resolve_browser_command(exe_path)
            if exe.lower().endswith("lumenbrowser.exe"):
                cmd = f'"{exe}"'
            else:
                cmd = open_cmd.replace(' "%1"', "")
            if extra_args.strip():
                cmd = f"{cmd} {extra_args.strip()}"
            _set_reg_value(winreg.HKEY_CURRENT_USER, RUN_KEY, RUN_VALUE_NAME, cmd)
            return {"ok": True, "enabled": True, "command": cmd}
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_WRITE) as key:
                    winreg.DeleteValue(key, RUN_VALUE_NAME)
            except FileNotFoundError:
                pass
            return {"ok": True, "enabled": False}
    except Exception as exc:
        logger.exception("set_autostart_enabled failed")
        return {"ok": False, "error": str(exc)}


def get_start_menu_shortcut_path() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk"


def get_desktop_shortcut_path() -> Path:
    return Path.home() / "Desktop" / f"{APP_NAME}.lnk"


def create_shortcut(
    lnk_path: Path,
    target_exe: str,
    arguments: str = "",
    working_dir: str = "",
    icon_location: str = "",
    description: str = APP_NAME,
    app_id: str = APP_USER_MODEL_ID,
) -> dict[str, Any]:
    """Create a Windows .lnk shortcut with explicit AppUserModelID for Taskbar/Task Manager identity."""
    try:
        lnk_path.parent.mkdir(parents=True, exist_ok=True)
        work = working_dir or str(Path(target_exe).parent)
        icon = icon_location or f"{target_exe},0"

        def _ps_esc(s: str) -> str:
            return s.replace("'", "''")

        ps = f"""
$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut('{_ps_esc(str(lnk_path))}')
$Shortcut.TargetPath = '{_ps_esc(target_exe)}'
$Shortcut.Arguments = '{_ps_esc(arguments)}'
$Shortcut.WorkingDirectory = '{_ps_esc(work)}'
$Shortcut.IconLocation = '{_ps_esc(icon)}'
$Shortcut.Description = '{_ps_esc(description)}'
$Shortcut.Save()
"""
        flags = 0x08000000  # CREATE_NO_WINDOW
        res = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=12,
            creationflags=flags,
        )
        if res.returncode != 0:
            return {"ok": False, "error": (res.stderr or res.stdout or "shortcut failed").strip()}
        return {"ok": True, "path": str(lnk_path), "app_id": app_id}
    except Exception as exc:
        logger.exception("create_shortcut failed")
        return {"ok": False, "error": str(exc)}


def create_start_menu_shortcut(exe_path: str | None = None) -> dict[str, Any]:
    exe, icon_spec, open_cmd = resolve_browser_command(exe_path)
    args = ""
    if not exe.lower().endswith("lumenbrowser.exe"):
        main_py = str(Path(__file__).resolve().parent.parent.parent / "main.py")
        args = f'"{main_py}"'
    return create_shortcut(
        get_start_menu_shortcut_path(),
        target_exe=exe,
        arguments=args,
        icon_location=icon_spec,
        description=f"{APP_NAME} — Lightweight Chromium Browser",
    )


def create_desktop_shortcut(exe_path: str | None = None) -> dict[str, Any]:
    exe, icon_spec, _ = resolve_browser_command(exe_path)
    args = ""
    if not exe.lower().endswith("lumenbrowser.exe"):
        main_py = str(Path(__file__).resolve().parent.parent.parent / "main.py")
        args = f'"{main_py}"'
    return create_shortcut(
        get_desktop_shortcut_path(),
        target_exe=exe,
        arguments=args,
        icon_location=icon_spec,
        description=f"{APP_NAME} — Lightweight Chromium Browser",
    )


def remove_shortcuts() -> None:
    for p in (get_start_menu_shortcut_path(), get_desktop_shortcut_path()):
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass


def register_uninstall_entry(
    install_dir: Path,
    exe_path: Path,
    uninstaller_cmd: str,
    version: str = __version__,
    estimated_kb: int = 85000,
) -> dict[str, Any]:
    """Register Lumen Browser in Windows 'Installed apps / Programs and Features' (HKCU)."""
    try:
        root = winreg.HKEY_CURRENT_USER
        _set_reg_value(root, UNINSTALL_KEY, "DisplayName", APP_NAME)
        _set_reg_value(root, UNINSTALL_KEY, "DisplayVersion", version)
        _set_reg_value(root, UNINSTALL_KEY, "Publisher", "Gl1ch5")
        _set_reg_value(root, UNINSTALL_KEY, "DisplayIcon", f"{exe_path},0")
        _set_reg_value(root, UNINSTALL_KEY, "InstallLocation", str(install_dir))
        _set_reg_value(root, UNINSTALL_KEY, "UninstallString", uninstaller_cmd)
        _set_reg_value(root, UNINSTALL_KEY, "QuietUninstallString", f"{uninstaller_cmd} --silent")
        with winreg.CreateKeyEx(root, UNINSTALL_KEY, 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "EstimatedSize", 0, winreg.REG_DWORD, int(estimated_kb))
        return {"ok": True}
    except Exception as exc:
        logger.exception("register_uninstall_entry failed")
        return {"ok": False, "error": str(exc)}


def unregister_uninstall_entry() -> None:
    _delete_reg_tree(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)


def is_default_browser() -> dict[str, bool]:
    """Check Windows UserChoice keys to see if Lumen Browser is currently default for http/https/html/pdf."""
    def _matches(subkey: str) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, "ProgId")
                return str(val or "").strip().lower() == PROG_ID.lower()
        except OSError:
            return False

    http_ok = _matches(r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice")
    https_ok = _matches(r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice")
    html_ok = _matches(r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.html\UserChoice")
    pdf_ok = _matches(r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.pdf\UserChoice")
    return {
        "http": http_ok,
        "https": https_ok,
        "html": html_ok,
        "pdf": pdf_ok,
        "is_default": http_ok and https_ok,
        "all_defaults": http_ok and https_ok and html_ok and pdf_ok,
    }


def open_windows_default_apps_settings() -> bool:
    """Open Windows Settings -> Default Apps directly on Lumen Browser (or general Default Apps)."""
    for uri in (
        f"ms-settings:defaultapps?registeredAppUser={CLIENT_NAME}",
        "ms-settings:defaultapps",
    ):
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
            return True
        except Exception:
            continue
    return False


def get_integration_status() -> dict[str, Any]:
    """Return current Windows integration state for Settings UI."""
    exe, _, _ = resolve_browser_command()
    defaults = is_default_browser()
    return {
        "registered": is_browser_registered(),
        "is_default_browser": defaults["is_default"],
        "defaults": defaults,
        "autostart": get_autostart_enabled(),
        "start_menu_shortcut": get_start_menu_shortcut_path().is_file(),
        "desktop_shortcut": get_desktop_shortcut_path().is_file(),
        "exe_path": exe,
        "installed_dir": str(get_default_install_dir()),
        "version": __version__,
    }
