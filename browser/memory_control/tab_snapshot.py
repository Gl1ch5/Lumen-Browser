"""Instant Freeze-Snapshot capture & seamless WinForms visual restore for discarded tabs."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import threading
import time
from typing import TYPE_CHECKING, Any

from ..paths import get_data_dir

if TYPE_CHECKING:
    from ..app import BrowserApp
    from ..tab import BrowserTab

logger = logging.getLogger("lumen.tab_snapshot")

MAX_SNAPSHOT_FILES = 48
MAX_SNAPSHOT_TOTAL_BYTES = 18 * 1024 * 1024
MIN_CAPTURE_INTERVAL_SEC = 5.0


class TabSnapshotStore:
    """Thread-safe disk store for lightweight JPEG tab freeze-snapshots (0ms visual restore)."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.dir: Path = (cache_dir or (get_data_dir() / "tab_snapshots")).resolve()
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._meta: dict[str, dict[str, Any]] = {}
        self._inflight: set[str] = set()
        self._cleanup_orphans_on_startup()

    def _cleanup_orphans_on_startup(self) -> None:
        """Remove stale snapshots left from previous crashed sessions so disk never bloats."""
        try:
            now = time.time()
            for p in self.dir.glob("*.jpg"):
                try:
                    if (now - p.stat().st_mtime) > 86400.0 * 3:
                        p.unlink(missing_ok=True)
                except Exception:
                    pass
        except Exception:
            pass

    def _path_for(self, tab_id: str) -> Path:
        safe = "".join(c for c in str(tab_id) if c.isalnum() or c in ("_", "-"))[:32] or "tab"
        return self.dir / f"{safe}.jpg"

    def save_bytes(self, tab_id: str, url: str, jpeg_bytes: bytes) -> Path | None:
        if not tab_id or not jpeg_bytes or len(jpeg_bytes) < 512:
            return None
        target = self._path_for(tab_id)
        tmp = target.with_suffix(".tmp")
        try:
            tmp.write_bytes(jpeg_bytes)
            os.replace(tmp, target)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
            return None

        now = time.time()
        with self._lock:
            self._meta[tab_id] = {
                "path": str(target),
                "url": str(url or ""),
                "ts": now,
                "size": len(jpeg_bytes),
            }
            self._prune_locked()
        return target

    def get_snapshot_path(self, tab_id: str, expected_url: str = "") -> Path | None:
        with self._lock:
            rec = self._meta.get(tab_id)
            if not rec:
                return None
            if expected_url and rec.get("url") and rec["url"] != expected_url:
                return None
            p = Path(rec["path"])
            if not p.is_file():
                self._meta.pop(tab_id, None)
                return None
            return p

    def has_fresh_snapshot(self, tab_id: str, url: str, max_age_sec: float = MIN_CAPTURE_INTERVAL_SEC) -> bool:
        with self._lock:
            rec = self._meta.get(tab_id)
            if not rec:
                return False
            if rec.get("url") != url:
                return False
            return (time.time() - float(rec.get("ts") or 0)) < max_age_sec

    def remove_tab(self, tab_id: str) -> None:
        with self._lock:
            rec = self._meta.pop(tab_id, None)
            self._inflight.discard(tab_id)
        p = Path(rec["path"]) if rec else self._path_for(tab_id)
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass

    def clear(self) -> None:
        with self._lock:
            self._meta.clear()
            self._inflight.clear()
        try:
            for p in self.dir.glob("*.jpg"):
                p.unlink(missing_ok=True)
        except Exception:
            pass

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            count = len(self._meta)
            total_bytes = sum(int(r.get("size") or 0) for r in self._meta.values())
        return {
            "count": count,
            "size_kb": round(total_bytes / 1024.0, 1),
            "size_mb": round(total_bytes / (1024.0 * 1024.0), 2),
        }

    def _prune_locked(self) -> None:
        if len(self._meta) <= MAX_SNAPSHOT_FILES:
            total = sum(int(r.get("size") or 0) for r in self._meta.values())
            if total <= MAX_SNAPSHOT_TOTAL_BYTES:
                return
        ordered = sorted(self._meta.items(), key=lambda kv: float(kv[1].get("ts") or 0))
        while ordered:
            total = sum(int(r.get("size") or 0) for _, r in ordered)
            if len(ordered) <= MAX_SNAPSHOT_FILES and total <= MAX_SNAPSHOT_TOTAL_BYTES:
                break
            tid, rec = ordered.pop(0)
            self._meta.pop(tid, None)
            try:
                Path(rec["path"]).unlink(missing_ok=True)
            except Exception:
                pass

    def capture_tab_async(
        self,
        tab: "BrowserTab",
        *,
        force: bool = False,
        on_done: Any = None,
    ) -> bool:
        """Silently capture a GPU-accelerated JPEG snapshot of a visible tab without blocking UI."""
        if tab is None or tab._disposed or tab.private or tab.is_internal():
            if on_done:
                on_done(False)
            return False
        if tab.core is None or tab.webview is None:
            if on_done:
                on_done(False)
            return False
        if not bool(tab.app.settings.get("tab_freeze_snapshot", True)):
            if on_done:
                on_done(False)
            return False
        try:
            if not tab.webview.Visible or tab.webview.Width < 40 or tab.webview.Height < 40:
                if on_done:
                    on_done(False)
                return False
        except Exception:
            if on_done:
                on_done(False)
            return False

        cur_url = str(tab.url or "")
        if not cur_url.startswith(("http://", "https://")):
            if on_done:
                on_done(False)
            return False

        if not force and self.has_fresh_snapshot(tab.id, cur_url):
            if on_done:
                on_done(True)
            return False

        with self._lock:
            if tab.id in self._inflight:
                if on_done:
                    on_done(False)
                return False
            self._inflight.add(tab.id)

        try:
            from System import Action
            from System.IO import MemoryStream
            from System.Threading.Tasks import Task, TaskScheduler
            import Microsoft.Web.WebView2.Core as WVCore

            ms = MemoryStream()
            task = tab.core.CapturePreviewAsync(
                WVCore.CoreWebView2CapturePreviewImageFormat.Jpeg, ms
            )

            def _after(t: Any) -> None:
                ok_saved = False
                try:
                    if not t.IsFaulted and not tab._disposed and tab.url == cur_url:
                        raw = bytes(ms.ToArray())
                        if raw and len(raw) >= 512:
                            ok_saved = True
                            # Write to disk off the UI thread so zero micro-stutter occurs
                            def _write_bg(data: bytes = raw, tid: str = tab.id, u: str = cur_url) -> None:
                                self.save_bytes(tid, u, data)

                            threading.Thread(target=_write_bg, name="LumenSnapSave", daemon=True).start()
                except Exception:
                    logger.debug("Tab snapshot capture callback failed", exc_info=True)
                finally:
                    try:
                        ms.Dispose()
                    except Exception:
                        pass
                    with self._lock:
                        self._inflight.discard(tab.id)
                    if on_done:
                        try:
                            on_done(ok_saved)
                        except Exception:
                            pass

            task.ContinueWith(
                Action[Task](_after),
                TaskScheduler.FromCurrentSynchronizationContext(),
            )
            return True
        except Exception:
            with self._lock:
                self._inflight.discard(tab.id)
            if on_done:
                on_done(False)
            return False


