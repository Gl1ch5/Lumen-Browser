"""Advanced downloads manager: live speed/ETA tracking, accurate .NET enum state detection, and preview helpers."""

from __future__ import annotations

import mimetypes
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable
import uuid

from ..win32_window import open_file_native, reveal_in_explorer

PREVIEWABLE_KINDS = {"pdf", "image", "video", "audio", "text"}

_EXT_TO_KIND: dict[str, str] = {
    ".pdf": "pdf",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".bmp": "image",
    ".svg": "image",
    ".ico": "image",
    ".mp4": "video",
    ".webm": "video",
    ".mkv": "video",
    ".mov": "video",
    ".avi": "video",
    ".mp3": "audio",
    ".wav": "audio",
    ".ogg": "audio",
    ".flac": "audio",
    ".m4a": "audio",
    ".zip": "archive",
    ".rar": "archive",
    ".7z": "archive",
    ".tar": "archive",
    ".gz": "archive",
    ".exe": "executable",
    ".msi": "executable",
    ".bat": "executable",
    ".ps1": "executable",
    ".txt": "text",
    ".md": "text",
    ".json": "text",
    ".xml": "text",
    ".csv": "text",
    ".log": "text",
    ".doc": "document",
    ".docx": "document",
    ".xls": "document",
    ".xlsx": "document",
    ".ppt": "document",
    ".pptx": "document",
}


def classify_download_kind(filename: str) -> str:
    ext = Path(str(filename or "")).suffix.lower()
    return _EXT_TO_KIND.get(ext, "other")


def is_previewable_file(filename: str) -> bool:
    return classify_download_kind(filename) in PREVIEWABLE_KINDS


def guess_download_mime(filepath: str) -> str:
    ext = Path(filepath).suffix.lower()
    explicit = {
        ".pdf": "application/pdf",
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".ogg": "audio/ogg",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
        ".json": "application/json; charset=utf-8",
        ".txt": "text/plain; charset=utf-8",
        ".md": "text/plain; charset=utf-8",
        ".log": "text/plain; charset=utf-8",
    }
    if ext in explicit:
        return explicit[ext]
    ctype, _ = mimetypes.guess_type(filepath)
    return ctype or "application/octet-stream"


def parse_webview_download_state(op: Any) -> str:
    """Accurately decode CoreWebView2DownloadState even when pythonnet stringifies enum as '0'/'1'/'2'."""
    raw_state = getattr(op, "State", None)
    # 1. Numeric enum value (CoreWebView2DownloadState: 0=InProgress, 1=Interrupted, 2=Completed)
    num_val: int | None = None
    try:
        num_val = int(raw_state)
    except Exception:
        pass
    if num_val == 2:
        return "completed"
    if num_val == 1:
        can_resume = False
        try:
            can_resume = bool(op.CanResume)
        except Exception:
            pass
        return "paused" if can_resume else "interrupted"
    if num_val == 0:
        return "in_progress"

    # 2. String fallback
    s = str(raw_state or "").strip().lower()
    if "completed" in s or s == "2":
        return "completed"
    if "interrupted" in s or s == "1":
        can_resume = False
        try:
            can_resume = bool(op.CanResume)
        except Exception:
            pass
        return "paused" if can_resume else "interrupted"
    return "in_progress"


