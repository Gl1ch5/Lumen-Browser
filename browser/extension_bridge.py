"""Localhost HTTP bridge for 1-click Chrome Extension migration (cookies, sessions, tabs, bookmarks, history)."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import shutil
import sys
import threading
from typing import Any, Callable

from .paths import get_data_dir, resource_path
from .storage import BrowserStorage

logger = logging.getLogger("lumen.extension_bridge")

BRIDGE_PORTS: tuple[int, ...] = (47891, 47892, 47893, 47894, 47895)
MAX_BODY_BYTES = 32 * 1024 * 1024


def is_allowed_extension_origin(origin: str) -> bool:
    """Only allow Chrome/Edge browser extensions (or local non-browser clients without Origin)."""
    orig = (origin or "").strip()
    if not orig:
        return True
    return orig.startswith(("chrome-extension://", "edge-extension://", "moz-extension://"))


def normalize_extension_cookies(raw_cookies: Any) -> list[dict[str, Any]]:
    """Normalize cookies coming from chrome.cookies.getAll() or a Lumen transfer bundle."""
    if not isinstance(raw_cookies, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for c in raw_cookies:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        domain = str(c.get("domain") or "").strip()
        if not name or not domain:
            continue
        path = str(c.get("path") or "/") or "/"
        key = (name, domain.lower(), path)
        if key in seen:
            continue
        seen.add(key)
        raw_exp = c.get("expirationDate")
        if raw_exp is None:
            raw_exp = c.get("expires")
        try:
            exp_i = int(float(raw_exp or 0))
        except Exception:
            exp_i = 0
        out.append(
            {
                "name": name,
                "value": str(c.get("value") or ""),
                "domain": domain,
                "path": path,
                "expires": exp_i,
                "secure": bool(c.get("secure", False)),
                "httpOnly": bool(c.get("httpOnly", False)),
                "hostOnly": bool(c.get("hostOnly", not domain.startswith("."))),
                "sameSite": str(c.get("sameSite") or ""),
            }
        )
    return out


def apply_extension_bundle_to_storage(storage: BrowserStorage, bundle: dict[str, Any]) -> dict[str, Any]:
    """Import bookmarks, shortcuts, and history from an extension transfer bundle into storage, returning cookies & tabs."""
    res: dict[str, Any] = {
        "ok": True,
        "bookmarks_imported": 0,
        "shortcuts_imported": 0,
        "history_imported": 0,
        "cookies": [],
        "tabs": [],
        "open_tabs": bool(bundle.get("open_tabs", True)),
    }

    # 1. Bookmarks
    raw_bms = bundle.get("bookmarks")
    if isinstance(raw_bms, list) and raw_bms:
        existing_bm = {b["url"] for b in storage.get_bookmarks()}
        count = 0
        for bm in raw_bms[:5000]:
            if not isinstance(bm, dict):
                continue
            url = str(bm.get("url") or "").strip()
            if not url.startswith(("http://", "https://")) or url in existing_bm:
                continue
            title = str(bm.get("title") or "").strip() or url
            folder = str(bm.get("folder") or "Chrome").strip() or "Chrome"
            storage.add_bookmark(url, title, folder=folder)
            existing_bm.add(url)
            count += 1
        res["bookmarks_imported"] = count

    # 2. Quick Shortcuts / Top Sites
    raw_sc = bundle.get("shortcuts")
    if isinstance(raw_sc, list) and raw_sc:
        existing_sc = {s["url"] for s in storage.get_shortcuts()}
        count = 0
        for sc in raw_sc[:16]:
            if len(existing_sc) >= 12:
                break
            if not isinstance(sc, dict):
                continue
            url = str(sc.get("url") or "").strip()
            if not url.startswith(("http://", "https://")) or url in existing_sc:
                continue
            title = str(sc.get("title") or "").strip() or url
            storage.add_shortcut(title, url)
            existing_sc.add(url)
            count += 1
        res["shortcuts_imported"] = count

    # 3. Browsing History
    raw_hist = bundle.get("history")
    if isinstance(raw_hist, list) and raw_hist:
        count = 0
        for h in raw_hist[:1500]:
            if not isinstance(h, dict):
                continue
            url = str(h.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            title = str(h.get("title") or "").strip()
            storage.add_history(url, title, "")
            count += 1
        res["history_imported"] = count

    # 4. Cookies (to be injected into WebView2 on UI thread)
    res["cookies"] = normalize_extension_cookies(bundle.get("cookies"))

    # 5. Open Chrome tabs (optional session transfer)
    raw_tabs = bundle.get("tabs")
    clean_tabs: list[dict[str, Any]] = []
    if isinstance(raw_tabs, list):
        for t in raw_tabs[:60]:
            if not isinstance(t, dict):
                continue
            url = str(t.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            clean_tabs.append(
                {
                    "url": url,
                    "title": str(t.get("title") or "").strip(),
                    "favicon": str(t.get("favIconUrl") or t.get("favicon") or "").strip(),
                    "pinned": bool(t.get("pinned", False)),
                    "active": bool(t.get("active", False)),
                }
            )
    res["tabs"] = clean_tabs
    return res


def prepare_permanent_extension_dir() -> Path | None:
    """Return a permanent directory containing the Chrome extension (copies out of PyInstaller _MEIPASS when frozen)."""
    src = Path(resource_path("chrome-extension"))
    if not src.is_dir():
        return None
    if not getattr(sys, "frozen", False):
        return src.resolve()
    dst = get_data_dir() / "chrome-extension"
    try:
        if dst.exists():
            shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst, dirs_exist_ok=True)
        return dst.resolve()
    except Exception:
        logger.exception("Failed copying chrome-extension to %s", dst)
        return src.resolve()


class ExtensionBridgeServer:
    """Dedicated localhost bridge on 127.0.0.1:47891..47895 for 1-click Chrome extension transfer."""

    def __init__(
        self,
        storage: BrowserStorage,
        on_import_bundle: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        ports: tuple[int, ...] = BRIDGE_PORTS,
    ) -> None:
        self.storage = storage
        self.on_import_bundle = on_import_bundle
        self._ports = ports
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def start(self) -> int:
        parent = self

        class BridgeHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 60  # drop stalled clients instead of pinning threads

            def log_message(self, format: str, *args: Any) -> None:
                return

            def _origin(self) -> str:
                return str(self.headers.get("Origin") or "").strip()

            def _send_json(self, payload: Any, status: int = 200) -> None:
                if status >= 400:
                    # Rejection paths never drain the request body — close the
                    # connection so leftover bytes cannot desync the next request.
                    self.close_connection = True
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                orig = self._origin()
                if orig and is_allowed_extension_origin(orig):
                    self.send_header("Access-Control-Allow-Origin", orig)
                    self.send_header("Vary", "Origin")
                self.end_headers()
                self.wfile.write(raw)

            def do_OPTIONS(self) -> None:
                orig = self._origin()
                if not is_allowed_extension_origin(orig):
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(204)
                if orig:
                    self.send_header("Access-Control-Allow-Origin", orig)
                    self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Max-Age", "600")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:
                if not is_allowed_extension_origin(self._origin()):
                    self._send_json({"ok": False, "error": "forbidden_origin"}, 403)
                    return
                path = self.path.split("?", 1)[0]
                if path == "/lumen-bridge/ping":
                    self._send_json({"ok": True, "app": "Lumen Browser", "port": parent.port})
                else:
                    self._send_json({"ok": False, "error": "not_found"}, 404)

            def do_POST(self) -> None:
                if not is_allowed_extension_origin(self._origin()):
                    self._send_json({"ok": False, "error": "forbidden_origin"}, 403)
                    return
                path = self.path.split("?", 1)[0]
                if path != "/lumen-bridge/import":
                    self._send_json({"ok": False, "error": "not_found"}, 404)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                except Exception:
                    length = 0
                if length <= 0 or length > MAX_BODY_BYTES:
                    self._send_json({"ok": False, "error": "invalid_payload_size"}, 400)
                    return
                try:
                    raw = self.rfile.read(length)
                    bundle = json.loads(raw.decode("utf-8"))
                    if not isinstance(bundle, dict):
                        raise ValueError("Expected JSON object")
                except Exception:
                    self._send_json({"ok": False, "error": "invalid_json"}, 400)
                    return

                try:
                    applied = apply_extension_bundle_to_storage(parent.storage, bundle)
                    cookies = applied.pop("cookies", [])
                    tabs = applied.pop("tabs", [])
                    open_tabs = bool(applied.pop("open_tabs", True))

                    extra = {"cookies_applied": len(cookies), "tabs_opened": 0}
                    if parent.on_import_bundle is not None:
                        cb_res = parent.on_import_bundle(
                            {
                                "cookies": cookies,
                                "tabs": tabs if open_tabs else [],
                                "bookmarks_imported": applied["bookmarks_imported"],
                                "shortcuts_imported": applied["shortcuts_imported"],
                                "history_imported": applied["history_imported"],
                            }
                        )
                        if isinstance(cb_res, dict):
                            extra.update(cb_res)

                    applied["cookies_total"] = len(cookies)
                    applied["cookies_applied"] = int(extra.get("cookies_applied", len(cookies)))
                    applied["tabs_opened"] = int(extra.get("tabs_opened", 0))
                    self._send_json(applied)
                except Exception as exc:
                    logger.exception("Extension bridge import failed")
                    self._send_json({"ok": False, "error": str(exc)}, 500)

        for port in self._ports:
            try:
                srv = ThreadingHTTPServer(("127.0.0.1", port), BridgeHandler)
                srv.daemon_threads = True
                self._server = srv
                self.port = srv.server_address[1]
                self._thread = threading.Thread(
                    target=srv.serve_forever,
                    name="LumenExtensionBridge",
                    daemon=True,
                )
                self._thread.start()
                return self.port
            except OSError:
                continue
        logger.warning("Could not bind extension bridge on ports %s", self._ports)
        return 0

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
            self.port = 0
