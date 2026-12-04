"""Native in-process Lumen Mods & Plugins engine (UI themes/CSS tweaks and website CSS/JS mods)."""

from __future__ import annotations

import fnmatch
import json
import logging
from pathlib import Path
import re
import threading
from typing import Any
from urllib.parse import urlparse

from .paths import get_data_dir

logger = logging.getLogger("lumen.mods")

BUILTIN_MODS: list[dict[str, Any]] = [
    {
        "id": "oled-pure-black",
        "name": "OLED Pure Black",
        "description": "Глубокий чёрный #000000 для верхней панели, меню и внутренних страниц",
        "scope": "ui",
        "match": [],
        "enabled": False,
        "builtin": True,
        "chrome_css": (
            ":root[data-mode='dark'] {"
            " --bg-chrome: #000000;"
            " --bg-surface: #0b0b0d;"
            " --bg-surface-hover: #16161a;"
            " --bg-tab-active: #141417;"
            " --bg-pill: #0d0d10;"
            " --bg-overlay: #09090b;"
            "}"
        ),
        "page_css": "",
        "page_js": "",
    },
    {
        "id": "youtube-focus",
        "name": "YouTube Focus (без Shorts)",
        "description": "Скрывает полки Shorts, навязчивые подсказки и лишний шум на YouTube",
        "scope": "page",
        "match": ["*://*.youtube.com/*", "*://youtube.com/*"],
        "enabled": False,
        "builtin": True,
        "chrome_css": "",
        "page_css": (
            "ytd-rich-section-renderer:has(ytd-rich-shelf-renderer[is-shorts]),"
            "ytd-reel-shelf-renderer,"
            "ytm-shorts-lockup-view-model,"
            "ytd-guide-entry-renderer:has(a[title='Shorts']),"
            "ytd-mini-guide-entry-renderer[aria-label='Shorts'],"
            ".ytp-ce-element { display: none !important; }"
        ),
        "page_js": "",
    },
    {
        "id": "compact-chrome",
        "name": "Сверхкомпактные вкладки",
        "description": "Делает вкладки и отступы в верхней панели ещё компактнее для большого числа сайтов",
        "scope": "ui",
        "match": [],
        "enabled": False,
        "builtin": True,
        "chrome_css": (
            ".tabs-strip { gap: 2px !important; }"
            ".tab { padding: 0 5px !important; font-size: 10.5px !important; }"
        ),
        "page_css": "",
        "page_js": "",
    },
    {
        "id": "crisp-reading",
        "name": "Чёткая типографика сайтов",
        "description": "Улучшает сглаживание шрифтов и читаемость длинных текстов на веб-страницах",
        "scope": "page",
        "match": ["<all_urls>"],
        "enabled": False,
        "builtin": True,
        "chrome_css": "",
        "page_css": "body { -webkit-font-smoothing: antialiased; text-rendering: optimizeLegibility; }",
        "page_js": "",
    },
]


def _slugify(raw: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower()).strip("-")
    return s[:48] or "custom-mod"


def _url_matches(url: str, patterns: list[str]) -> bool:
    if not url or not url.startswith(("http://", "https://")):
        return False
    if not patterns:
        return False
    low = url.lower()
    for pat in patterns:
        p = str(pat or "").strip().lower()
        if not p:
            continue
        if p in ("*", "<all_urls>", "*://*/*"):
            return True
        if fnmatch.fnmatch(low, p):
            return True
        if "://" not in p:
            # Bare domain pattern: match the URL's HOST on label boundaries, not
            # a raw substring (which matched "youtube.com" inside evil.com/?x=youtube.com).
            pat_host = p.split("/", 1)[0].strip(".")
            url_host = (urlparse(low).hostname or "").strip(".")
            if pat_host and (url_host == pat_host or url_host.endswith("." + pat_host)):
                return True
    return False


