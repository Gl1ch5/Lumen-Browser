"""Advanced downloads manager: live speed/ETA tracking, file type classification, and media/PDF preview helpers."""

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
        }
        with self._lock:
            self.active[dl_id] = entry
            self.has_recent = True

        self.storage.upsert_download(dl_id, url, filename, filepath, total, 0, "in_progress", now)

        def _sync_state(sender: Any, args: Any) -> None:
            try:
                rec = int(op.BytesReceived or 0)
                tot = int(op.TotalBytesToReceive or 0)
                st_str = str(op.State).lower()
                if "completed" in st_str:
                    state = "completed"
                elif "interrupted" in st_str:
                    state = "paused" if bool(op.CanResume) else "interrupted"
                else:
                    state = "in_progress"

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
                    entry["state"] = state

                fin = ts if state != "in_progress" else None
                self.storage.upsert_download(dl_id, url, filename, filepath, tot, rec, state, now, fin)
                if on_update:
                    on_update()
            except Exception:
                pass

        op.BytesReceivedChanged += _sync_state
        op.StateChanged += _sync_state
        return dl_id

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
        filepath = str(body.get("filepath", ""))
        with self._lock:
            entry = self.active.get(dl_id)
            op = entry["op"] if entry else None

        rec = self.get_download_record(dl_id) if not filepath and dl_id else None
        resolved_path = filepath or (entry["filepath"] if entry else "") or (rec["filepath"] if rec else "")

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
