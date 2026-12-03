"""Capture visible page screenshot to PNG via WebView2 CapturePreviewAsync."""

from __future__ import annotations

import logging
import os
import time
from typing import TYPE_CHECKING, Any

from System import Action
from System.IO import FileMode, FileStream
from System.Threading.Tasks import Task, TaskScheduler
import Microsoft.Web.WebView2.Core as WVCore

from ..paths import get_default_downloads_dir

if TYPE_CHECKING:
    from ..tab import BrowserTab

logger = logging.getLogger("lumen.screenshot")


def capture_tab_screenshot_png(tab: "BrowserTab") -> None:
    """Save visible viewport of tab to Downloads as PNG and record in downloads list."""
    if tab is None or tab.core is None or tab._disposed:
        return
    dl_dir = tab.app.settings.get("download_dir") or get_default_downloads_dir()
    os.makedirs(dl_dir, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    fname = f"Lumen_Screenshot_{ts}.png"
    target = os.path.join(dl_dir, fname)

    try:
        fs = FileStream(target, FileMode.Create)
        task = tab.core.CapturePreviewAsync(WVCore.CoreWebView2CapturePreviewImageFormat.Png, fs)

        def _done(t: Any) -> None:
            try:
                fs.Flush()
                fs.Close()
                fs.Dispose()
            except Exception:
                pass
            if t.IsFaulted:
                tab.app.show_page_toast("Не удалось сохранить скриншот")
                return
            try:
                tab.app.downloads_manager.record_completed_file(fname, target, tab.url)
                tab.app.window_manager.broadcast_state()
                tab.app.window_manager.broadcast_downloads_overlay()
                tab.app.show_page_toast(f"Скриншот сохранён в загрузки: {fname}")
            except Exception:
                logger.exception("Failed recording screenshot download")

        task.ContinueWith(Action[Task](_done), TaskScheduler.FromCurrentSynchronizationContext())
    except Exception:
        logger.exception("CapturePreviewAsync failed")
        tab.app.show_page_toast("Ошибка создания скриншота")
