"""Thread-safe SQLite storage for history, bookmarks, downloads, shortcuts, session, and settings."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any
from urllib.parse import quote_plus, urlparse

from .paths import get_db_path, get_default_downloads_dir


DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "fluent",         # "fluent" | "macos" | "oneui"
    "color_mode": "dark",      # "dark" | "light"
    "adaptive_theme": True,    # blend chrome & controls into active website colors
    "auto_dark_sites": True,   # auto-darken predominantly white/light websites in dark mode
    "adaptive_font": False,    # adapt browser font to active website font (fun mode)
    "search_engine": "google", # "google" | "duckduckgo" | "yandex" | "bing"
    "homepage_mode": "newtab", # "newtab" (Google Home) | "google_web"
    "startup_mode": "restore", # "restore" | "newtab"
    "sleep_minutes": 1,        # 0 = off, else minutes before TrySuspendAsync
    "discard_minutes": 4,      # 0 = off, else minutes before full WebView2 disposal (0 MB)
    "max_active_tabs": 4,      # auto-discard oldest beyond N live tabs
    "ram_saver_mode": "aggressive",  # "aggressive" | "balanced" | "off"
    "youtube_ram_diet": True,  # strip YouTube ambient blur, hover previews & telemetry bloat
    "protect_video_tabs": True,  # never discard tabs with loaded/buffered video
    "tab_freeze_snapshot": True,  # capture lightweight JPEG preview for 0ms visual restore of discarded tabs
    "instant_cache_enabled": True,   # compressed disk theme & snapshot cache (seamless load)
    "bar_height_override": 0,  # 0 = default (34px / 36px oneui), else 28..52 px
    "adblock_enabled": False,  # optional tracker/ad blocker
    "sponsorblock_enabled": True,  # built-in YouTube SponsorBlock
    "sponsorblock_categories": ["sponsor", "selfpromo", "interaction", "intro", "outro", "music_offtopic", "poi_highlight"],
    "sponsorblock_show_bar": True,
    "sponsorblock_show_notice": True,
    "sponsorblock_mute_segments": True,
    "sponsorblock_skips_count": 0,
    "sponsorblock_seconds_saved": 0,
    "proxy_enabled": False,    # built-in proxy router on/off
    "proxy_type": "socks5",    # "http" | "https" | "socks4" | "socks5"
    "proxy_host": "",          # upstream proxy host/IP
    "proxy_port": 1080,        # upstream proxy port
    "proxy_username": "",      # optional auth username
    "proxy_password": "",      # optional auth password
    "proxy_bypass_local": True,# always bypass localhost/LAN
    "proxy_blacklist": "",     # domains/wildcards/CIDRs that bypass proxy
    "download_dir": "",        # empty -> system Downloads
    "hardware_accel": True,
    "show_ram_pill": True,
    "onboarding_done": False,
    "translate_target_lang": "ru",
    "translate_auto": False,
    "translate_blacklist": "",
    "sync_url": "https://grzxk.ru/lumen-sync",
    "sync_user": "",
    "sync_token": "",
    "sync_last_at": 0,
    "newtab_bg_mode": "clean", # "clean" | "ambient" | "custom"
    "newtab_bg_file": "",      # stored filename in data_dir/wallpapers/
    "newtab_bg_kind": "",      # "video" | "image" | ""
    "newtab_bg_dim": 40,       # 0..80 darkening overlay %
    "newtab_bg_blur": 0,       # 0..24 px blur
    "newtab_show_clock": True,
    "newtab_clock_seconds": False,
    "newtab_clock_size": 64,
    "newtab_show_date": True,
    "newtab_show_search": True,
    "newtab_search_style": "rounded",  # "rounded" | "pill" | "square" | "minimal"
    "newtab_show_top_nav": True,
    "newtab_show_shortcuts": True,
    "newtab_show_labels": True,
    "newtab_show_add_btn": True,
    "newtab_tile_style": "rounded",    # "rounded" | "circle" | "square" | "card" | "transparent" | "compact"
    "newtab_tile_size": "md",          # "sm" | "md" | "lg" | "xl"
    "newtab_grid_cols": 0,             # 0 = auto, else 4..12
    "newtab_grid_gap": 10,             # 4..28 px
    "newtab_tile_opacity": 100,        # 0..100 %
    "newtab_align": "center",          # "top" | "center" | "bottom"
    "newtab_max_width": 720,           # 480..1280 px
    "ai_api_base": "https://api.openai.com/v1",
    "ai_api_key": "",
    "ai_model": "",
    "ai_cache_enabled": True,
    "auto_update_enabled": True,
    "passwords_enabled": True,
    "passwords_sync_enabled": True,
    "sync_vault_key_dpapi": "",
    "default_browser_prompt_dismissed": False,
    "ui_lang": "ru",           # "ru" | "en" (extensible)
    "app_icon": "default",     # built-in preset id or "custom"
}

SEARCH_ENGINES: dict[str, str] = {
    "google": "https://www.google.com/search?q={q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}",
    "yandex": "https://ya.ru/search/?text={q}",
    "bing": "https://www.bing.com/search?q={q}",
}

DEFAULT_SHORTCUTS: list[dict[str, str]] = [
    {"title": "Google", "url": "https://www.google.com"},
    {"title": "YouTube", "url": "https://www.youtube.com"},
    {"title": "GitHub", "url": "https://github.com"},
    {"title": "Wikipedia", "url": "https://ru.wikipedia.org"},
    {"title": "Telegram Web", "url": "https://web.telegram.org"},
    {"title": "Reddit", "url": "https://www.reddit.com"},
]


def normalize_input_to_url(raw: str, search_engine: str = "google") -> str:
    """Convert omnibox input into a navigable URL or search query."""
    text = (raw or "").strip()
    if not text:
        return "lumen://newtab"

    lower = text.lower()
    if lower.startswith(("lumen://", "http://", "https://", "file://", "about:", "edge://", "data:")):
        return text

    # Localhost or IPv4 with optional port
    if lower.startswith("localhost") and (len(lower) == 9 or lower[9] in ":/"):
        return "http://" + text

    # Check if looks like a domain / IP (no spaces, has dot, valid host chars)
    if " " not in text and "." in text and not text.startswith(".") and not text.endswith("."):
        host_part = text.split("/", 1)[0].split(":", 1)[0]
        if host_part and all(c.isalnum() or c in ".-_" for c in host_part):
            tld = host_part.rsplit(".", 1)[-1]
            # IPv4 or real TLD (>=2 alpha chars)
            if tld.isdigit() or (len(tld) >= 2 and tld.isalpha()):
                return "https://" + text

    template = SEARCH_ENGINES.get(search_engine, SEARCH_ENGINES["google"])
    return template.format(q=quote_plus(text))


def shorten_display_url(url: str) -> str:
    """Shorten a full URL into a clean ultra-minimal label for the right-side URL pill."""
    if not url:
        return "google.com"
    if url.startswith("lumen://"):
        page = url[len("lumen://"):].split("?", 1)[0].strip("/")
        labels = {
            "newtab": "google.com",
            "history": "lumen / history",
            "downloads": "lumen / downloads",
            "bookmarks": "lumen / bookmarks",
            "passwords": "lumen / passwords",
            "reading": "lumen / reading",
            "taskmanager": "lumen / tasks",
            "viewer": "lumen / preview",
            "settings": "lumen / settings",
            "welcome": "lumen / welcome",
        }
        return labels.get(page, f"lumen / {page or 'newtab'}")
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if not host:
            return url[:36]
        if parsed.port and parsed.port not in (80, 443):
            host = f"{host}:{parsed.port}"
        path = (parsed.path or "").rstrip("/")
        if path and path != "/":
            first_seg = path.lstrip("/").split("/", 1)[0]
            if first_seg and len(host) + len(first_seg) + 1 <= 28:
                return f"{host}/{first_seg}"
        return host
    except Exception:
        return url[:32]


class BrowserStorage:
    """SQLite persistence layer for all browser state."""

    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or get_db_path()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.executescript(
                """
                PRAGMA journal_mode = WAL;
                PRAGMA synchronous = NORMAL;

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL DEFAULT '',
                    favicon TEXT NOT NULL DEFAULT '',
                    visit_count INTEGER NOT NULL DEFAULT 1,
                    last_visited REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_history_last ON history(last_visited DESC);

                CREATE TABLE IF NOT EXISTS bookmarks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL DEFAULT '',
                    favicon TEXT NOT NULL DEFAULT '',
                    folder TEXT NOT NULL DEFAULT 'Bookmarks',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_bookmarks_created ON bookmarks(created_at DESC);

                CREATE TABLE IF NOT EXISTS downloads (
                    id TEXT PRIMARY KEY,
                    url TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    filepath TEXT NOT NULL,
                    total_bytes INTEGER NOT NULL DEFAULT 0,
                    received_bytes INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL DEFAULT 'in_progress',
                    started_at REAL NOT NULL,
                    finished_at REAL DEFAULT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_downloads_started ON downloads(started_at DESC);

                CREATE TABLE IF NOT EXISTS shortcuts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL UNIQUE,
                    position INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS session_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            # Seed defaults if empty
            count = cur.execute("SELECT COUNT(*) FROM shortcuts").fetchone()[0]
            if count == 0:
                for idx, sc in enumerate(DEFAULT_SHORTCUTS):
                    cur.execute(
                        "INSERT OR IGNORE INTO shortcuts(title, url, position) VALUES (?, ?, ?)",
                        (sc["title"], sc["url"], idx),
                    )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # ---- Settings ----

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        data = dict(DEFAULT_SETTINGS)
        for row in rows:
            try:
                data[row["key"]] = json.loads(row["value"])
            except Exception:
                data[row["key"]] = row["value"]
        if not data.get("download_dir"):
            data["download_dir"] = get_default_downloads_dir()
        return data

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            for k, v in patch.items():
                if k in DEFAULT_SETTINGS:
                    self._conn.execute(
                        "INSERT INTO settings(key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (k, json.dumps(v)),
                    )
            self._conn.commit()
        return self.get_settings()

    # ---- History ----

    def add_history(self, url: str, title: str = "", favicon: str = "") -> None:
        if not url or url.startswith(("lumen://", "about:", "data:", "javascript:", "file://")):
            return
        now = time.time()
        clean_title = (title or "").strip() or shorten_display_url(url)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO history(url, title, favicon, visit_count, last_visited)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(url) DO UPDATE SET
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE history.title END,
                    favicon = CASE WHEN excluded.favicon != '' THEN excluded.favicon ELSE history.favicon END,
                    visit_count = history.visit_count + 1,
                    last_visited = excluded.last_visited
                """,
                (url, clean_title, favicon or "", now),
            )
            self._conn.commit()

    def get_history(self, query: str = "", limit: int = 200) -> list[dict[str, Any]]:
        q = (query or "").strip()
        with self._lock:
            if q:
                like = f"%{q}%"
                rows = self._conn.execute(
                    """
                    SELECT id, url, title, favicon, visit_count, last_visited
                    FROM history
                    WHERE url LIKE ? OR title LIKE ?
                    ORDER BY last_visited DESC
                    LIMIT ?
                    """,
                    (like, like, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT id, url, title, favicon, visit_count, last_visited
                    FROM history
                    ORDER BY last_visited DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_history_item(self, item_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM history WHERE id = ?", (item_id,))
            self._conn.commit()

    def clear_history(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM history")
            self._conn.commit()

    # ---- Bookmarks ----

    def is_bookmarked(self, url: str) -> bool:
        if not url:
            return False
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM bookmarks WHERE url = ?", (url,)).fetchone()
        return row is not None

    def toggle_bookmark(self, url: str, title: str = "", favicon: str = "", folder: str = "Bookmarks") -> bool:
        if not url or url.startswith("lumen://"):
            return False
        with self._lock:
            existing = self._conn.execute("SELECT id FROM bookmarks WHERE url = ?", (url,)).fetchone()
            if existing:
                self._conn.execute("DELETE FROM bookmarks WHERE id = ?", (existing["id"],))
                self._conn.commit()
                return False
            self._conn.execute(
                "INSERT INTO bookmarks(url, title, favicon, folder, created_at) VALUES (?, ?, ?, ?, ?)",
                (url, (title or "").strip() or shorten_display_url(url), favicon or "", folder, time.time()),
            )
            self._conn.commit()
            return True

    def add_bookmark(self, url: str, title: str, folder: str = "Bookmarks", favicon: str = "") -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO bookmarks(url, title, favicon, folder, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    title = excluded.title,
                    folder = excluded.folder
                """,
                (url, title.strip() or shorten_display_url(url), favicon, folder or "Bookmarks", now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM bookmarks WHERE url = ?", (url,)).fetchone()
        return dict(row)

    def get_bookmarks(self, query: str = "") -> list[dict[str, Any]]:
        q = (query or "").strip()
        with self._lock:
            if q:
                like = f"%{q}%"
                rows = self._conn.execute(
                    "SELECT * FROM bookmarks WHERE url LIKE ? OR title LIKE ? OR folder LIKE ? ORDER BY created_at DESC",
                    (like, like, like),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM bookmarks ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def delete_bookmark(self, item_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM bookmarks WHERE id = ?", (item_id,))
            self._conn.commit()

    # ---- Omnibox Local Suggestions ----

    def search_suggestions(self, query: str, limit: int = 7) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return []
        like = f"%{q}%"
        seen_urls: set[str] = set()
        results: list[dict[str, Any]] = []
        with self._lock:
            bms = self._conn.execute(
                "SELECT url, title, favicon FROM bookmarks WHERE url LIKE ? OR title LIKE ? LIMIT ?",
                (like, like, limit),
            ).fetchall()
            for r in bms:
                if r["url"] not in seen_urls:
                    seen_urls.add(r["url"])
                    results.append({"type": "bookmark", "url": r["url"], "title": r["title"], "favicon": r["favicon"]})
            hist = self._conn.execute(
                "SELECT url, title, favicon FROM history WHERE url LIKE ? OR title LIKE ? "
                "ORDER BY visit_count DESC, last_visited DESC LIMIT ?",
                (like, like, limit),
            ).fetchall()
            for r in hist:
                if len(results) >= limit:
                    break
                if r["url"] not in seen_urls:
                    seen_urls.add(r["url"])
                    results.append({"type": "history", "url": r["url"], "title": r["title"], "favicon": r["favicon"]})
        return results[:limit]

    # ---- Downloads ----

    def upsert_download(
        self,
        dl_id: str,
        url: str,
        filename: str,
        filepath: str,
        total_bytes: int,
        received_bytes: int,
        state: str,
        started_at: float | None = None,
        finished_at: float | None = None,
    ) -> None:
        now = started_at or time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO downloads(id, url, filename, filepath, total_bytes, received_bytes, state, started_at, finished_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    filename = excluded.filename,
                    filepath = excluded.filepath,
                    total_bytes = excluded.total_bytes,
                    received_bytes = excluded.received_bytes,
                    state = excluded.state,
                    finished_at = COALESCE(excluded.finished_at, downloads.finished_at)
                """,
                (dl_id, url, filename, filepath, total_bytes, received_bytes, state, now, finished_at),
            )
            self._conn.commit()

    def get_downloads(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM downloads ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_download(self, dl_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM downloads WHERE id = ?", (dl_id,))
            self._conn.commit()

    def clear_downloads(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM downloads WHERE state != 'in_progress'")
            self._conn.commit()

    # ---- Shortcuts (New Tab Speed Dial) ----

    def get_shortcuts(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT id, title, url, position FROM shortcuts ORDER BY position ASC, id ASC").fetchall()
        return [dict(r) for r in rows]

    def add_shortcut(self, title: str, url: str) -> dict[str, Any]:
        clean_url = normalize_input_to_url(url)
        with self._lock:
            pos = self._conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM shortcuts").fetchone()[0]
            self._conn.execute(
                "INSERT OR REPLACE INTO shortcuts(title, url, position) VALUES (?, ?, ?)",
                (title.strip() or shorten_display_url(clean_url), clean_url, pos),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT id, title, url, position FROM shortcuts WHERE url = ?", (clean_url,)).fetchone()
        return dict(row)

    def delete_shortcut(self, shortcut_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM shortcuts WHERE id = ?", (shortcut_id,))
            self._conn.commit()

    # ---- Session & Window State ----

    def save_session(self, tabs: list[dict[str, Any]], active_index: int) -> None:
        payload = {"tabs": tabs, "active_index": active_index}
        with self._lock:
            self._conn.execute(
                "INSERT INTO session_state(key, value) VALUES ('session', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(payload),),
            )
            self._conn.commit()

    def load_session(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM session_state WHERE key = 'session'").fetchone()
        if not row:
            return None
        try:
            return json.loads(row["value"])
        except Exception:
            return None

    def save_window_bounds(self, bounds: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO session_state(key, value) VALUES ('window', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(bounds),),
            )
            self._conn.commit()

    def load_window_bounds(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM session_state WHERE key = 'window'").fetchone()
        if not row:
            return None
        try:
            return json.loads(row["value"])
        except Exception:
            return None
