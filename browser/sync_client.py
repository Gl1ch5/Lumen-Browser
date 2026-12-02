"""Cloud account sync client for Lumen Browser (login + password via grzxk.ru/lumen-sync)."""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any

from .storage import BrowserStorage

logger = logging.getLogger("lumen.sync")

DEFAULT_SYNC_URL = "https://grzxk.ru/lumen-sync"

_SYNCABLE_SETTING_KEYS = (
    "theme",
    "color_mode",
    "adaptive_theme",
    "auto_dark_sites",
    "adaptive_font",
    "search_engine",
    "homepage_mode",
    "startup_mode",
    "sleep_minutes",
    "discard_minutes",
    "max_active_tabs",
    "adblock_enabled",
    "sponsorblock_enabled",
    "translate_target_lang",
    "translate_auto",
    "translate_blacklist",
    "proxy_enabled",
    "proxy_type",
    "proxy_host",
    "proxy_port",
    "proxy_username",
    "proxy_password",
    "proxy_bypass_local",
    "proxy_blacklist",
)


def _request_json(
    url: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    token_header: str = "",
    local_proxy_url: str | None = None,
    timeout: float = 8.0,
) -> tuple[int, dict[str, Any]]:
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "LumenBrowser/1.0",
    }
    if token_header:
        headers["Authorization"] = f"Bearer {token_header}"
    raw_body = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=raw_body, headers=headers, method=method)

    try:
        if local_proxy_url:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": local_proxy_url, "https": local_proxy_url})
            )
            ctx = opener.open(req, timeout=timeout)
        else:
            ctx = urllib.request.urlopen(req, timeout=timeout)
        with ctx as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
            return int(resp.status), data if isinstance(data, dict) else {}
    except urllib.error.HTTPError as err:
        try:
            payload = json.loads(err.read().decode("utf-8", errors="ignore") or "{}")
        except Exception:
            payload = {"error": f"HTTP {err.code}"}
        return int(err.code), payload if isinstance(payload, dict) else {"error": f"HTTP {err.code}"}
    except Exception as exc:
        return 0, {"error": str(exc) or "Ошибка соединения с сервером"}


def _base_url(settings: dict[str, Any]) -> str:
    u = str(settings.get("sync_url") or DEFAULT_SYNC_URL).strip().rstrip("/")
    return u or DEFAULT_SYNC_URL


def export_sync_payload(storage: BrowserStorage) -> dict[str, Any]:
    s = storage.get_settings()
    portable_settings = {k: s[k] for k in _SYNCABLE_SETTING_KEYS if k in s}
    bookmarks = [
        {"url": b["url"], "title": b.get("title", ""), "folder": b.get("folder", "Bookmarks"), "favicon": b.get("favicon", "")}
        for b in storage.get_bookmarks()
    ]
    shortcuts = [
        {"title": sc.get("title", ""), "url": sc["url"]}
        for sc in storage.get_shortcuts()
    ]
    history = [
        {"url": h["url"], "title": h.get("title", ""), "favicon": h.get("favicon", "")}
        for h in storage.get_history(limit=150)
    ]
    return {
        "v": 1,
        "exported_at": int(time.time()),
        "settings": portable_settings,
        "bookmarks": bookmarks,
        "shortcuts": shortcuts,
        "history": history,
    }


