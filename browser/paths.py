"""Path utilities for both source runs and frozen PyInstaller executables."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def get_base_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def resource_path(*parts: str) -> str:
    return str(get_base_dir().joinpath(*parts))


def get_data_dir() -> Path:
    override = os.environ.get("LUMEN_DATA_DIR")
    if override:
        base = Path(override)
    else:
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        base = Path(local_app) / "LumenBrowser"
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_webview_userdata_dir() -> str:
    p = get_data_dir() / "WebView2Data"
    p.mkdir(parents=True, exist_ok=True)
    return str(p)


def get_db_path() -> str:
    return str(get_data_dir() / "browser.db")


def get_default_downloads_dir() -> str:
    dl = Path.home() / "Downloads"
    dl.mkdir(parents=True, exist_ok=True)
    return str(dl)


def get_log_path() -> str:
    return str(get_data_dir() / "lumen.log")