class DownloadsManager:
    """Tracks live download telemetry (speed, ETA, previewability) across all browser windows."""

    def __init__(self, storage: Any) -> None:
        self.storage = storage
        self._lock = threading.RLock()
        self.active: dict[str, dict[str, Any]] = {}
        self.has_recent: bool = False

    def register_operation(
        self,
        op: Any,
        filename: str,
        filepath: str,
        on_update: Callable[[], None] | None = None,
    ) -> str:
        dl_id = uuid.uuid4().hex[:10]
        url = str(op.Uri or "")
        total = int(op.TotalBytesToReceive or 0)
        now = time.time()
        entry: dict[str, Any] = {
            "id": dl_id,
            "op": op,
            "url": url,
            "filename": filename,
            "filepath": filepath,
            "total_bytes": total,
            "received_bytes": 0,
            "state": "in_progress",
            "started_at": now,
            "last_ts": now,
            "last_bytes": 0,
            "speed_bps": 0.0,
            "eta_sec": None,
            "_handlers": [],
        }
        with self._lock:
            self.active[dl_id] = entry
            self.has_recent = True

        self.storage.upsert_download(dl_id, url, filename, filepath, total, 0, "in_progress", now)

        def _sync_state(sender: Any = None, args: Any = None) -> None:
            try:
                rec = int(op.BytesReceived or 0)
                tot = int(op.TotalBytesToReceive or 0)
                state = parse_webview_download_state(op)

                # Refresh ResultFilePath in case WebView2 finalized or renamed it
                final_path = filepath
                final_name = filename
                try:
                    rp = str(op.ResultFilePath or "").strip()
                    if rp:
                        final_path = rp
                        final_name = os.path.basename(rp) or filename
                except Exception:
                    pass

                # Disk completion fallback: if bytes reached total and final file exists without .crdownload
                if state == "in_progress" and tot > 0 and rec >= tot and final_path:
                    if os.path.isfile(final_path) and not os.path.exists(final_path + ".crdownload"):
                        try:
                            if os.path.getsize(final_path) >= tot:
                                state = "completed"
                        except Exception:
                            pass

                ts = time.time()
                with self._lock:
                    dt = max(0.05, ts - float(entry["last_ts"]))
                    delta_b = max(0, rec - int(entry["last_bytes"]))
                    if state == "in_progress" and dt >= 0.2:
                        inst = delta_b / dt
                        prev_sp = float(entry["speed_bps"])
                        speed = inst if prev_sp <= 0 else (prev_sp * 0.6 + inst * 0.4)
                        entry["speed_bps"] = round(speed, 1)
                        entry["last_ts"] = ts
                        entry["last_bytes"] = rec
                        if tot > rec and speed > 1:
                            entry["eta_sec"] = int((tot - rec) / speed)
                        else:
                            entry["eta_sec"] = None
                    elif state != "in_progress":
                        entry["speed_bps"] = 0.0
                        entry["eta_sec"] = None

                    entry["received_bytes"] = rec
                    entry["total_bytes"] = tot
                    entry["filepath"] = final_path
                    entry["filename"] = final_name
                    entry["state"] = state

                fin = ts if state != "in_progress" else None
                self.storage.upsert_download(dl_id, url, final_name, final_path, tot, rec, state, now, fin)
                if on_update:
                    on_update()
            except Exception:
                pass

        # Keep strong reference to handler so Python GC never detaches CLR delegate
        entry["_handlers"].append(_sync_state)
        op.BytesReceivedChanged += _sync_state
        op.StateChanged += _sync_state
        # Run immediate sync in case tiny files already completed before subscription
        _sync_state()
        return dl_id

    def record_completed_file(
        self,
        filename: str,
        filepath: str,
        url: str = "",
    ) -> str:
        """Record a browser-generated file (saved JPEG, screenshot, etc.) in Downloads history."""
        dl_id = uuid.uuid4().hex[:10]
        now = time.time()
        try:
            size = os.path.getsize(filepath) if os.path.isfile(filepath) else 0
        except Exception:
            size = 0
        self.storage.upsert_download(
            dl_id=dl_id,
            url=url,
            filename=filename,
            filepath=filepath,
            total_bytes=size,
            received_bytes=size,
            state="completed",
            started_at=now,
            finished_at=now,
        )
        with self._lock:
            self.has_recent = True
        return dl_id

    def reconcile_stale_downloads(self) -> None:
        """Fix any download rows stuck in 'in_progress' when the live op already finished or app restarted."""
        rows = self.storage.get_downloads(60)
        now = time.time()
        for item in rows:
            if item.get("state") != "in_progress":
                continue
            dl_id = str(item.get("id") or "")
            fpath = str(item.get("filepath") or "")
            with self._lock:
                live = self.active.get(dl_id)

            if live is not None:
                op = live.get("op")
                if op is not None:
                    live_state = parse_webview_download_state(op)
                    if live_state != "in_progress":
                        rec = int(getattr(op, "BytesReceived", item.get("received_bytes") or 0) or 0)
                        tot = int(getattr(op, "TotalBytesToReceive", item.get("total_bytes") or 0) or 0)
                        with self._lock:
                            live["state"] = live_state
                            live["received_bytes"] = rec
                            live["total_bytes"] = tot
                            live["speed_bps"] = 0.0
                            live["eta_sec"] = None
                        self.storage.upsert_download(
                            dl_id,
                            str(item.get("url") or ""),
                            str(item.get("filename") or ""),
                            fpath,
                            tot,
                            rec,
                            live_state,
                            float(item.get("started_at") or now),
                            now,
                        )
                        continue
            # Not active or live op is stale: check disk directly
            if fpath and os.path.isfile(fpath) and not os.path.exists(fpath + ".crdownload"):
                try:
                    fsize = os.path.getsize(fpath)
                except Exception:
                    fsize = 0
                tot = int(item.get("total_bytes") or 0)
                if fsize > 0 and (tot == 0 or fsize >= tot or live is None):
                    if live is not None:
                        with self._lock:
                            live["state"] = "completed"
                            live["received_bytes"] = fsize
                            live["total_bytes"] = max(tot, fsize)
                            live["speed_bps"] = 0.0
                            live["eta_sec"] = None
                    self.storage.upsert_download(
                        dl_id,
                        str(item.get("url") or ""),
                        str(item.get("filename") or ""),
                        fpath,
                        max(tot, fsize),
                        fsize,
                        "completed",
                        float(item.get("started_at") or now),
                        now,
                    )
            elif live is None:
                # App restarted while download was incomplete and file doesn't exist
                self.storage.upsert_download(
                    dl_id,
                    str(item.get("url") or ""),
                    str(item.get("filename") or ""),
                    fpath,
                    int(item.get("total_bytes") or 0),
                    int(item.get("received_bytes") or 0),
                    "interrupted",
                    float(item.get("started_at") or now),
                    now,
                )

    def get_summary_state(self) -> dict[str, Any]:
        with self._lock:
            in_prog = [d for d in self.active.values() if d.get("state") == "in_progress"]
            tot = sum(max(0, int(d.get("total_bytes") or 0)) for d in in_prog)
            rec = sum(max(0, int(d.get("received_bytes") or 0)) for d in in_prog)
            speed = sum(float(d.get("speed_bps") or 0.0) for d in in_prog)
        pct = min(100, round((rec / tot) * 100)) if tot > 0 else (45 if in_prog else 100)
        return {
            "activeCount": len(in_prog),
            "progress": pct,
            "speedBps": round(speed, 1),
            "hasRecent": self.has_recent or len(in_prog) > 0,
        }

    def list_enriched(self, limit: int = 150, kind: str = "", query: str = "") -> list[dict[str, Any]]:
        self.reconcile_stale_downloads()
        raw = self.storage.get_downloads(limit)
        q = str(query or "").strip().lower()
        k_filter = str(kind or "").strip().lower()
        out: list[dict[str, Any]] = []

        with self._lock:
            active_snap = {k: dict(v) for k, v in self.active.items()}

        for item in raw:
            d = dict(item)
            dl_id = str(d.get("id") or "")
            live = active_snap.get(dl_id)
            if live:
                d["speed_bps"] = float(live.get("speed_bps") or 0.0)
                d["eta_sec"] = live.get("eta_sec")
            else:
                d["speed_bps"] = 0.0
                d["eta_sec"] = None

            fname = str(d.get("filename") or "")
            fpath = str(d.get("filepath") or "")
            file_kind = classify_download_kind(fname)
            exists = bool(fpath) and os.path.isfile(fpath)
            d["kind"] = file_kind
            d["exists"] = exists
            d["previewable"] = exists and is_previewable_file(fname) and d.get("state") == "completed"
            if d["previewable"]:
                d["preview_url"] = f"/api/downloads/file?id={dl_id}"

            if k_filter and k_filter != "all":
                if k_filter == "media" and file_kind not in ("image", "video", "audio"):
                    continue
                elif k_filter == "docs" and file_kind not in ("pdf", "document", "text"):
                    continue
                elif k_filter not in ("media", "docs") and file_kind != k_filter:
                    continue
            if q and q not in fname.lower() and q not in str(d.get("url") or "").lower():
                continue
            out.append(d)
        return out

    def get_download_record(self, dl_id: str) -> dict[str, Any] | None:
        for item in self.storage.get_downloads(300):
            if str(item.get("id")) == str(dl_id):
                d = dict(item)
                d["kind"] = classify_download_kind(str(d.get("filename") or ""))
                d["exists"] = bool(d.get("filepath")) and os.path.isfile(str(d.get("filepath")))
                return d
        return None

    def handle_action(
        self,
        body: dict[str, Any],
        on_open_url: Callable[[str], None] | None = None,
    ) -> Any:
        dl_id = str(body.get("id", ""))
        cmd = str(body.get("cmd", ""))
        with self._lock:
            entry = self.active.get(dl_id)
            op = entry["op"] if entry else None

        # Never trust a client-supplied filepath: it could point at any file on
        # disk (open -> os.startfile executes it; delete_file -> os.unlink removes
        # it). Resolve only from the trusted in-memory op or the persisted record,
        # both of which are populated by the app itself.
        rec = self.get_download_record(dl_id) if dl_id else None
        resolved_path = (entry["filepath"] if entry else "") or (rec["filepath"] if rec else "")

        if cmd == "open":
            return open_file_native(resolved_path)
        if cmd == "reveal":
            return reveal_in_explorer(resolved_path)
        if cmd == "preview":
            if dl_id and on_open_url:
                on_open_url(f"lumen://viewer?dl={dl_id}")
                return True
            return False
        if cmd == "retry":
            url = str(body.get("url") or (entry["url"] if entry else "") or (rec["url"] if rec else ""))
            if url and on_open_url:
                on_open_url(url)
                return True
            return False
        if cmd == "delete_file":
            ok = False
            if resolved_path and os.path.isfile(resolved_path):
                try:
                    os.unlink(resolved_path)
                    ok = True
                except Exception:
                    ok = False
            if dl_id:
                self.storage.delete_download(dl_id)
            return ok
        if cmd == "pause" and op is not None:
            try:
                op.Pause()
                return True
            except Exception:
                return False
        if cmd == "resume" and op is not None:
            try:
                op.Resume()
                return True
            except Exception:
                return False
        if cmd == "cancel" and op is not None:
            try:
                op.Cancel()
                return True
            except Exception:
                return False
        return False
