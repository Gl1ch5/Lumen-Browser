"""Capture visible page screenshot to PNG via WebView2 CapturePreviewAsync."""

from __future__ import annotations

import logging
import os
import time
from typing import TYPE_CHECKING, Any

from System import Action
from System.IO import FileMode, FileStream
from System.Threading.Tasks import TaskScheduler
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
                size = os.path.getsize(target) if os.path.isfile(target) else 0
                now = time.time()
                tab.app.storage.upsert_download(
                    f"shot_{int(now * 1000)}",
                    tab.url,
                    fname,
                    target,
                    size,
                    size,
                    "completed",
                    now,
                    now,
                )
                tab.app.downloads_manager.has_recent = True
                tab.app.emit_state()
                tab.app.show_page_toast(f"Скриншот сохранён: {fname}")
            except Exception:
                logger.exception("Failed recording screenshot download")

        task.ContinueWith(Action[Any](_done), TaskScheduler.FromCurrentSynchronizationContext())
    except Exception:
        logger.exception("CapturePreviewAsync failed")
        tab.app.show_page_toast("Ошибка создания скриншота")
