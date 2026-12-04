"""Streaming OpenAI-compatible Browser Agent with auto-model discovery, prompt/response caching, and live mod/settings execution."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
import re
import time
from typing import Any, Callable, Iterator
import urllib.error
import urllib.request
import zlib

from .http_util import build_safe_opener
from .mods import ModManager
from .paths import get_data_dir
from .proxy import add_host_to_blacklist, extract_host
from .storage import BrowserStorage
from .translator import add_host_to_translate_blacklist

logger = logging.getLogger("lumen.agent")

# Server-side allowlist for model-controlled settings_patch. Must mirror the keys
# documented in AGENT_SYSTEM_PROMPT. Credentials and endpoints (ai_api_base,
# ai_api_key, sync_*, proxy_username/proxy_password, ...) are NEVER patchable by
# the model — a compromised endpoint or prompt injection must not be able to
# redirect API traffic or steal keys.
AGENT_PATCHABLE_KEYS = frozenset({
    "theme", "color_mode", "bar_height_override", "adaptive_theme", "auto_dark_sites",
    "adaptive_font", "ram_saver_mode", "youtube_ram_diet", "instant_cache_enabled",
    "sleep_minutes", "discard_minutes", "max_active_tabs", "adblock_enabled",
    "sponsorblock_enabled", "proxy_enabled", "proxy_type", "proxy_host", "proxy_port",
    "proxy_blacklist", "translate_target_lang", "translate_auto", "translate_blacklist",
    "search_engine", "newtab_bg_mode",
})

# Stable prefix system prompt designed for maximum OpenAI/provider prompt-cache hit rate.
AGENT_SYSTEM_PROMPT = """You are the built-in configuration & UI customization agent of Lumen Browser (Windows 11 desktop browser).
Reply concisely in the user's language (Russian if the user writes in Russian). Do not use emojis.
After a short 1-2 sentence explanation of what you are doing, output a single fenced action block wrapped strictly in:
<lumen_actions>
{
  "settings_patch": {},
  "upsert_mods": [],
  "toggle_mods": [],
  "delete_mods": [],
  "actions": []
}
</lumen_actions>

Available settings keys for settings_patch:
- theme: "fluent" | "macos" | "oneui"
- color_mode: "dark" | "light"
- bar_height_override: integer 0 (default 34px) or 28..52 (custom top bar height in px)
- adaptive_theme: boolean (tint top bar to site color)
- auto_dark_sites: boolean (darken light sites in dark mode)
- adaptive_font: boolean (use website font in chrome)
- ram_saver_mode: "aggressive" | "balanced" | "off"
- youtube_ram_diet: boolean (strip YouTube ambient blur, hover previews & telemetry)
- instant_cache_enabled: boolean (compressed disk theme & snapshot cache)
- sleep_minutes: 0 | 1 | 3 | 5 | 15
- discard_minutes: 0 | 3 | 5 | 15 | 30
- max_active_tabs: 0 | 3 | 4 | 6 | 8 | 12
- adblock_enabled: boolean
- sponsorblock_enabled: boolean
- proxy_enabled: boolean
- proxy_type: "socks5" | "socks4" | "http" | "https"
- proxy_host: string
- proxy_port: integer
- proxy_blacklist: string (newline-separated hosts/wildcards/CIDRs)
- translate_target_lang: "ru" | "en" | "uk" | "de" | "fr" | "es" | "zh-CN" | "ja"
- translate_auto: boolean
- translate_blacklist: string (newline-separated hosts)
- search_engine: "google" | "duckduckgo" | "yandex" | "bing"
- newtab_bg_mode: "clean" | "ambient" | "custom"

Available CSS variables for UI mods (upsert_mods with scope="ui" or "both", chrome_css):
--bg-chrome, --bg-surface, --bg-surface-hover, --bg-tab-active, --bg-tab-hover, --bg-pill, --bg-pill-focus, --bg-overlay, --border-hairline, --border-strong, --text-primary, --text-secondary, --text-muted, --accent, --accent-soft, --accent-text, --radius-tab, --radius-btn, --radius-pill, --font-family.
Top chrome selectors: .chrome-bar, .tab, .tab.active, .url-pill, .icon-btn, .win-btn.