class ModManager:
    """Manages built-in and custom in-process UI & website mods stored under data_dir/mods."""

    def __init__(self, mods_dir: Path | None = None) -> None:
        self.mods_dir = (mods_dir or (get_data_dir() / "mods")).resolve()
        self.state_file = self.mods_dir / "_enabled.json"
        self._lock = threading.RLock()
        self._enabled_map: dict[str, bool] = {}
        self._custom: dict[str, dict[str, Any]] = {}
        self.mods_dir.mkdir(parents=True, exist_ok=True)
        self._load()

    def _load(self) -> None:
        with self._lock:
            if self.state_file.is_file():
                try:
                    raw = json.loads(self.state_file.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        self._enabled_map = {str(k): bool(v) for k, v in raw.items()}
                except Exception:
                    self._enabled_map = {}
            self._custom.clear()
            for p in sorted(self.mods_dir.glob("*.json")):
                if p.name.startswith("_"):
                    continue
                try:
                    m = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(m, dict) and m.get("id"):
                        # Sanitize the id on load too (not only on install): a
                        # hand-edited file must not smuggle path separators into
                        # delete_mod's filename, and the id must match its file.
                        mid = _slugify(str(m["id"]))
                        if mid != p.stem:
                            continue
                        m["id"] = mid
                        m["builtin"] = False
                        m["enabled"] = self._enabled_map.get(mid, bool(m.get("enabled", True)))
                        self._custom[mid] = m
                except Exception:
                    logger.debug("Skipping invalid mod file %s", p)

    def _save_state(self) -> None:
        try:
            self.state_file.write_text(
                json.dumps(self._enabled_map, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            logger.exception("Failed saving mods enabled state")

    def list_mods(self) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for bm in BUILTIN_MODS:
                item = dict(bm)
                item["enabled"] = self._enabled_map.get(bm["id"], bool(bm["enabled"]))
                out.append(item)
            for mid, cm in self._custom.items():
                item = dict(cm)
                item["enabled"] = self._enabled_map.get(mid, bool(cm.get("enabled", True)))
                out.append(item)
            return out

    def toggle_mod(self, mod_id: str, enabled: bool | None = None) -> dict[str, Any] | None:
        with self._lock:
            all_mods = {m["id"]: m for m in self.list_mods()}
            target = all_mods.get(mod_id)
            if target is None:
                return None
            nxt = (not bool(target["enabled"])) if enabled is None else bool(enabled)
            self._enabled_map[mod_id] = nxt
            if mod_id in self._custom:
                self._custom[mod_id]["enabled"] = nxt
                try:
                    (self.mods_dir / f"{mod_id}.json").write_text(
                        json.dumps(self._custom[mod_id], ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                except Exception:
                    pass
            self._save_state()
            target["enabled"] = nxt
            return target

    def upsert_mod(self, data: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            name = str(data.get("name") or "Custom Mod").strip()[:80]
            mid = _slugify(str(data.get("id") or name))
            # Never overwrite builtin IDs with custom files
            builtin_ids = {b["id"] for b in BUILTIN_MODS}
            if mid in builtin_ids:
                mid = f"{mid}-custom"
            scope = str(data.get("scope") or "ui").strip().lower()
            if scope not in ("ui", "page", "both"):
                scope = "ui"
            raw_match = data.get("match")
            if isinstance(raw_match, str):
                matches = [x.strip() for x in raw_match.splitlines() if x.strip()]
            elif isinstance(raw_match, list):
                matches = [str(x).strip() for x in raw_match if str(x).strip()]
            else:
                matches = ["<all_urls>"] if scope in ("page", "both") else []
            enabled = bool(data.get("enabled", True))
            mod_obj = {
                "id": mid,
                "name": name,
                "description": str(data.get("description") or "").strip()[:240],
                "scope": scope,
                "match": matches,
                "enabled": enabled,
                "builtin": False,
                "chrome_css": str(data.get("chrome_css") or ""),
                "page_css": str(data.get("page_css") or ""),
                "page_js": str(data.get("page_js") or ""),
            }
            self._custom[mid] = mod_obj
            self._enabled_map[mid] = enabled
            (self.mods_dir / f"{mid}.json").write_text(
                json.dumps(mod_obj, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self._save_state()
            return dict(mod_obj)

    def delete_mod(self, mod_id: str) -> bool:
        with self._lock:
            if mod_id not in self._custom:
                return False
            self._custom.pop(mod_id, None)
            self._enabled_map.pop(mod_id, None)
            try:
                (self.mods_dir / f"{mod_id}.json").unlink(missing_ok=True)
            except Exception:
                pass
            self._save_state()
            return True

    def get_active_chrome_css(self) -> str:
        parts: list[str] = []
        for m in self.list_mods():
            if m.get("enabled") and m.get("scope") in ("ui", "both"):
                css = str(m.get("chrome_css") or "").strip()
                if css:
                    parts.append(f"/* mod:{m['id']} */\n{css}")
        return "\n".join(parts)

    def get_matching_page_mods(self, url: str) -> list[dict[str, Any]]:
        matched: list[dict[str, Any]] = []
        for m in self.list_mods():
            if not m.get("enabled") or m.get("scope") not in ("page", "both"):
                continue
            if _url_matches(url, m.get("match") or []):
                matched.append(m)
        return matched
