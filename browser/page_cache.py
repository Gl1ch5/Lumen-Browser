"""Compressed disk cache for 0ms site theme/auto-dark application and seamless zero-spinner page revalidation."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
import threading
import time
from typing import Any
from urllib.parse import urlparse
import zlib

from .paths import get_data_dir

logger = logging.getLogger("lumen.page_cache")

MAX_CACHE_BYTES = 64 * 1024 * 1024  # 64 MB compressed cap
MAX_THEMES = 600
MAX_SNAPSHOTS = 400


def _host_key(url_or_host: str) -> str:
    raw = (url_or_host or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        try:
            raw = (urlparse(raw).hostname or "").lower()
        except Exception:
            return ""
    return raw.lstrip(".")


def _url_key(url: str) -> str:
    clean = (url or "").strip().split("#", 1)[0]
    return hashlib.sha1(clean.encode("utf-8", errors="ignore")).hexdigest()[:24]


class CompressedPageCache:
    """Zlib-compressed on-disk cache for per-host site themes, auto-dark flags, and page snapshots."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir = (cache_dir or (get_data_dir() / "page_cache")).resolve()
        self.snap_dir = self.cache_dir / "snapshots"
        self.themes_file = self.cache_dir / "themes.json.zlib"
        self.index_file = self.cache_dir / "index.json.zlib"
        self._lock = threading.RLock()
        self._themes: dict[str, dict[str, Any]] = {}
        self._index: dict[str, dict[str, Any]] = {}
        self._dirty_themes = False
        self._dirty_index = False
        self._last_flush = 0.0

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.snap_dir.mkdir(parents=True, exist_ok=True)
        self._load()

    def _load(self) -> None:
        with self._lock:
            if self.themes_file.is_file():
                try:
                    raw = zlib.decompress(self.themes_file.read_bytes())
                    data = json.loads(raw.decode("utf-8"))
                    if isinstance(data, dict):
                        self._themes = data
                except Exception:
                    self._themes = {}
            if self.index_file.is_file():
                try:
                    raw = zlib.decompress(self.index_file.read_bytes())
                    data = json.loads(raw.decode("utf-8"))
                    if isinstance(data, dict):
                        self._index = data
                except Exception:
                    self._index = {}

    def flush(self, force: bool = False) -> None:
        with self._lock:
            now = time.time()
            if not force and (now - self._last_flush) < 1.5:
                return
            self._last_flush = now
            if self._dirty_themes:
                try:
                    if len(self._themes) > MAX_THEMES:
                        oldest = sorted(self._themes.items(), key=lambda kv: kv[1].get("updated_at", 0))
                        for k, _ in oldest[: len(self._themes) - MAX_THEMES]:
                            self._themes.pop(k, None)
                    payload = json.dumps(self._themes, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    self.themes_file.write_bytes(zlib.compress(payload, level=6))
                    self._dirty_themes = False
                except Exception:
                    logger.debug("Failed saving themes cache", exc_info=True)
            if self._dirty_index:
                try:
                    payload = json.dumps(self._index, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    self.index_file.write_bytes(zlib.compress(payload, level=6))
                    self._dirty_index = False
                except Exception:
                    logger.debug("Failed saving snapshot index", exc_info=True)

    # ---- Instant Site Theme & Auto-Dark Cache (0ms lookup) ----

    def get_cached_theme(self, url_or_host: str, base_theme: str = "", color_mode: str = "") -> dict[str, Any] | None:
        host = _host_key(url_or_host)
        if not host:
            return None
        with self._lock:
            rec = self._themes.get(host)
            if not isinstance(rec, dict):
                return None
            if base_theme and rec.get("base_theme") and rec.get("base_theme") != base_theme:
                return None
            if color_mode and rec.get("color_mode") and rec.get("color_mode") != color_mode:
                return None
            return dict(rec)

    def save_cached_theme(
        self,
        url_or_host: str,
        site_theme: dict[str, Any] | None = None,
        needs_auto_dark: bool | None = None,
        base_theme: str = "",
        color_mode: str = "",
    ) -> None:
        host = _host_key(url_or_host)
        if not host:
            return
        with self._lock:
            cur = dict(self._themes.get(host) or {})
            if site_theme is not None:
                cur["site_theme"] = site_theme
            if needs_auto_dark is not None:
                cur["needs_auto_dark"] = bool(needs_auto_dark)
            if base_theme:
                cur["base_theme"] = base_theme
            if color_mode:
                cur["color_mode"] = color_mode
            cur["updated_at"] = time.time()
            self._themes[host] = cur
            self._dirty_themes = True
        self.flush(force=False)

    # ---- Compressed Page Snapshot Cache (Seamless Zero-Spinner Revalidation) ----

    def has_fresh_snapshot(self, url: str, max_age_sec: float = 86400.0 * 7) -> bool:
        if not url or not url.startswith(("http://", "https://")):
            return False
        key = _url_key(url)
        with self._lock:
            meta = self._index.get(key)
            if not isinstance(meta, dict):
                return False
            if (time.time() - float(meta.get("updated_at") or 0)) > max_age_sec:
                return False
            return (self.snap_dir / f"{key}.zlib").is_file()

    def save_snapshot(self, url: str, title: str = "", body_text: str = "", bg_hex: str = "") -> bool:
        if not url or not url.startswith(("http://", "https://")):
            return False
        key = _url_key(url)
        doc = {
            "url": url,
            "title": (title or "")[:200],
            "bg": bg_hex or "",
            "head": (body_text or "")[:120000],
            "ts": time.time(),
        }
        raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        comp = zlib.compress(raw, level=6)
        snap_path = self.snap_dir / f"{key}.zlib"
        try:
            snap_path.write_bytes(comp)
        except Exception:
            return False
        with self._lock:
            self._index[key] = {
                "url": url[:240],
                "raw_bytes": len(raw),
                "compressed_bytes": len(comp),
                "updated_at": doc["ts"],
            }
            self._dirty_index = True
            self._prune_if_needed_locked()
        self.flush(force=False)
        return True

    def _prune_if_needed_locked(self) -> None:
        total = sum(int(v.get("compressed_bytes") or 0) for v in self._index.values())
        if len(self._index) <= MAX_SNAPSHOTS and total <= MAX_CACHE_BYTES:
            return
        ordered = sorted(self._index.items(), key=lambda kv: float(kv[1].get("updated_at") or 0))
        while (len(self._index) > MAX_SNAPSHOTS or total > MAX_CACHE_BYTES) and ordered:
            k, meta = ordered.pop(0)
            self._index.pop(k, None)
            total -= int(meta.get("compressed_bytes") or 0)
            try:
                (self.snap_dir / f"{k}.zlib").unlink(missing_ok=True)
            except Exception:
                pass
        self._dirty_index = True

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            raw_tot = sum(int(v.get("raw_bytes") or 0) for v in self._index.values())
            comp_tot = sum(int(v.get("compressed_bytes") or 0) for v in self._index.values())
            if self.themes_file.is_file():
                comp_tot += self.themes_file.stat().st_size
            saved_pct = round((1.0 - (comp_tot / raw_tot)) * 100, 1) if raw_tot > 0 else 0.0
            return {
                "themes_count": len(self._themes),
                "snapshots_count": len(self._index),
                "compressed_mb": round(comp_tot / (1024 * 1024), 2),
                "raw_mb": round(raw_tot / (1024 * 1024), 2),
                "saved_pct": max(0.0, saved_pct),
            }

    def clear(self) -> None:
        with self._lock:
            self._themes.clear()
            self._index.clear()
            self._dirty_themes = False
            self._dirty_index = False
            for f in (self.themes_file, self.index_file):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass
            for p in self.snap_dir.glob("*.zlib"):
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
