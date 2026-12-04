"""Download and cache remote video/image wallpapers locally for instant zero-network New Tab playback."""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
import urllib.request

from ..paths import get_data_dir
from ..http_util import assert_public_fetch_target

logger = logging.getLogger("lumen.wallpaper")

MAX_WALLPAPER_BYTES = 120 * 1024 * 1024  # 120 MB

_ALLOWED_EXTS = {
    ".mp4": "video",
    ".webm": "video",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
    ".webp": "image",
    ".gif": "image",
}

_CTYPE_TO_EXT = {
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def _magic_matches_ext(head: bytes, ext: str) -> bool:
    """Check the file header against the claimed media extension."""
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == ".webm":
        return head.startswith(b"\x1a\x45\xdf\xa3")  # EBML
    if ext == ".mp4":
        return head[4:8] == b"ftyp"
    return False


class WallpaperCache:
    """Manages locally cached custom/remote video & image wallpapers in data_dir/wallpapers."""

    def __init__(self, wallpapers_dir: Path | None = None) -> None:
        self.wallpapers_dir = (wallpapers_dir or (get_data_dir() / "wallpapers")).resolve()
        self.wallpapers_dir.mkdir(parents=True, exist_ok=True)

    def list_cached(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for p in sorted(self.wallpapers_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext not in _ALLOWED_EXTS:
                continue
            items.append(
                {
                    "file": p.name,
                    "kind": _ALLOWED_EXTS[ext],
                    "size": p.stat().st_size,
                    "mtime": int(p.stat().st_mtime),
                }
            )
        return items[:20]

    def fetch_and_cache_url(
        self,
        url: str,
        local_proxy_url: str | None = None,
    ) -> dict[str, Any]:
        raw_url = str(url or "").strip()
        if not raw_url.startswith(("http://", "https://")):
            return {"ok": False, "error": "Введите корректную ссылку http:// или https://"}
        try:
            assert_public_fetch_target(raw_url)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        url_hash = hashlib.sha1(raw_url.encode("utf-8")).hexdigest()[:14]

        # Return immediately if this URL is already cached on disk
        for ext, kind in _ALLOWED_EXTS.items():
            existing = self.wallpapers_dir / f"cached_{url_hash}{ext}"
            if existing.is_file() and existing.stat().st_size > 0:
                return {
                    "ok": True,
                    "cached": True,
                    "file": existing.name,
                    "kind": kind,
                    "size": existing.stat().st_size,
                }

        req = urllib.request.Request(
            raw_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LumenBrowser/7.0",
                "Accept": "video/*,image/*,*/*;q=0.8",
            },
        )
        opener = (
            urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": local_proxy_url, "https": local_proxy_url})
            )
            if local_proxy_url
            else None
        )

        tmp_path = self.wallpapers_dir / f"cached_{url_hash}.part"
        try:
            ctx = opener.open(req, timeout=25.0) if opener else urllib.request.urlopen(req, timeout=25.0)
            with ctx as resp:
                ctype = str(resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                clen = int(resp.headers.get("Content-Length") or 0)
                if clen > MAX_WALLPAPER_BYTES:
                    return {"ok": False, "error": "Файл слишком большой (лимит 120 МБ)"}

                ext = _CTYPE_TO_EXT.get(ctype, "")
                if not ext:
                    url_ext = Path(urlparse(raw_url).path).suffix.lower()
                    if url_ext in _ALLOWED_EXTS:
                        ext = url_ext
                if ext not in _ALLOWED_EXTS:
                    return {"ok": False, "error": "Поддерживаются прямые ссылки на MP4, WebM, JPG, PNG, WebP, GIF"}

                received = 0
                with open(tmp_path, "wb") as fh:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        received += len(chunk)
                        if received > MAX_WALLPAPER_BYTES:
                            raise ValueError("Файл превышает лимит 120 МБ")
                        fh.write(chunk)

                if received < 128:
                    raise ValueError("Пустой или некорректный файл")

                # Validate the ACTUAL bytes, not the URL suffix / Content-Type:
                # a .png URL serving JSON/text (e.g. an internal endpoint) must
                # not be cached and served as an image.
                with open(tmp_path, "rb") as fh:
                    head = fh.read(32)
                if not _magic_matches_ext(head, ext):
                    raise ValueError("Содержимое не соответствует формату изображения/видео")

            out_path = self.wallpapers_dir / f"cached_{url_hash}{ext}"
            tmp_path.replace(out_path)
            return {
                "ok": True,
                "cached": False,
                "file": out_path.name,
                "kind": _ALLOWED_EXTS[ext],
                "size": received,
            }
        except Exception as exc:
            logger.warning("Wallpaper URL download failed: %s", exc)
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
            return {"ok": False, "error": str(exc) or "Не удалось скачать файл"}
