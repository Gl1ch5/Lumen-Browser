"""Per-site permissions manager (camera, microphone, geolocation, notifications, clipboard, autoplay)."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from typing import Any
from urllib.parse import urlparse

from ..paths import get_db_path

logger = logging.getLogger("lumen.permissions")

PERMISSION_KINDS = {
    "microphone": "Микрофон",
    "camera": "Камера",
    "geolocation": "Геолокация",
    "notifications": "Уведомления",
    "other_sensors": "Датчики",
    "clipboard_read": "Буфер обмена",
    "multiple_automatic_downloads": "Множественные загрузки",
    "file_read_write": "Доступ к файлам",
    "autoplay": "Автовоспроизведение",
    "local_fonts": "Локальные шрифты",
    "window_management": "Управление окнами",
}


def normalize_permission_kind(wv_kind: Any) -> str:
    s = str(wv_kind or "").strip()
    if "." in s:
        s = s.rsplit(".", 1)[-1]
    out: list[str] = []
    for idx, ch in enumerate(s):
        if ch.isupper() and idx > 0:
            out.append("_")
        out.append(ch.lower())
    return "".join(out) or "unknown"


def extract_origin_host(uri: str) -> str:
    try:
        host = (urlparse(str(uri or "")).hostname or "").lower().strip(".")
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return ""


class SitePermissionsManager:
    """Stores per-site allow/deny/ask decisions in SQLite and enforces them on WebView2 PermissionRequested."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or get_db_path()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS site_permissions (
                    host TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    decision TEXT NOT NULL, -- 'allow' | 'deny'
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (host, kind)
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def get_decision(self, url_or_host: str, kind: str) -> str | None:
        host = extract_origin_host(url_or_host) or str(url_or_host or "").lower().strip()
        if not host or not kind:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT decision FROM site_permissions WHERE host = ? AND kind = ?",
                (host, kind),
            ).fetchone()
        return str(row["decision"]) if row else None

    def set_decision(self, url_or_host: str, kind: str, decision: str) -> dict[str, Any]:
        host = extract_origin_host(url_or_host) or str(url_or_host or "").lower().strip()
        dec = str(decision or "").lower()
        if dec not in ("allow", "deny", "ask"):
            raise ValueError("decision must be allow, deny, or ask")
        if not host or not kind:
            raise ValueError("host and kind are required")
        with self._lock:
            if dec == "ask":
                self._conn.execute(
                    "DELETE FROM site_permissions WHERE host = ? AND kind = ?",
                    (host, kind),
                )
            else:
                self._conn.execute(
                    """
                    INSERT INTO site_permissions(host, kind, decision, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(host, kind) DO UPDATE SET
                        decision = excluded.decision,
                        updated_at = excluded.updated_at
                    """,
                    (host, kind, dec, time.time()),
                )
            self._conn.commit()
        return {"host": host, "kind": kind, "decision": dec}

    def list_all(self, host: str = "") -> list[dict[str, Any]]:
        h = extract_origin_host(host) or str(host or "").lower().strip()
        with self._lock:
            if h:
                rows = self._conn.execute(
                    "SELECT * FROM site_permissions WHERE host = ? ORDER BY kind ASC",
                    (h,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM site_permissions ORDER BY updated_at DESC"
                ).fetchall()
        return [
            {
                "host": r["host"],
                "kind": r["kind"],
                "label": PERMISSION_KINDS.get(r["kind"], r["kind"]),
                "decision": r["decision"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def clear_host(self, host: str) -> None:
        h = extract_origin_host(host) or str(host or "").lower().strip()
        if not h:
            return
        with self._lock:
            self._conn.execute("DELETE FROM site_permissions WHERE host = ?", (h,))
            self._conn.commit()