def merge_sync_payload(storage: BrowserStorage, remote_data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(remote_data, dict):
        return storage.get_settings()

    # Merge settings
    remote_settings = remote_data.get("settings")
    updated_settings = storage.get_settings()
    if isinstance(remote_settings, dict):
        patch = {k: v for k, v in remote_settings.items() if k in _SYNCABLE_SETTING_KEYS}
        if patch:
            updated_settings = storage.update_settings(patch)

    # Merge bookmarks (add missing without wiping local)
    existing_bm = {b["url"] for b in storage.get_bookmarks()}
    for bm in remote_data.get("bookmarks") or []:
        if isinstance(bm, dict) and bm.get("url") and bm["url"] not in existing_bm:
            try:
                storage.add_bookmark(bm["url"], bm.get("title", ""), bm.get("folder", "Bookmarks"), bm.get("favicon", ""))
                existing_bm.add(bm["url"])
            except Exception:
                pass

    # Merge shortcuts
    existing_sc = {sc["url"] for sc in storage.get_shortcuts()}
    for sc in remote_data.get("shortcuts") or []:
        if isinstance(sc, dict) and sc.get("url") and sc["url"] not in existing_sc:
            try:
                storage.add_shortcut(sc.get("title", ""), sc["url"])
                existing_sc.add(sc["url"])
            except Exception:
                pass

    # Merge recent history
    existing_hist = {h["url"] for h in storage.get_history(limit=300)}
    for h in reversed(remote_data.get("history") or []):
        if isinstance(h, dict) and h.get("url") and h["url"] not in existing_hist:
            try:
                storage.add_history(h["url"], h.get("title", ""), h.get("favicon", ""))
                existing_hist.add(h["url"])
            except Exception:
                pass

    return updated_settings


def sync_register(
    storage: BrowserStorage,
    user: str,
    password: str,
    local_proxy_url: str | None = None,
) -> dict[str, Any]:
    s = storage.get_settings()
    base = _base_url(s)
    code, resp = _request_json(
        f"{base}/register",
        method="POST",
        body={"user": user.strip(), "pass": password},
        local_proxy_url=local_proxy_url,
    )
    if code != 200 or not resp.get("token"):
        return {"ok": False, "error": resp.get("error") or f"Ошибка регистрации ({code})"}

    storage.update_settings(
        {
            "sync_user": resp["user"],
            "sync_token": resp["token"],
            "sync_last_at": int(time.time()),
        }
    )
    push_res = sync_push(storage, local_proxy_url=local_proxy_url)
    return {
        "ok": True,
        "user": resp["user"],
        "pushed": bool(push_res.get("ok")),
        "settings": storage.get_settings(),
    }


def sync_login(
    storage: BrowserStorage,
    user: str,
    password: str,
    local_proxy_url: str | None = None,
) -> dict[str, Any]:
    s = storage.get_settings()
    base = _base_url(s)
    code, resp = _request_json(
        f"{base}/login",
        method="POST",
        body={"user": user.strip(), "pass": password},
        local_proxy_url=local_proxy_url,
    )
    if code != 200 or not resp.get("token"):
        return {"ok": False, "error": resp.get("error") or f"Ошибка входа ({code})"}

    storage.update_settings(
        {
            "sync_user": resp["user"],
            "sync_token": resp["token"],
        }
    )
    pull_res = sync_pull_and_merge(storage, local_proxy_url=local_proxy_url)
    sync_push(storage, local_proxy_url=local_proxy_url)
    return {
        "ok": True,
        "user": resp["user"],
        "merged": bool(pull_res.get("ok")),
        "settings": storage.get_settings(),
    }


def sync_logout(storage: BrowserStorage, local_proxy_url: str | None = None) -> dict[str, Any]:
    s = storage.get_settings()
    user = str(s.get("sync_user") or "")
    token = str(s.get("sync_token") or "")
    if user and token:
        _request_json(
            f"{_base_url(s)}/logout",
            method="POST",
            token_header=f"{user}:{token}",
            local_proxy_url=local_proxy_url,
        )
    updated = storage.update_settings({"sync_user": "", "sync_token": "", "sync_last_at": 0})
    return {"ok": True, "settings": updated}


def sync_push(storage: BrowserStorage, local_proxy_url: str | None = None) -> dict[str, Any]:
    s = storage.get_settings()
    user = str(s.get("sync_user") or "")
    token = str(s.get("sync_token") or "")
    if not user or not token:
        return {"ok": False, "error": "Аккаунт не подключён"}
    payload = export_sync_payload(storage)
    code, resp = _request_json(
        f"{_base_url(s)}/data",
        method="PUT",
        body={"data": payload},
        token_header=f"{user}:{token}",
        local_proxy_url=local_proxy_url,
    )
    if code == 401:
        storage.update_settings({"sync_token": ""})
        return {"ok": False, "error": "Сессия синхронизации истекла, войдите снова"}
    if code != 200:
        return {"ok": False, "error": resp.get("error") or f"Ошибка синхронизации ({code})"}
    now = int(time.time())
    storage.update_settings({"sync_last_at": now})
    return {"ok": True, "updated": resp.get("updated", now)}


def sync_pull_and_merge(storage: BrowserStorage, local_proxy_url: str | None = None) -> dict[str, Any]:
    s = storage.get_settings()
    user = str(s.get("sync_user") or "")
    token = str(s.get("sync_token") or "")
    if not user or not token:
        return {"ok": False, "error": "Аккаунт не подключён"}
    code, resp = _request_json(
        f"{_base_url(s)}/data",
        method="GET",
        token_header=f"{user}:{token}",
        local_proxy_url=local_proxy_url,
    )
    if code == 401:
        storage.update_settings({"sync_token": ""})
        return {"ok": False, "error": "Сессия синхронизации истекла, войдите снова"}
    if code != 200:
        return {"ok": False, "error": resp.get("error") or f"Ошибка загрузки ({code})"}
    remote_data = resp.get("data")
    if isinstance(remote_data, dict):
        merge_sync_payload(storage, remote_data)
    now = int(time.time())
    storage.update_settings({"sync_last_at": now})
    return {"ok": True, "has_data": isinstance(remote_data, dict), "settings": storage.get_settings()}