class TabSnapshotPresenter:
    """Per-window native WinForms PictureBox overlay for 0ms visual restore of discarded tabs."""

    def __init__(self, app: "BrowserApp") -> None:
        self.app = app
        self._box: Any = None
        self._img: Any = None
        self._tab_id: str | None = None
        self._timeout_timer: Any = None

    @property
    def active_tab_id(self) -> str | None:
        return self._tab_id

    def _ensure_box(self) -> Any:
        if self._box is not None:
            return self._box
        import System.Windows.Forms as WinForms

        pb = WinForms.PictureBox()
        pb.Dock = WinForms.DockStyle.Fill
        pb.SizeMode = WinForms.PictureBoxSizeMode.StretchImage
        pb.Visible = False
        pb.BackColor = self.app.get_surface_color()
        self.app.content_panel.Controls.Add(pb)
        self._box = pb

        t = WinForms.Timer()
        t.Interval = 5500
        t.Tick += self._on_timeout
        self._timeout_timer = t
        return pb

    def _on_timeout(self, sender: Any, e: Any) -> None:
        # Safety fallback: never leave a stale snapshot covering a tab forever
        self.reveal_live_tab(self._tab_id)

    def show_for_tab(self, tab: "BrowserTab", snapshot_path: Path) -> bool:
        """Immediately show the saved freeze-snapshot while the tab's WebView2 wakes up underneath."""
        if not snapshot_path or not snapshot_path.is_file():
            return False
        try:
            from System.Drawing import Bitmap
            from System.IO import MemoryStream

            raw = snapshot_path.read_bytes()
            if len(raw) < 512:
                return False

            pb = self._ensure_box()
            ms = MemoryStream(raw)
            try:
                bmp = Bitmap(ms)
                # Clone into independent memory bitmap so stream can be disposed cleanly
                cloned = Bitmap(bmp)
                bmp.Dispose()
            finally:
                ms.Dispose()

            old_img = self._img
            self._img = cloned
            pb.Image = cloned
            pb.BackColor = self.app.get_surface_color()
            pb.Visible = True
            pb.BringToFront()
            self._tab_id = tab.id

            if old_img is not None:
                try:
                    old_img.Dispose()
                except Exception:
                    pass

            if self._timeout_timer is not None:
                self._timeout_timer.Stop()
                self._timeout_timer.Start()
            return True
        except Exception:
            logger.debug("Failed showing freeze snapshot for tab %s", tab.id, exc_info=True)
            return False

    def reveal_live_tab(self, tab_id: str | None = None) -> None:
        """Seamlessly swap the snapshot out and bring the loaded WebView2 forward."""
        if tab_id is not None and self._tab_id != tab_id:
            return
        target_id = self._tab_id
        self.hide()
        if not target_id:
            return
        tab = self.app.get_tab(target_id)
        if tab is not None and self.app.active_tab is tab and tab.webview is not None and not tab._disposed:
            try:
                tab.webview.Visible = True
                tab.webview.BringToFront()
            except Exception:
                pass

    def hide(self) -> None:
        self._tab_id = None
        if self._timeout_timer is not None:
            try:
                self._timeout_timer.Stop()
            except Exception:
                pass
        if self._box is not None:
            try:
                self._box.Visible = False
                self._box.Image = None
            except Exception:
                pass
        if self._img is not None:
            try:
                self._img.Dispose()
            except Exception:
                pass
            self._img = None

    def dispose(self) -> None:
        self.hide()
        if self._timeout_timer is not None:
            try:
                self._timeout_timer.Dispose()
            except Exception:
                pass
            self._timeout_timer = None
        if self._box is not None:
            try:
                if self._box.Parent is not None:
                    self._box.Parent.Controls.Remove(self._box)
                self._box.Dispose()
            except Exception:
                pass
            self._box = None
