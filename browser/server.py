"""Lightweight localhost HTTP server for internal UI assets, fonts, pages, and browser REST API."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import threading
from typing import Any, Callable
from urllib.parse import parse_qs, quote_plus, urlparse
import urllib.request
import uuid

from .paths import get_data_dir, resource_path
from .proxy import (
    LocalProxyRouter,
    ProxyRuleSet,
    add_host_to_blacklist,
    extract_host,
    remove_host_from_blacklist,
    test_proxy_connection,
)
from .chrome_import import import_from_chrome, inspect_chrome_profiles, parse_cookies_file_content
from .chrome_parity.permissions import PERMISSION_KINDS, SitePermissionsManager
from .chrome_parity.reader_mode import ReadingListManager
from .chrome_parity.tab_search import get_task_manager_rows, search_open_and_closed_tabs
from .extension_bridge import apply_extension_bundle_to_storage, prepare_permanent_extension_dir
from .extensions.sponsorblock import (
    SPONSORBLOCK_CATEGORIES,
    clear_sponsorblock_cache,
    normalize_categories,
)
from .media.downloads_manager import DownloadsManager, guess_download_mime
from .media.favicon_cache import FaviconCache
from .media.wallpaper_cache import WallpaperCache
from .mods import ModManager
from .page_cache import CompressedPageCache
from .settings_agent import AgentResponseCache, fetch_available_models, stream_agent_chat
from .storage import BrowserStorage, normalize_input_to_url
from .sync_client import sync_login, sync_logout, sync_pull_and_merge, sync_push, sync_register
from .system.app_icon import (
    VALID_PRESET_IDS,
    get_preset_paths,
    list_icon_state,
    resolve_active_icon_paths,
    save_custom_icon,
    sync_existing_shortcuts_icon,
)
from .system.updater import UpdateManager
from .system.windows_integration import (
    create_desktop_shortcut,
    create_start_menu_shortcut,
    get_integration_status,
    open_windows_default_apps_settings,
    register_as_browser,
    set_autostart_enabled,
)
from .translator import add_host_to_translate_blacklist, is_translate_blocked, remove_host_from_translate_blacklist
from .vault.passwords import PasswordManager, generate_password
from .win32_window import open_file_native
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")


class LocalBrowserServer:
    """Serves assets/ and /api/* on 127.0.0.1:<ephemeral_port>."""

    def __init__(
        self,
        storage: BrowserStorage,
        on_action: Callable[[str, dict[str, Any]], Any] | None = None,
        get_telemetry: Callable[[], dict[str, Any]] | None = None,
        proxy_router: LocalProxyRouter | None = None,
        page_cache: CompressedPageCache | None = None,
        mod_manager: ModManager | None = None,
        password_manager: PasswordManager | None = None,
        downloads_manager: DownloadsManager | None = None,
        updater: UpdateManager | None = None,
        permissions_manager: SitePermissionsManager | None = None,
        reading_list: ReadingListManager | None = None,
        window_manager: Any = None,
    ):
        self.storage = storage
        self.on_action = on_action
        self.get_telemetry = get_telemetry
        self.proxy_router = proxy_router
        self.page_cache = page_cache
        self.mod_manager = mod_manager
        self.password_manager = password_manager
        self.downloads_manager = downloads_manager or DownloadsManager(storage)
        self.updater = updater
        self.permissions_manager = permissions_manager
        self.reading_list = reading_list
        self.window_manager = window_manager
        self.assets_dir = Path(resource_path("assets")).resolve()
        self.wallpapers_dir = (get_data_dir() / "wallpapers").resolve()
        self.wallpapers_dir.mkdir(parents=True, exist_ok=True)
        self.wallpaper_cache = WallpaperCache(self.wallpapers_dir)
        self.favicon_cache = FaviconCache()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0
    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> int:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 60  # drop stalled keep-alive clients instead of pinning threads

            def log_message(self, format: str, *args: Any) -> None:
                return  # silent in normal operation

            def _guard(self) -> bool:
                """Block DNS-rebinding (foreign Host) and cross-site (foreign Origin) calls.

                Same-origin UI requests pass; websites and malicious extensions cannot
                read or drive the local API. CORS preflights are rejected (do_OPTIONS).
                """
                host = (self.headers.get("Host") or "").strip().lower()
                if host not in (f"127.0.0.1:{parent.port}", f"localhost:{parent.port}"):
                    self.close_connection = True
                    self.send_error(HTTPStatus.FORBIDDEN, "Invalid Host")
                    return False
                origin = self.headers.get("Origin")
                if origin is not None and origin.rstrip("/") not in (
                    f"http://127.0.0.1:{parent.port}",
                    f"http://localhost:{parent.port}",
                ):
                    self.close_connection = True
                    self.send_error(HTTPStatus.FORBIDDEN, "Invalid Origin")
                    return False
                return True

            def do_OPTIONS(self) -> None:
                # No CORS support: cross-site preflighted requests must fail.
                self.close_connection = True
                self.send_error(HTTPStatus.FORBIDDEN)

            def _send_json(self, payload: Any, status: int = 200) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except (TypeError, ValueError):
                    length = 0
                if length <= 0:
                    return {}
                if length > 8 * 1024 * 1024:
                    # Body stays unread — close the connection to avoid keep-alive desync.
                    self.close_connection = True
                    return {}
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                    return data if isinstance(data, dict) else {}
                except Exception:
                    return {}

            def do_GET(self) -> None:
                if not self._guard():
                    return
                parsed = urlparse(self.path)
                path = parsed.path
                qs = parse_qs(parsed.query)

                if path.startswith("/api/"):
                    self._handle_api_get(path, qs)
                    return

                # Serve static asset safely
                rel = path.lstrip("/")
                if not rel:
                    rel = "pages/newtab.html"
                target = (parent.assets_dir / rel).resolve()
                try:
                    target.relative_to(parent.assets_dir)
                except ValueError:
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                if not target.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return

                ctype, _ = mimetypes.guess_type(str(target))
                if not ctype:
                    ctype = "application/octet-stream"
                if ctype.startswith(("text/", "application/javascript", "application/json")):
                    ctype += "; charset=utf-8"

                data = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                if rel.startswith("fonts/"):
                    self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                else:
                    self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                if not self._guard():
                    return
                parsed = urlparse(self.path)
                # CSRF shield: cross-site "simple" requests can only use text/plain,
                # urlencoded or multipart bodies. Requiring application/json forces a
                # CORS preflight, which do_OPTIONS rejects. Raw uploads are exempt
                # (they still pass the Host/Origin guard).
                ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if parsed.path not in ("/api/wallpaper/upload", "/api/app_icon/custom") and ctype != "application/json":
                    self.close_connection = True
                    self._send_json({"ok": False, "error": "json_required"}, 415)
                    return
                if parsed.path == "/api/wallpaper/upload":
                    self._handle_wallpaper_upload()
                    return
                if parsed.path == "/api/app_icon/custom":
                    self._handle_app_icon_upload()
                    return
                if parsed.path == "/api/agent/chat_stream":
                    self._handle_agent_stream(self._read_json())
                    return
                self._handle_api_post(parsed.path, self._read_json())

            def _parse_range(self, rng: str, total: int) -> tuple[int, int, bool, bool]:
                """RFC 7233 single byte-range. Returns (start, end, partial, satisfiable)."""
                if total <= 0 or not rng.startswith("bytes="):
                    return 0, max(0, total - 1), False, True
                spec = rng[6:].split(",", 1)[0].strip()
                try:
                    a, b = spec.split("-", 1)
                    a, b = a.strip(), b.strip()
                    if not a and not b:
                        return 0, max(0, total - 1), False, True
                    if not a:
                        # Suffix range "bytes=-N": the LAST N bytes.
                        n = int(b)
                        if n <= 0:
                            return 0, 0, True, False
                        return max(0, total - n), total - 1, True, True
                    start = int(a)
                    if start >= total:
                        return 0, 0, True, False
                    end = int(b) if b else total - 1
                    if end < start:
                        return 0, 0, True, False
                    return start, min(end, total - 1), True, True
                except ValueError:
                    return 0, max(0, total - 1), False, True

            def _send_range_not_satisfiable(self, total: int) -> None:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{total}")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _serve_local_file_with_range(self, target: Path, forced_ctype: str = "") -> None:
                if not target.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                total = target.stat().st_size
                ctype = forced_ctype or guess_download_mime(str(target))
                rng = str(self.headers.get("Range") or "").strip()
                start, end, partial, satisfiable = self._parse_range(rng, total)
                if not satisfiable:
                    self._send_range_not_satisfiable(total)
                    return
                length = max(0, end - start + 1) if total > 0 else 0
                self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(length))
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                if length <= 0:
                    return
                try:
                    with open(target, "rb") as fh:
                        fh.seek(start)
                        left = length
                        while left > 0:
                            chunk = fh.read(min(65536, left))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                except Exception:
                    pass

            def _serve_wallpaper_file(self) -> None:
                s = parent.storage.get_settings()
                fname = str(s.get("newtab_bg_file") or "").strip()
                if not fname:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                target = (parent.wallpapers_dir / os.path.basename(fname)).resolve()
                try:
                    target.relative_to(parent.wallpapers_dir)
                except ValueError:
                    self.send_error(HTTPStatus.FORBIDDEN)
                    return
                if not target.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                total = target.stat().st_size
                ctype, _ = mimetypes.guess_type(str(target))
                if not ctype:
                    ext = target.suffix.lower()
                    ctype = "video/mp4" if ext == ".mp4" else "video/webm" if ext == ".webm" else "application/octet-stream"
                rng = str(self.headers.get("Range") or "").strip()
                start, end, partial, satisfiable = self._parse_range(rng, total)
                if not satisfiable:
                    self._send_range_not_satisfiable(total)
                    return
                length = max(0, end - start + 1)
                self.send_response(HTTPStatus.PARTIAL_CONTENT if partial else HTTPStatus.OK)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(length))
                if partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    with open(target, "rb") as fh:
                        fh.seek(start)
                        left = length
                        while left > 0:
                            chunk = fh.read(min(65536, left))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                except Exception:
                    pass

            def _handle_wallpaper_upload(self) -> None:
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except Exception:
                    length = 0
                if length <= 0 or length > 120 * 1024 * 1024:
                    self._send_json({"ok": False, "error": "Файл слишком большой (лимит 120 МБ) или пустой"}, 400)
                    return
                orig_name = str(self.headers.get("X-Filename") or "wallpaper.mp4").strip()
                ext = Path(orig_name).suffix.lower()
                if ext not in (".mp4", ".webm", ".jpg", ".jpeg", ".png", ".webp", ".gif"):
                    self._send_json({"ok": False, "error": "Поддерживаются mp4, webm, jpg, png, webp, gif"}, 400)
                    return
                kind = "video" if ext in (".mp4", ".webm") else "image"
                # Write to a unique temp file first; only replace the old wallpaper
                # after the upload is complete, so an interrupted upload never leaves
                # the newtab pointing at a deleted/truncated file.
                fname = f"custom_{int(os.getpid())}_{uuid.uuid4().hex[:8]}{ext}"
                out_path = parent.wallpapers_dir / fname
                tmp_path = parent.wallpapers_dir / (fname + ".part")
                try:
                    left = length
                    with open(tmp_path, "wb") as fh:
                        while left > 0:
                            chunk = self.rfile.read(min(65536, left))
                            if not chunk:
                                break
                            fh.write(chunk)
                            left -= len(chunk)
                    if left > 0:
                        raise IOError("upload interrupted")
                    for old in parent.wallpapers_dir.glob("custom_*"):
                        if old == tmp_path:
                            continue
                        try:
                            old.unlink(missing_ok=True)
                        except Exception:
                            pass
                    tmp_path.replace(out_path)
                except Exception as exc:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except Exception:
                        pass
                    self.close_connection = True
                    self._send_json({"ok": False, "error": str(exc)}, 500)
                    return
                updated = parent.storage.update_settings(
                    {"newtab_bg_mode": "custom", "newtab_bg_file": fname, "newtab_bg_kind": kind}
                )
                if parent.on_action:
                    parent.on_action("settings_updated", updated)
                self._send_json({"ok": True, "kind": kind, "file": fname, "settings": updated})

            def _handle_app_icon_upload(self) -> None:
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except Exception:
                    length = 0
                if length <= 0 or length > 12 * 1024 * 1024:
                    self._send_json({"ok": False, "error": "Файл пустой или больше 12 МБ"}, 400)
                    return
                orig_name = str(self.headers.get("X-Filename") or "icon.png").strip()
                sync_lnk = str(self.headers.get("X-Sync-Shortcuts") or "1").strip() != "0"
                try:
                    raw = self.rfile.read(length)
                    saved = save_custom_icon(raw, filename=orig_name)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 400)
                    return
                updated = parent.storage.update_settings({"app_icon": "custom"})
                if sync_lnk:
                    try:
                        sync_existing_shortcuts_icon(Path(saved["ico_path"]))
                    except Exception:
                        pass
                if parent.on_action:
                    parent.on_action("app_icon_changed", {"app_icon": "custom"})
                self._send_json(
                    {
                        "ok": True,
                        "state": list_icon_state(updated),
                        "settings": updated,
                    }
                )

            def _handle_agent_stream(self, body: dict[str, Any]) -> None:
                prompt = str(body.get("prompt") or "").strip()
                if not prompt:
                    self._send_json({"ok": False, "error": "empty_prompt"}, 400)
                    return
                use_cache = bool(body.get("use_cache", parent.storage.get_settings().get("ai_cache_enabled", True)))
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()
                mods = parent.mod_manager or ModManager()
                proxy_url = parent._get_sync_proxy_url()
                try:
                    for ev in stream_agent_chat(
                        prompt,
                        parent.storage,
                        mods,
                        on_action=parent.on_action,
                        local_proxy_url=proxy_url,
                        use_cache=use_cache,
                    ):
                        line = f"data: {json.dumps(ev, ensure_ascii=False)}\n\n".encode("utf-8")
                        self.wfile.write(line)
                        self.wfile.flush()
                except Exception as exc:
                    try:
                        err = f"data: {json.dumps({'type': 'error', 'error': str(exc)}, ensure_ascii=False)}\n\n".encode("utf-8")
                        self.wfile.write(err)
                        self.wfile.flush()
                    except Exception:
                        pass
            def do_DELETE(self) -> None:
                if not self._guard():
                    return
                parsed = urlparse(self.path)
                self._handle_api_delete(parsed.path)

            def _handle_api_get(self, path: str, qs: dict[str, list[str]]) -> None:
                if path == "/api/settings":
                    s = dict(parent.storage.get_settings())
                    # Defense-in-depth on top of the Host/Origin guard: never hand
                    # backend-only secrets to the page. The UI uses sync_token only
                    # for the signed-in badge (truthiness) and never reads the DPAPI
                    # vault blob. proxy_password / ai_api_key stay (editable forms).
                    if s.get("sync_token"):
                        s["sync_token"] = "redacted"
                    s.pop("sync_vault_key_dpapi", None)
                    self._send_json(s)
                elif path == "/api/history":
                    q = (qs.get("q") or [""])[0]
                    try:
                        limit = int((qs.get("limit") or ["200"])[0])
                    except (TypeError, ValueError):
                        limit = 200
                    self._send_json({"items": parent.storage.get_history(q, min(limit, 500))})
                elif path == "/api/bookmarks":
                    q = (qs.get("q") or [""])[0]
                    self._send_json({"items": parent.storage.get_bookmarks(q)})
                elif path == "/api/downloads":
                    kind = (qs.get("kind") or [""])[0]
                    q = (qs.get("q") or [""])[0]
                    self._send_json({"items": parent.downloads_manager.list_enriched(limit=150, kind=kind, query=q)})
                elif path == "/api/downloads/meta":
                    dl_id = (qs.get("id") or [""])[0]
                    rec = parent.downloads_manager.get_download_record(dl_id)
                    if not rec:
                        self._send_json({"error": "not_found"}, 404)
                    else:
                        self._send_json(rec)
                elif path == "/api/downloads/file":
                    dl_id = (qs.get("id") or [""])[0]
                    rec = parent.downloads_manager.get_download_record(dl_id)
                    if not rec or not rec.get("filepath"):
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    self._serve_local_file_with_range(Path(str(rec["filepath"])))
                    return
                elif path == "/api/passwords":
                    q = (qs.get("q") or [""])[0]
                    items = parent.password_manager.list_entries(query=q, include_passwords=False) if parent.password_manager else []
                    self._send_json({"items": items})
                elif path == "/api/system/status":
                    self._send_json(get_integration_status())
                elif path == "/api/updater/status":
                    st = parent.updater.get_status() if parent.updater else {"status": "idle"}
                    self._send_json(st)
                elif path == "/api/permissions":
                    host = (qs.get("host") or [""])[0]
                    items = parent.permissions_manager.list_all(host=host) if parent.permissions_manager else []
                    self._send_json({"items": items, "kinds": PERMISSION_KINDS})
                elif path == "/api/reading":
                    items = parent.reading_list.list_items() if parent.reading_list else []
                    self._send_json({"items": items})
                elif path == "/api/tabs/search":
                    q = (qs.get("q") or [""])[0]
                    if parent.window_manager:
                        self._send_json(search_open_and_closed_tabs(parent.window_manager, q))
                    else:
                        self._send_json({"open": [], "closed": []})
                elif path == "/api/taskmanager":
                    if parent.window_manager:
                        self._send_json(get_task_manager_rows(parent.window_manager))
                    else:
                        self._send_json({"telemetry": parent.get_telemetry() if parent.get_telemetry else {}, "tabs": []})
                elif path == "/api/shortcuts":
                    self._send_json({"items": parent.storage.get_shortcuts()})
                elif path == "/api/telemetry":
                    data = parent.get_telemetry() if parent.get_telemetry else {}
                    self._send_json(data)
                elif path == "/api/proxy/status":
                    s = parent.storage.get_settings()
                    host = extract_host((qs.get("host") or [""])[0])
                    bypassed = parent.proxy_router.is_host_bypassed(host) if (parent.proxy_router and host) else False
                    self._send_json(
                        {
                            "enabled": bool(s.get("proxy_enabled", False)),
                            "type": s.get("proxy_type", "socks5"),
                            "host": s.get("proxy_host", ""),
                            "port": s.get("proxy_port", 1080),
                            "bypass_local": bool(s.get("proxy_bypass_local", True)),
                            "host_checked": host,
                            "host_bypassed": bypassed,
                        }
                    )
                elif path == "/api/chrome/inspect":
                    self._send_json(inspect_chrome_profiles())
                elif path == "/api/chrome/extension_info":
                    ext_dir = prepare_permanent_extension_dir()
                    self._send_json(
                        {
                            "available": ext_dir is not None and ext_dir.is_dir(),
                            "path": str(ext_dir) if ext_dir else "",
                        }
                    )
                elif path == "/api/cache/stats":
                    stats = parent.page_cache.get_stats() if parent.page_cache else {"themes_count": 0, "snapshots_count": 0, "compressed_mb": 0, "raw_mb": 0, "saved_pct": 0}
                    self._send_json(stats)
                elif path == "/api/app_icon/state":
                    self._send_json(list_icon_state(parent.storage.get_settings()))
                elif path == "/api/app_icon/preview":
                    icon_id = str((qs.get("id") or ["default"])[0] or "default").strip().lower()
                    if icon_id == "custom":
                        _, png_path = resolve_active_icon_paths({"app_icon": "custom"})
                    else:
                        _, png_path = get_preset_paths(icon_id)
                    if not png_path.is_file():
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    data = png_path.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                elif path == "/api/sponsorblock/config":
                    s = parent.storage.get_settings()
                    self._send_json(
                        {
                            "enabled": bool(s.get("sponsorblock_enabled", True)),
                            "categories": normalize_categories(s.get("sponsorblock_categories")),
                            "available_categories": list(SPONSORBLOCK_CATEGORIES),
                            "show_bar": bool(s.get("sponsorblock_show_bar", True)),
                            "show_notice": bool(s.get("sponsorblock_show_notice", True)),
                            "mute_segments": bool(s.get("sponsorblock_mute_segments", True)),
                            "skips_count": int(s.get("sponsorblock_skips_count", 0) or 0),
                            "seconds_saved": float(s.get("sponsorblock_seconds_saved", 0) or 0.0),
                        }
                    )
                elif path == "/api/memory_control/status":
                    tel = parent.get_telemetry() if parent.get_telemetry else {}
                    self._send_json(tel)
                elif path == "/api/mods":
                    mods_list = parent.mod_manager.list_mods() if parent.mod_manager else []
                    self._send_json({"items": mods_list, "chrome_css": parent.mod_manager.get_active_chrome_css() if parent.mod_manager else ""})
                elif path == "/api/wallpaper":
                    self._serve_wallpaper_file()
                    return
                elif path == "/api/wallpaper/list":
                    self._send_json({"items": parent.wallpaper_cache.list_cached()})
                elif path == "/api/favicon":
                    dom = (qs.get("domain") or qs.get("url") or [""])[0]
                    data, ctype, _ = parent.favicon_cache.get_favicon(
                        dom,
                        local_proxy_url=parent._get_sync_proxy_url(),
                    )
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "public, max-age=2592000, immutable")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                elif path == "/api/sync/status":
                    s = parent.storage.get_settings()
                    self._send_json(
                        {
                            "signed_in": bool(s.get("sync_user") and s.get("sync_token")),
                            "user": s.get("sync_user", ""),
                            "sync_url": s.get("sync_url", ""),
                            "last_at": s.get("sync_last_at", 0),
                        }
                    )
                elif path == "/api/suggest":
                    q = (qs.get("q") or [""])[0].strip()
                    local = parent.storage.search_suggestions(q, limit=5) if q else []
                    remote: list[dict[str, Any]] = []
                    if q and len(q) >= 2 and "://" not in q and not q.startswith("lumen:"):
                        remote = parent._fetch_google_suggestions(q, limit=5)
                    settings = parent.storage.get_settings()
                    direct_url = normalize_input_to_url(q, settings.get("search_engine", "google")) if q else ""
                    self._send_json(
                        {
                            "query": q,
                            "direct_url": direct_url,
                            "local": local,
                            "remote": remote,
                        }
                    )
                else:
                    self._send_json({"error": "not_found"}, 404)

            def _handle_api_post(self, path: str, body: dict[str, Any]) -> None:
                if path == "/api/settings":
                    updated = parent.storage.update_settings(body)
                    if parent.on_action:
                        parent.on_action("settings_updated", updated)
                    self._send_json(updated)
                elif path == "/api/history/clear":
                    parent.storage.clear_history()
                    self._send_json({"ok": True})
                elif path == "/api/bookmarks":
                    url = str(body.get("url", "")).strip()
                    title = str(body.get("title", "")).strip()
                    folder = str(body.get("folder", "Bookmarks")).strip() or "Bookmarks"
                    if not url:
                        self._send_json({"error": "url_required"}, 400)
                        return
                    item = parent.storage.add_bookmark(normalize_input_to_url(url), title, folder)
                    if parent.on_action:
                        parent.on_action("bookmarks_changed", {})
                    self._send_json(item)
                elif path == "/api/shortcuts":
                    url = str(body.get("url", "")).strip()
                    title = str(body.get("title", "")).strip()
                    if not url:
                        self._send_json({"error": "url_required"}, 400)
                        return
                    item = parent.storage.add_shortcut(title, url)
                    if parent.on_action:
                        parent.on_action("bookmarks_changed", {})
                    self._send_json(item)
                elif path == "/api/downloads/clear":
                    parent.storage.clear_downloads()
                    self._send_json({"ok": True})
                elif path == "/api/downloads/action":
                    if parent.on_action:
                        res = parent.on_action("download_action", body)
                        self._send_json({"ok": True, "result": res})
                    else:
                        self._send_json({"ok": False})
                elif path == "/api/proxy/test":
                    cfg = dict(parent.storage.get_settings())
                    for k in ("proxy_type", "proxy_host", "proxy_port", "proxy_username", "proxy_password"):
                        if k in body:
                            cfg[k] = body[k]
                    res = test_proxy_connection(cfg)
                    self._send_json(res)
                elif path == "/api/proxy/bypass":
                    host = extract_host(str(body.get("host", "")))
                    if not host:
                        self._send_json({"error": "host_required"}, 400)
                        return
                    cur = parent.storage.get_settings()
                    bl = str(cur.get("proxy_blacklist", "") or "")
                    bypass = body.get("bypass")
                    # Base the toggle on the user's OWN rule, not the effective
                    # bypass (which is always true for localhost/RU/.рф). Otherwise
                    # clicking "direct" on a local host silently adds a bypass rule
                    # while reporting bypassed:false.
                    user_rule = ProxyRuleSet(bl, bypass_local=False).is_bypassed(host)
                    if bypass is None:
                        bypass = not user_rule
                    new_bl = add_host_to_blacklist(bl, host) if bypass else remove_host_from_blacklist(bl, host)
                    updated = parent.storage.update_settings({"proxy_blacklist": new_bl})
                    if parent.on_action:
                        parent.on_action("settings_updated", updated)
                    effective = parent.proxy_router.is_host_bypassed(host) if parent.proxy_router else bool(bypass)
                    self._send_json({
                        "ok": True, "host": host,
                        "bypassed": bool(bypass),
                        "effective_bypassed": bool(effective),
                        "settings": updated,
                    })
                elif path == "/api/chrome/import":
                    res = import_from_chrome(
                        parent.storage,
                        profile=str(body.get("profile") or "Default"),
                        import_bookmarks=bool(body.get("bookmarks", True)),
                        import_shortcuts=bool(body.get("shortcuts", True)),
                        import_history=bool(body.get("history", False)),
                        import_cookies=bool(body.get("cookies", True)),
                        close_chrome_if_locked=bool(body.get("close_chrome", False)),
                    )
                    cookies = res.pop("cookies", [])
                    if cookies and parent.on_action:
                        parent.on_action("apply_imported_cookies", {"cookies": cookies})
                    if parent.on_action:
                        parent.on_action("bookmarks_changed", {})
                    self._send_json(res)
                elif path == "/api/chrome/import_cookies_file":
                    raw_text = str(body.get("content") or "").strip()
                    # Check if this is a full Lumen Chrome-Extension bundle JSON
                    bundle_obj = None
                    if raw_text.startswith("{"):
                        try:
                            parsed_obj = json.loads(raw_text)
                            if isinstance(parsed_obj, dict) and (
                                parsed_obj.get("format") == "lumen-chrome-transfer"
                                or any(k in parsed_obj for k in ("bookmarks", "tabs", "shortcuts", "history"))
                            ):
                                bundle_obj = parsed_obj
                        except Exception:
                            bundle_obj = None

                    if bundle_obj is not None:
                        applied = apply_extension_bundle_to_storage(parent.storage, bundle_obj)
                        cookies = applied.pop("cookies", [])
                        tabs = applied.pop("tabs", [])
                        open_tabs = bool(applied.pop("open_tabs", True))
                        if parent.on_action:
                            parent.on_action(
                                "apply_extension_bundle",
                                {
                                    "cookies": cookies,
                                    "tabs": tabs if open_tabs else [],
                                    "bookmarks_imported": applied["bookmarks_imported"],
                                    "shortcuts_imported": applied["shortcuts_imported"],
                                    "history_imported": applied["history_imported"],
                                },
                            )
                        self._send_json(
                            {
                                "ok": True,
                                "bundle": True,
                                "count": len(cookies),
                                "bookmarks_imported": applied["bookmarks_imported"],
                                "shortcuts_imported": applied["shortcuts_imported"],
                                "history_imported": applied["history_imported"],
                                "tabs_opened": len(tabs) if open_tabs else 0,
                            }
                        )
                        return

                    cookies = parse_cookies_file_content(raw_text)
                    if not cookies:
                        self._send_json({"ok": False, "error": "Не найдены cookies в файле (поддерживаются Lumen JSON, cookies.json и cookies.txt)"})
                        return
                    if parent.on_action:
                        parent.on_action("apply_imported_cookies", {"cookies": cookies})
                    self._send_json({"ok": True, "count": len(cookies)})
                elif path == "/api/chrome/open_extension_folder":
                    ext_dir = prepare_permanent_extension_dir()
                    if ext_dir is None or not ext_dir.is_dir():
                        self._send_json({"ok": False, "error": "Папка расширения не найдена"})
                        return
                    opened = open_file_native(str(ext_dir))
                    self._send_json({"ok": bool(opened), "path": str(ext_dir)})
                elif path == "/api/sync/register":
                    proxy_url = parent._get_sync_proxy_url()
                    res = sync_register(
                        parent.storage,
                        str(body.get("user") or ""),
                        str(body.get("pass") or ""),
                        local_proxy_url=proxy_url,
                        password_manager=parent.password_manager,
                    )
                    if res.get("ok") and parent.on_action:
                        parent.on_action("settings_updated", parent.storage.get_settings())
                    self._send_json(res)
                elif path == "/api/sync/login":
                    proxy_url = parent._get_sync_proxy_url()
                    res = sync_login(
                        parent.storage,
                        str(body.get("user") or ""),
                        str(body.get("pass") or ""),
                        local_proxy_url=proxy_url,
                        password_manager=parent.password_manager,
                    )
                    if res.get("ok") and parent.on_action:
                        parent.on_action("settings_updated", parent.storage.get_settings())
                    self._send_json(res)
                elif path == "/api/sync/logout":
                    proxy_url = parent._get_sync_proxy_url()
                    res = sync_logout(parent.storage, local_proxy_url=proxy_url)
                    if parent.on_action:
                        parent.on_action("settings_updated", parent.storage.get_settings())
                    self._send_json(res)
                elif path == "/api/sync/now":
                    proxy_url = parent._get_sync_proxy_url()
                    pull = sync_pull_and_merge(
                        parent.storage,
                        local_proxy_url=proxy_url,
                        password_manager=parent.password_manager,
                    )
                    if pull.get("ok"):
                        push = sync_push(
                            parent.storage,
                            local_proxy_url=proxy_url,
                            password_manager=parent.password_manager,
                        )
                        if parent.on_action:
                            parent.on_action("settings_updated", parent.storage.get_settings())
                        self._send_json({"ok": bool(push.get("ok")), "error": push.get("error", ""), "settings": parent.storage.get_settings()})
                    else:
                        self._send_json(pull)
                elif path == "/api/translate/blacklist":
                    host = extract_host(str(body.get("host", "")))
                    if not host:
                        self._send_json({"error": "host_required"}, 400)
                        return
                    cur = parent.storage.get_settings()
                    bl = str(cur.get("translate_blacklist", "") or "")
                    blocked = body.get("blocked")
                    if blocked is None:
                        blocked = not is_translate_blocked(host, bl)
                    new_bl = add_host_to_translate_blacklist(bl, host) if blocked else remove_host_from_translate_blacklist(bl, host)
                    updated = parent.storage.update_settings({"translate_blacklist": new_bl})
                    if parent.on_action:
                        parent.on_action("settings_updated", updated)
                    self._send_json({"ok": True, "host": host, "blocked": bool(blocked), "settings": updated})
                elif path == "/api/cache/clear":
                    if parent.page_cache:
                        parent.page_cache.clear()
                    self._send_json({"ok": True})
                elif path == "/api/mods":
                    if not parent.mod_manager:
                        self._send_json({"ok": False, "error": "mods_unavailable"}, 500)
                        return
                    saved = parent.mod_manager.upsert_mod(body)
                    if parent.on_action:
                        parent.on_action("mods_changed", {})
                    self._send_json({"ok": True, "mod": saved, "items": parent.mod_manager.list_mods()})
                elif path == "/api/mods/toggle":
                    if not parent.mod_manager:
                        self._send_json({"ok": False, "error": "mods_unavailable"}, 500)
                        return
                    res = parent.mod_manager.toggle_mod(str(body.get("id") or ""), body.get("enabled"))
                    if res is None:
                        self._send_json({"ok": False, "error": "not_found"}, 404)
                        return
                    if parent.on_action:
                        parent.on_action("mods_changed", {})
                    self._send_json({"ok": True, "mod": res, "items": parent.mod_manager.list_mods()})
                elif path == "/api/agent/models":
                    s = parent.storage.get_settings()
                    stored_base = str(s.get("ai_api_base", ""))
                    stored_key = str(s.get("ai_api_key", ""))
                    if "api_base" in body:
                        # Caller-supplied endpoint: never attach the STORED key to
                        # a foreign base (that would exfiltrate it). Use only a key
                        # the caller explicitly provides for this endpoint.
                        base = str(body.get("api_base") or "")
                        key = str(body.get("api_key") or "")
                    else:
                        base = stored_base
                        key = str(body.get("api_key")) if "api_key" in body else stored_key
                    res = fetch_available_models(base, key, local_proxy_url=parent._get_sync_proxy_url())
                    self._send_json(res)
                elif path == "/api/agent/clear_cache":
                    AgentResponseCache().clear()
                    self._send_json({"ok": True})
                elif path == "/api/wallpaper/fetch_url":
                    url = str(body.get("url") or "").strip()
                    res = parent.wallpaper_cache.fetch_and_cache_url(
                        url,
                        local_proxy_url=parent._get_sync_proxy_url(),
                    )
                    if not res.get("ok"):
                        self._send_json(res, 400)
                        return
                    updated = parent.storage.update_settings(
                        {
                            "newtab_bg_mode": "custom",
                            "newtab_bg_file": res["file"],
                            "newtab_bg_kind": res["kind"],
                        }
                    )
                    if parent.on_action:
                        parent.on_action("settings_updated", updated)
                    self._send_json({**res, "settings": updated})
                elif path == "/api/wallpaper/select":
                    fname = os.path.basename(str(body.get("file") or "").strip())
                    target = (parent.wallpapers_dir / fname).resolve()
                    if not fname or not target.is_file():
                        self._send_json({"ok": False, "error": "Файл не найден"}, 404)
                        return
                    ext = target.suffix.lower()
                    kind = "video" if ext in (".mp4", ".webm") else "image"
                    updated = parent.storage.update_settings(
                        {
                            "newtab_bg_mode": "custom",
                            "newtab_bg_file": fname,
                            "newtab_bg_kind": kind,
                        }
                    )
                    if parent.on_action:
                        parent.on_action("settings_updated", updated)
                    self._send_json({"ok": True, "file": fname, "kind": kind, "settings": updated})
                elif path == "/api/wallpaper/clear":
                    for old in parent.wallpapers_dir.glob("custom_*"):
                        try:
                            old.unlink(missing_ok=True)
                        except Exception:
                            pass
                    updated = parent.storage.update_settings({"newtab_bg_mode": "clean", "newtab_bg_file": "", "newtab_bg_kind": ""})
                    if parent.on_action:
                        parent.on_action("settings_updated", updated)
                    self._send_json({"ok": True, "settings": updated})
                elif path == "/api/passwords":
                    if not parent.password_manager:
                        self._send_json({"ok": False, "error": "unavailable"}, 500)
                        return
                    try:
                        saved = parent.password_manager.upsert(
                            str(body.get("origin") or body.get("url") or ""),
                            str(body.get("username") or ""),
                            str(body.get("password") or ""),
                            title=str(body.get("title") or ""),
                            notes=str(body.get("notes") or ""),
                        )
                        if parent.on_action:
                            parent.on_action("passwords_changed", {})
                        self._send_json({"ok": True, "item": saved})
                    except Exception as exc:
                        self._send_json({"ok": False, "error": str(exc)}, 400)
                elif path == "/api/passwords/generate":
                    pw = generate_password(
                        length=int(body.get("length") or 18),
                        use_upper=bool(body.get("upper", True)),
                        use_lower=bool(body.get("lower", True)),
                        use_digits=bool(body.get("digits", True)),
                        use_symbols=bool(body.get("symbols", True)),
                    )
                    self._send_json({"ok": True, "password": pw})
                elif path == "/api/passwords/reveal":
                    if not parent.password_manager:
                        self._send_json({"ok": False, "error": "unavailable"}, 500)
                        return
                    try:
                        eid = int(body.get("id") or 0)
                    except (TypeError, ValueError):
                        eid = 0
                    pw = parent.password_manager.get_decrypted_password(eid)
                    if pw is None:
                        self._send_json({"ok": False, "error": "not_found"}, 404)
                    else:
                        self._send_json({"ok": True, "password": pw})
                elif path == "/api/system/register_default":
                    reg = register_as_browser()
                    if bool(body.get("create_shortcut", True)):
                        create_start_menu_shortcut()
                    if bool(body.get("open_settings", True)):
                        open_windows_default_apps_settings()
                    self._send_json({"ok": bool(reg.get("ok")), "reg": reg, "status": get_integration_status()})
                elif path == "/api/system/open_default_apps":
                    ok = open_windows_default_apps_settings()
                    self._send_json({"ok": ok})
                elif path == "/api/system/autostart":
                    enabled = bool(body.get("enabled", False))
                    res = set_autostart_enabled(enabled)
                    self._send_json({**res, "status": get_integration_status()})
                elif path == "/api/system/shortcuts":
                    sm = create_start_menu_shortcut() if body.get("start_menu", True) else {"ok": True}
                    ds = create_desktop_shortcut() if body.get("desktop", False) else {"ok": True}
                    self._send_json({"ok": bool(sm.get("ok") and ds.get("ok")), "status": get_integration_status()})
                elif path == "/api/updater/check":
                    if not parent.updater:
                        self._send_json({"status": "error", "error": "unavailable"}, 500)
                        return
                    st = parent.updater.check_for_updates(local_proxy_url=parent._get_sync_proxy_url())
                    self._send_json(st)
                elif path == "/api/updater/download":
                    if not parent.updater:
                        self._send_json({"ok": False, "error": "unavailable"}, 500)
                        return
                    st = parent.updater.start_download(local_proxy_url=parent._get_sync_proxy_url())
                    self._send_json(st)
                elif path == "/api/updater/apply":
                    if not parent.updater:
                        self._send_json({"ok": False, "error": "unavailable"}, 500)
                        return
                    res = parent.updater.apply_downloaded_update(
                        silent=bool(body.get("silent", True)),
                        relaunch=bool(body.get("relaunch", True)),
                    )
                    self._send_json(res)
                    if res.get("ok") and res.get("should_exit") and parent.on_action:
                        parent.on_action("exit_for_update", {})
                elif path == "/api/permissions":
                    if not parent.permissions_manager:
                        self._send_json({"ok": False, "error": "unavailable"}, 500)
                        return
                    try:
                        res = parent.permissions_manager.set_decision(
                            str(body.get("host") or ""),
                            str(body.get("kind") or ""),
                            str(body.get("decision") or "ask"),
                        )
                        self._send_json({"ok": True, "item": res, "items": parent.permissions_manager.list_all()})
                    except Exception as exc:
                        self._send_json({"ok": False, "error": str(exc)}, 400)
                elif path == "/api/reading":
                    if not parent.reading_list:
                        self._send_json({"ok": False, "error": "unavailable"}, 500)
                        return
                    if "id" in body and "is_read" in body:
                        ok = parent.reading_list.set_read(int(body["id"]), bool(body["is_read"]))
                        self._send_json({"ok": ok, "items": parent.reading_list.list_items()})
                    else:
                        item = parent.reading_list.add(
                            str(body.get("url") or ""),
                            str(body.get("title") or ""),
                            str(body.get("favicon") or ""),
                        )
                        self._send_json({"ok": True, "item": item, "items": parent.reading_list.list_items()})
                elif path == "/api/app_icon/select":
                    preset = str(body.get("preset") or "default").strip().lower()
                    if preset != "custom" and preset not in VALID_PRESET_IDS:
                        self._send_json({"ok": False, "error": "invalid_preset"}, 400)
                        return
                    updated = parent.storage.update_settings({"app_icon": preset})
                    ico_path, _ = resolve_active_icon_paths(updated)
                    if bool(body.get("sync_shortcuts", True)):
                        try:
                            sync_existing_shortcuts_icon(ico_path)
                        except Exception:
                            pass
                    if parent.on_action:
                        parent.on_action("app_icon_changed", {"app_icon": preset})
                    self._send_json({"ok": True, "state": list_icon_state(updated), "settings": updated})
                elif path == "/api/sponsorblock/reset_stats":
                    clear_sponsorblock_cache()
                    updated = parent.storage.update_settings(
                        {"sponsorblock_skips_count": 0, "sponsorblock_seconds_saved": 0}
                    )
                    self._send_json({"ok": True, "settings": updated})
                elif path == "/api/memory_control/clear_snapshots":
                    if parent.on_action:
                        parent.on_action("clear_tab_snapshots", {})
                    self._send_json({"ok": True})
                elif path == "/api/action":
                    act = str(body.get("action", "")).strip()
                    payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
                    res = parent.on_action(act, payload) if (parent.on_action and act) else None
                    self._send_json({"ok": True, "result": res})
                else:
                    self._send_json({"error": "not_found"}, 404)

            def _handle_api_delete(self, path: str) -> None:
                parts = [p for p in path.split("/") if p]
                # /api/<resource>/<id>
                if len(parts) == 3 and parts[0] == "api":
                    res, item_id = parts[1], parts[2]
                    if res == "history" and item_id.isdigit():
                        parent.storage.delete_history_item(int(item_id))
                        self._send_json({"ok": True})
                        return
                    if res == "bookmarks" and item_id.isdigit():
                        parent.storage.delete_bookmark(int(item_id))
                        if parent.on_action:
                            parent.on_action("bookmarks_changed", {})
                        self._send_json({"ok": True})
                        return
                    if res == "shortcuts" and item_id.isdigit():
                        parent.storage.delete_shortcut(int(item_id))
                        if parent.on_action:
                            parent.on_action("bookmarks_changed", {})
                        self._send_json({"ok": True})
                        return
                    if res == "downloads":
                        parent.storage.delete_download(item_id)
                        self._send_json({"ok": True})
                        return
                    if res == "mods" and parent.mod_manager:
                        ok = parent.mod_manager.delete_mod(item_id)
                        if ok and parent.on_action:
                            parent.on_action("mods_changed", {})
                        self._send_json({"ok": ok})
                        return
                    if res == "passwords" and item_id.isdigit() and parent.password_manager:
                        ok = parent.password_manager.delete(int(item_id))
                        if ok and parent.on_action:
                            parent.on_action("passwords_changed", {})
                        self._send_json({"ok": ok})
                        return
                    if res == "reading" and item_id.isdigit() and parent.reading_list:
                        ok = parent.reading_list.delete(int(item_id))
                        self._send_json({"ok": ok})
                        return
                    if res == "permissions" and parent.permissions_manager:
                        parent.permissions_manager.clear_host(item_id)
                        self._send_json({"ok": True})
                        return
                self._send_json({"error": "not_found"}, 404)
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, name="LumenLocalHTTP", daemon=True)
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._server:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
    def _get_sync_proxy_url(self) -> str | None:
        """Route through the local proxy router whenever it is active.

        The router applies per-host bypass rules itself, so no single-host
        pre-check here (it used to hinge on grzxk.ru and wrongly sent agent /
        wallpaper / updater traffic direct when that one host was bypassed).
        """
        s = self.storage.get_settings()
        if (
            self.proxy_router is not None
            and self.proxy_router.port > 0
            and s.get("proxy_enabled")
            and s.get("proxy_host")
        ):
            return self.proxy_router.local_proxy_url
        return None

    def _fetch_google_suggestions(self, query: str, limit: int = 5) -> list[dict[str, Any]]:
        try:
            url = f"https://suggestqueries.google.com/complete/search?client=firefox&q={quote_plus(query)}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            s = self.storage.get_settings()
            if (
                self.proxy_router is not None
                and self.proxy_router.port > 0
                and s.get("proxy_enabled")
                and s.get("proxy_host")
            ):
                opener = urllib.request.build_opener(
                    urllib.request.ProxyHandler(
                        {
                            "http": self.proxy_router.local_proxy_url,
                            "https": self.proxy_router.local_proxy_url,
                        }
                    )
                )
                resp_ctx = opener.open(req, timeout=1.8)
            else:
                resp_ctx = urllib.request.urlopen(req, timeout=1.2)
            with resp_ctx as resp:
                data = json.loads(resp.read(1024 * 1024).decode("utf-8", errors="ignore"))
            if isinstance(data, list) and len(data) >= 2 and isinstance(data[1], list):
                out = []
                for s_item in data[1][:limit]:
                    if isinstance(s_item, str) and s_item.strip():
                        out.append({"type": "search", "text": s_item.strip()})
                return out
        except Exception:
            pass
        return []