Each item in upsert_mods:
{"id": "slug", "name": "Short title", "description": "Short desc", "scope": "ui"|"page"|"both", "match": ["*://*.youtube.com/*"], "enabled": true, "chrome_css": "...", "page_css": "...", "page_js": "..."}
Each item in toggle_mods: {"id": "mod-id", "enabled": true|false}
Available actions: "free_memory", "clear_cache", "reset_ui_mods".
Keep chrome_css clean, flat, high-contrast, and valid CSS. Never output markdown fences inside <lumen_actions>."""


def _normalize_api_base(api_base: str) -> str:
    base = (api_base or "").strip().rstrip("/")
    if not base:
        return "https://api.openai.com/v1"
    if not base.startswith(("http://", "https://")):
        base = "https://" + base
    return base


def _open_req(req: urllib.request.Request, proxy_url: str | None = None, timeout: float = 25.0) -> Any:
    return build_safe_opener(proxy_url).open(req, timeout=timeout)


def fetch_available_models(
    api_base: str,
    api_key: str,
    local_proxy_url: str | None = None,
) -> dict[str, Any]:
    """Auto-discover available models from any OpenAI-compatible GET /models endpoint."""
    base = _normalize_api_base(api_base)
    url = f"{base}/models"
    headers = {"Accept": "application/json", "User-Agent": "LumenBrowser/6.0"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _open_req(req, proxy_url=local_proxy_url, timeout=12.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        raw_list = data.get("data") if isinstance(data, dict) else data
        models: list[str] = []
        if isinstance(raw_list, list):
            for item in raw_list:
                if isinstance(item, dict) and item.get("id"):
                    models.append(str(item["id"]))
                elif isinstance(item, str) and item.strip():
                    models.append(item.strip())
        models = sorted(set(models))
        return {"ok": True, "models": models, "count": len(models)}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code}: {e.reason}", "models": []}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "models": []}


class AgentResponseCache:
    """Compressed on-disk cache for AI agent plans so identical requests cost 0 API tokens."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (get_data_dir() / "page_cache" / "agent_cache.json.zlib")
        self._data: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if self.path.is_file():
            try:
                raw = zlib.decompress(self.path.read_bytes())
                parsed = json.loads(raw.decode("utf-8"))
                if isinstance(parsed, dict):
                    self._data = parsed
            except Exception:
                self._data = {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if len(self._data) > 120:
                oldest = sorted(self._data.items(), key=lambda kv: kv[1].get("ts", 0))
                for k, _ in oldest[: len(self._data) - 120]:
                    self._data.pop(k, None)
            raw = json.dumps(self._data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.path.write_bytes(zlib.compress(raw, level=6))
        except Exception:
            pass

    @staticmethod
    def _key(model: str, prompt: str) -> str:
        norm = re.sub(r"\s+", " ", (prompt or "").strip().lower())
        return hashlib.sha1(f"{model}\0{norm}".encode("utf-8")).hexdigest()[:24]

    def get(self, model: str, prompt: str, max_age: float = 86400.0 * 7) -> str | None:
        rec = self._data.get(self._key(model, prompt))
        if not isinstance(rec, dict):
            return None
        if (time.time() - float(rec.get("ts") or 0)) > max_age:
            return None
        return str(rec.get("text") or "") or None

    def put(self, model: str, prompt: str, text: str) -> None:
        if not text:
            return
        self._data[self._key(model, prompt)] = {"text": text, "ts": time.time()}
        self._save()

    def clear(self) -> None:
        self._data.clear()
        try:
            self.path.unlink(missing_ok=True)
        except Exception:
            pass


def extract_action_block(full_text: str) -> tuple[str, dict[str, Any]]:
    """Split user-facing reply text from the <lumen_actions>{...}</lumen_actions> JSON payload."""
    m = re.search(r"<lumen_actions>\s*(\{.*?\})\s*</lumen_actions>", full_text, re.DOTALL)
    if not m:
        return full_text.strip(), {}
    clean_reply = (full_text[: m.start()] + full_text[m.end() :]).strip()
    try:
        plan = json.loads(m.group(1))
        if not isinstance(plan, dict):
            plan = {}
    except Exception:
        plan = {}
    return clean_reply, plan


def apply_agent_plan(
    plan: dict[str, Any],
    storage: BrowserStorage,
    mods: ModManager,
    on_action: Callable[[str, dict[str, Any]], Any] | None = None,
) -> dict[str, Any]:
    """Apply settings_patch, upsert/toggle/delete mods, and browser actions live."""
    summary: dict[str, Any] = {
        "settings_changed": {},
        "mods_upserted": [],
        "mods_toggled": [],
        "mods_deleted": [],
        "actions_executed": [],
    }

    patch = plan.get("settings_patch")
    if isinstance(patch, dict) and patch:
        patch = {k: v for k, v in patch.items() if k in AGENT_PATCHABLE_KEYS}
    if isinstance(patch, dict) and patch:
        # Clamp bar_height_override safely
        if "bar_height_override" in patch:
            try:
                bh = int(patch["bar_height_override"])
                patch["bar_height_override"] = 0 if bh <= 0 else max(28, min(52, bh))
            except Exception:
                patch.pop("bar_height_override", None)
        updated = storage.update_settings(patch)
        summary["settings_changed"] = patch
        if on_action:
            on_action("settings_updated", updated)

    mods_dirty = False
    for m_obj in plan.get("upsert_mods") or []:
        if isinstance(m_obj, dict) and (m_obj.get("chrome_css") or m_obj.get("page_css") or m_obj.get("page_js")):
            saved = mods.upsert_mod(m_obj)
            summary["mods_upserted"].append(saved["id"])
            mods_dirty = True

    for t_obj in plan.get("toggle_mods") or []:
        if isinstance(t_obj, dict) and t_obj.get("id"):
            res = mods.toggle_mod(str(t_obj["id"]), t_obj.get("enabled"))
            if res is not None:
                summary["mods_toggled"].append({"id": res["id"], "enabled": res["enabled"]})
                mods_dirty = True

    for del_id in plan.get("delete_mods") or []:
        if isinstance(del_id, str) and mods.delete_mod(del_id):
            summary["mods_deleted"].append(del_id)
            mods_dirty = True

    for act in plan.get("actions") or []:
        a = str(act or "").strip().lower()
        if a == "free_memory" and on_action:
            on_action("free_memory", {})
            summary["actions_executed"].append("free_memory")
        elif a == "clear_cache" and on_action:
            on_action("clear_page_cache", {})
            summary["actions_executed"].append("clear_cache")
        elif a == "reset_ui_mods":
            for m in mods.list_mods():
                if m.get("enabled") and m.get("scope") in ("ui", "both"):
                    mods.toggle_mod(m["id"], False)
            mods_dirty = True
            summary["actions_executed"].append("reset_ui_mods")

    if mods_dirty and on_action:
        on_action("mods_changed", {})

    return summary


def _offline_fallback_plan(prompt: str, storage: BrowserStorage) -> tuple[str, dict[str, Any]]:
    """Fast zero-API offline fallback for common browser commands when API key is not configured."""
    low = (prompt or "").strip().lower()
    patch: dict[str, Any] = {}
    upsert_mods: list[dict[str, Any]] = []
    toggle_mods: list[dict[str, Any]] = []
    actions: list[str] = []
    notes: list[str] = []

    if any(k in low for k in ("тёмн", "темн", "dark")):
        patch["color_mode"] = "dark"
        notes.append("включена тёмная тема")
    elif any(k in low for k in ("светл", "light")):
        patch["color_mode"] = "light"
        notes.append("включена светлая тема")

    if "macos" in low or "мак" in low:
        patch["theme"] = "macos"
        notes.append("стиль macOS")
    elif "oneui" in low or "one ui" in low:
        patch["theme"] = "oneui"
        notes.append("стиль One UI")
    elif "fluent" in low or "виндовс" in low:
        patch["theme"] = "fluent"
        notes.append("стиль Fluent UI")

    # Custom top bar height (e.g. "увеличь верхнюю панель до 42")
    m_h = re.search(r"(?:панел|bar|шапк)[^\d]{0,16}(\d{2})", low)
    if m_h:
        h_val = max(28, min(52, int(m_h.group(1))))
        patch["bar_height_override"] = h_val
        notes.append(f"высота верхней панели {h_val}px")
    elif any(k in low for k in ("увелич", "больше")) and any(k in low for k in ("панел", "шапк", "bar")):
        patch["bar_height_override"] = 42
        notes.append("высота верхней панели увеличена до 42px")
    elif any(k in low for k in ("сброс", "обычн", "стандарт")) and any(k in low for k in ("панел", "шапк", "bar")):
        patch["bar_height_override"] = 0
        notes.append("высота панели сброшена на стандартную (34px)")

    if any(k in low for k in ("озу", "памят", "ram", "оператив")):
        patch["ram_saver_mode"] = "aggressive"
        patch["youtube_ram_diet"] = True
        patch["sleep_minutes"] = 1
        patch["discard_minutes"] = 3
        patch["max_active_tabs"] = 4
        actions.append("free_memory")
        notes.append("включён агрессивный режим экономии ОЗУ и YouTube RAM Diet, фоновые вкладки выгружены")

    if any(k in low for k in ("oled", "чёрн", "черн", "амолед")):
        toggle_mods.append({"id": "oled-pure-black", "enabled": True})
        notes.append("включён мод OLED Pure Black")

    if "shorts" in low or "шортс" in low:
        toggle_mods.append({"id": "youtube-focus", "enabled": True})
        notes.append("включён мод YouTube Focus (без Shorts)")

    # Quick purple / neon / emerald theme creation offline
    if any(k in low for k in ("фиолет", "purple", "неон", "neon")):
        upsert_mods.append(
            {
                "id": "ai-violet-theme",
                "name": "Violet Dark Theme",
                "description": "Создано агентом: тёмно-фиолетовая палитра интерфейса",
                "scope": "ui",
                "enabled": True,
                "chrome_css": (
                    ":root { --bg-chrome: #161321; --bg-surface: #1e192e; --bg-surface-hover: #2a2340;"
                    " --bg-tab-active: #261f3b; --bg-pill: #1b162a; --bg-overlay: #191526;"
                    " --accent: #a855f7; --accent-soft: rgba(168,85,247,0.18); --accent-text: #ffffff; }"
                ),
            }
        )
        notes.append("создана и применена фиолетовая тема")

    if any(k in low for k in ("очист", "сброс")) and any(k in low for k in ("кэш", "кеш", "cache")):
        actions.append("clear_cache")
        notes.append("кэш страниц и тем очищен")

    # Proxy inline setup: e.g. "прокси 127.0.0.1:1080 socks5"
    m_px = re.search(r"([a-z0-9.-]+):(\d{2,5})", low)
    if ("прокси" in low or "proxy" in low) and m_px:
        patch["proxy_host"] = m_px.group(1)
        patch["proxy_port"] = int(m_px.group(2))
        if "http" in low and "https" not in low:
            patch["proxy_type"] = "http"
        elif "https" in low:
            patch["proxy_type"] = "https"
        elif "socks4" in low:
            patch["proxy_type"] = "socks4"
        else:
            patch["proxy_type"] = "socks5"
        patch["proxy_enabled"] = True
        notes.append(f"прокси {patch['proxy_type'].upper()} {patch['proxy_host']}:{patch['proxy_port']} включён")

    if ("исключен" in low or "не перевод" in low) and "." in low:
        m_dom = re.search(r"([a-z0-9-]+\.[a-z]{2,})", low)
        if m_dom:
            cur_bl = str(storage.get_settings().get("translate_blacklist") or "")
            patch["translate_blacklist"] = add_host_to_translate_blacklist(cur_bl, m_dom.group(1))
            notes.append(f"{m_dom.group(1)} добавлен в исключения переводчика")

    if not notes:
        return (
            "Для свободных команд (создание любых тем, CSS/JS-модов и тонкой настройки) укажите OpenAI-совместимый API URL и ключ выше — агент подключится напрямую со стримингом. "
            "Без API сейчас доступны быстрые команды: тёмная/светлая тема, стиль Fluent/macOS/OneUI, высота панели (например «увеличь верхнюю панель до 42»), экономия ОЗУ, OLED, убрать Shorts, прокси host:port.",
            {},
        )

    reply = "Готово: " + "; ".join(notes) + "."
    return reply, {
        "settings_patch": patch,
        "upsert_mods": upsert_mods,
        "toggle_mods": toggle_mods,
        "actions": actions,
    }


def stream_agent_chat(
    prompt: str,
    storage: BrowserStorage,
    mods: ModManager,
    on_action: Callable[[str, dict[str, Any]], Any] | None = None,
    local_proxy_url: str | None = None,
    use_cache: bool = True,
) -> Iterator[dict[str, Any]]:
    """Yield streaming SSE events: token chunks live, then final applied summary."""
    settings = storage.get_settings()
    api_base = _normalize_api_base(str(settings.get("ai_api_base") or ""))
    api_key = str(settings.get("ai_api_key") or "").strip()
    model = str(settings.get("ai_model") or "").strip()

    # Offline fallback when no API key/model configured
    if not api_key or not model:
        reply, plan = _offline_fallback_plan(prompt, storage)
        for chunk in re.findall(r"\S+\s*", reply):
            yield {"type": "token", "text": chunk}
        applied = apply_agent_plan(plan, storage, mods, on_action=on_action) if plan else {}
        yield {
            "type": "done",
            "reply": reply,
            "applied": applied,
            "cached": False,
            "mode": "offline",
            "settings": storage.get_settings(),
            "mods": mods.list_mods(),
        }
        return

    cache = AgentResponseCache()
    if use_cache:
        cached_raw = cache.get(model, prompt)
        if cached_raw:
            clean_reply, plan = extract_action_block(cached_raw)
            yield {"type": "token", "text": clean_reply}
            applied = apply_agent_plan(plan, storage, mods, on_action=on_action) if plan else {}
            yield {
                "type": "done",
                "reply": clean_reply,
                "applied": applied,
                "cached": True,
                "mode": "api_cached",
                "settings": storage.get_settings(),
                "mods": mods.list_mods(),
            }
            return

    # Compact live context snapshot (keeps prompt-cache prefix stable in system message!)
    compact_state = {
        "theme": settings.get("theme"),
        "color_mode": settings.get("color_mode"),
        "bar_height_override": settings.get("bar_height_override", 0),
        "ram_saver_mode": settings.get("ram_saver_mode", "aggressive"),
        "youtube_ram_diet": settings.get("youtube_ram_diet", True),
        "active_mods": [m["id"] for m in mods.list_mods() if m.get("enabled")],
    }
    user_content = f"Current state: {json.dumps(compact_state, ensure_ascii=False)}\nUser request: {prompt}"

    req_body = {
        "model": model,
        "stream": True,
        "temperature": 0.25,
        "messages": [
            {"role": "system", "content": AGENT_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    }
    url = f"{api_base}/chat/completions"
    req = urllib.request.Request(
        url,
        data=json.dumps(req_body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "LumenBrowser/6.0",
        },
        method="POST",
    )

    full_parts: list[str] = []
    in_action_block = False
    pending_buf = ""
    stream_started = time.monotonic()
    total_chars = 0
    try:
        with _open_req(req, proxy_url=local_proxy_url, timeout=60.0) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="ignore").strip()
                if not line or not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk_obj = json.loads(payload)
                    choices = chunk_obj.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    tok = delta.get("content")
                    if not tok:
                        continue
                    full_parts.append(tok)
                    total_chars += len(tok)
                    # Overall deadline + size cap: a malicious endpoint must not be
                    # able to stream forever, growing memory and pinning the thread.
                    if total_chars > 2_000_000 or time.monotonic() - stream_started > 180:
                        yield {"type": "error", "error": "Ответ слишком большой или оборвался"}
                        return
                    # Hide raw <lumen_actions> XML/JSON from live streamed text,
                    # but resume streaming after the closing tag. Opening and
                    # closing tags may arrive inside a single token.
                    pending_buf += tok
                    while True:
                        if not in_action_block:
                            if "<lumen_actions>" in pending_buf:
                                before, rest = pending_buf.split("<lumen_actions>", 1)
                                if before:
                                    yield {"type": "token", "text": before}
                                in_action_block = True
                                pending_buf = rest
                                continue
                            if "<" in pending_buf:
                                # Hold short potential tag prefix (<lumen_actions>)
                                idx = pending_buf.rfind("<")
                                if len(pending_buf) - idx > 16:
                                    yield {"type": "token", "text": pending_buf}
                                    pending_buf = ""
                                elif idx > 0:
                                    yield {"type": "token", "text": pending_buf[:idx]}
                                    pending_buf = pending_buf[idx:]
                            else:
                                if pending_buf:
                                    yield {"type": "token", "text": pending_buf}
                                pending_buf = ""
                            break
                        if "</lumen_actions>" in pending_buf:
                            _, after = pending_buf.split("</lumen_actions>", 1)
                            in_action_block = False
                            pending_buf = after
                            continue
                        # Inside the plan: keep only a tail that could still
                        # complete a split closing tag (bounds memory).
                        if len(pending_buf) > 32:
                            pending_buf = pending_buf[-32:]
                        break
                except Exception:
                    continue
        if pending_buf and not in_action_block:
            yield {"type": "token", "text": pending_buf}
    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="ignore")[:220]
        except Exception:
            pass
        yield {"type": "error", "error": f"API HTTP {e.code}: {err_body or e.reason}"}
        return
    except Exception as exc:
        yield {"type": "error", "error": f"Ошибка подключения к API: {exc}"}
        return

    full_text = "".join(full_parts)
    if full_text and use_cache:
        cache.put(model, prompt, full_text)

    clean_reply, plan = extract_action_block(full_text)
    applied = apply_agent_plan(plan, storage, mods, on_action=on_action) if plan else {}
    yield {
        "type": "done",
        "reply": clean_reply or "Готово.",
        "applied": applied,
        "cached": False,
        "mode": "api_stream",
        "settings": storage.get_settings(),
        "mods": mods.list_mods(),
    }
