"""Persistent local disk cache for website favicons so New Tab icons load in <1ms without re-fetching."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import threading
import time
from typing import Any
from urllib.parse import quote, urlparse
import urllib.request

from ..paths import get_data_dir

logger = logging.getLogger("lumen.favicons")

_TTL_SECONDS = 30 * 86400  # 30 days

_EXT_BY_CTYPE = {
    "image/png": ".png",
    "image/x-icon": ".ico",
    "image/vnd.microsoft.icon": ".ico",
    "image/svg+xml": ".svg",
    "image/webp": ".webp",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
}

_CTYPE_BY_EXT = {
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".gif": "image/gif",
}


def normalize_domain(raw: str) -> str:
    text = str(raw or "").strip().lower()
    if not text:
        return ""
    # Parse as a netloc so userinfo (user@host), port and path are all stripped.
    # Without this, "attacker@127.0.0.1" survived and fetched https://attacker@127.0.0.1/
    # which urllib resolves to the loopback host (SSRF).
    probe = text if "://" in text else "//" + text
    try:
        host = (urlparse(probe).hostname or "").lower()
    except Exception:
        host = ""
    host = host.strip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def _fallback_monogram_svg(domain: str) -> bytes:
    letter = (domain[:1] or "L").upper()
    if not letter.isalnum():
        letter = "L"
    hue = int(hashlib.sha1(domain.encode("utf-8")).hexdigest()[:4], 16) % 360
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        f'<rect width="32" height="32" rx="8" fill="hsl({hue}, 38%, 28%)"/>'
        f'<text x="16" y="21" text-anchor="middle" fill="#f4f4f5" '
        f'font-family="Segoe UI,Inter,sans-serif" font-size="15" font-weight="600">{letter}</text>'
        f'</svg>'
    )
    return svg.encode("utf-8")


class FaviconCache:
    """Thread-safe local disk cache for site favicons."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir = (cache_dir or (get_data_dir() / "cache" / "favicons")).resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._in_flight: dict[str, threading.Event] = {}

    def _find_cached(self, key: str) -> tuple[bytes, str] | None:
        now = time.time()
        for ext, ctype in _CTYPE_BY_EXT.items():
            p = self.cache_dir / f"{key}{ext}"
            if p.is_file():
                try:
                    st = p.stat()
                    if st.st_size > 0 and (now - st.st_mtime) < _TTL_SECONDS:
                        return p.read_bytes(), ctype
                except Exception:
                    pass
        return None

    def _store(self, key: str, data: bytes, ctype: str) -> None:
        base_ct = ctype.split(";", 1)[0].strip().lower()
        ext = _EXT_BY_CTYPE.get(base_ct, ".png")
        for old_ext in _CTYPE_BY_EXT:
            old_p = self.cache_dir / f"{key}{old_ext}"
            if old_p.is_file() and old_ext != ext:
                try:
                    old_p.unlink(missing_ok=True)
                except Exception:
                    pass
        target = self.cache_dir / f"{key}{ext}"
        tmp = self.cache_dir / f"{key}.tmp"
        try:
            tmp.write_bytes(data)
            tmp.replace(target)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass

    def _fetch_remote(self, domain: str, local_proxy_url: str | None = None) -> tuple[bytes, str] | None:
        from ..http_util import is_public_fetch_target
        urls = [
            f"https://www.google.com/s2/favicons?sz=64&domain={quote(domain)}",
        ]
        # Only fetch the origin directly when it is a public host; never probe
        # loopback / LAN / link-local addresses via a crafted domain.
        if is_public_fetch_target(f"https://{domain}/"):
            urls.append(f"https://{domain}/favicon.ico")
        opener = (
            urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": local_proxy_url, "https": local_proxy_url})
            )
            if local_proxy_url
            else None
        )
        for u in urls:
            try:
                req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 LumenBrowser/7.0"})
                ctx = opener.open(req, timeout=4.0) if opener else urllib.request.urlopen(req, timeout=4.0)
                with ctx as resp:
                    if int(getattr(resp, "status", 200)) != 200:
                        continue
                    ctype = str(resp.headers.get("Content-Type") or "image/png").split(";", 1)[0].strip().lower()
                    data = resp.read(512 * 1024)
                    if not data or len(data) < 32:
                        continue
                    if not ctype.startswith("image/"):
                        if data.startswith(b"\x89PNG"):
                            ctype = "image/png"
                        elif data[:4] == b"\x00\x00\x01\x00":
                            ctype = "image/x-icon"
                        elif b"<svg" in data[:256].lower():
                            ctype = "image/svg+xml"
                        else:
                            continue
                    return data, ctype
            except Exception:
                continue
        return None

    def get_favicon(
        self,
        domain_or_url: str,
        local_proxy_url: str | None = None,
        allow_remote: bool = True,
    ) -> tuple[bytes, str, bool]:
        """Return (bytes, content_type, from_cache)."""
        domain = normalize_domain(domain_or_url)
        if not domain:
            return _fallback_monogram_svg("L"), "image/svg+xml", True

        key = hashlib.sha1(domain.encode("utf-8")).hexdigest()[:16]
        cached = self._find_cached(key)
        if cached is not None:
            return cached[0], cached[1], True

        if not allow_remote:
            return _fallback_monogram_svg(domain), "image/svg+xml", False

        # Coalesce concurrent requests for the same domain
        with self._lock:
            evt = self._in_flight.get(key)
            is_owner = evt is None
            if is_owner:
                evt = threading.Event()
                self._in_flight[key] = evt

        if not is_owner and evt is not None:
            evt.wait(timeout=5.0)
            cached = self._find_cached(key)
            if cached is not None:
                return cached[0], cached[1], True
            return _fallback_monogram_svg(domain), "image/svg+xml", False

        try:
            fetched = self._fetch_remote(domain, local_proxy_url=local_proxy_url)
            if fetched is not None:
                data, ctype = fetched
                self._store(key, data, ctype)
                return data, ctype, False
            return _fallback_monogram_svg(domain), "image/svg+xml", False
        finally:
            with self._lock:
                done_evt = self._in_flight.pop(key, None)
                if done_evt is not None:
                    done_evt.set()

    def clear(self) -> None:
        with self._lock:
            for p in self.cache_dir.glob("*"):
                if p.is_file():
                    try:
                        p.unlink(missing_ok=True)
                    except Exception:
                        pass
