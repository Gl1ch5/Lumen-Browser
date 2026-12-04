"""Cloud account sync client for Lumen Browser (login + password via grzxk.ru/lumen-sync)."""

from __future__ import annotations

import base64
import json
import logging
import time
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any

from .http_util import build_safe_opener
from .storage import BrowserStorage
from .vault.passwords import dpapi_decrypt, dpapi_encrypt

if TYPE_CHECKING:
    from .vault.passwords import PasswordManager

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
        ctx = build_safe_opener(local_proxy_url).open(req, timeout=timeout)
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


def _store_vault_secret(storage: BrowserStorage, user: str, password: str) -> None:
    if not user or not password:
        return
    try:
        raw = f"lumen-e2e:{user.strip().lower()}:{password}".encode("utf-8")
        enc = base64.b64encode(dpapi_encrypt(raw)).decode("ascii")
        storage.update_settings({"sync_vault_key_dpapi": enc})
    except Exception:
        logger.debug("Failed saving DPAPI vault sync key", exc_info=True)


def _load_vault_secret(storage: BrowserStorage) -> str:
    s = storage.get_settings()
    b64 = str(s.get("sync_vault_key_dpapi") or "").strip()
    if b64:
        try:
            return dpapi_decrypt(base64.b64decode(b64)).decode("utf-8")
        except Exception:
            pass
    # No deterministic fallback: a key derived from sync_user+sync_token is
    # recoverable by anyone who reads the settings DB or controls the sync
    # server, defeating E2E. Vault sync requires the password-derived key
    # stored at login; without it, vault sync is skipped (settings still sync).
    return ""


def export_sync_payload(
    storage: BrowserStorage,
    password_manager: "PasswordManager | None" = None,
) -> dict[str, Any]:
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
    payload: dict[str, Any] = {
        "v": 2,
        "exported_at": int(time.time()),
        "settings": portable_settings,
        "bookmarks": bookmarks,
        "shortcuts": shortcuts,
        "history": history,
    }
    if password_manager is not None and s.get("passwords_sync_enabled", True):
        secret = _load_vault_secret(storage)
        if secret:
            enc_vault = password_manager.export_encrypted_sync(secret)
            if enc_vault:
                payload["encrypted_passwords"] = enc_vault
    return payload


def merge_sync_payload(
    storage: BrowserStorage,
    remote_data: dict[str, Any],
    password_manager: "PasswordManager | None" = None,
) -> dict[str, Any]:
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

    # Merge E2E-encrypted passwords vault if present
    enc_pw = remote_data.get("encrypted_passwords")
    if password_manager is not None and isinstance(enc_pw, dict) and updated_settings.get("passwords_sync_enabled", True):
        secret = _load_vault_secret(storage)
        if secret:
            try:
                password_manager.merge_encrypted_sync(enc_pw, secret)
            except Exception:
                # A decrypt failure here usually means the vault key changed on
                # another device: surface it instead of silently diverging.
                logger.warning("Password vault merge skipped (key mismatch?)", exc_info=True)

    return updated_settings


def sync_register(
    storage: BrowserStorage,
    user: str,
    password: str,
    local_proxy_url: str | None = None,
    password_manager: "PasswordManager | None" = None,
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
    _store_vault_secret(storage, resp["user"], password)
    push_res = sync_push(storage, local_proxy_url=local_proxy_url, password_manager=password_manager)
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
    password_manager: "PasswordManager | None" = None,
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
    _store_vault_secret(storage, resp["user"], password)
    pull_res = sync_pull_and_merge(storage, local_proxy_url=local_proxy_url, password_manager=password_manager)
    # Only push AFTER a successful pull. Pushing when the pull failed (network
    # error / timeout) would full-replace the server snapshot with this device's
    # data and wipe other devices' bookmarks/history/passwords.
    push_res = {"ok": False}
    if pull_res.get("ok"):
        push_res = sync_push(storage, local_proxy_url=local_proxy_url, password_manager=password_manager)
    return {
        "ok": True,
        "user": resp["user"],
        "merged": bool(pull_res.get("ok")),
        "pushed": bool(push_res.get("ok")),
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
    updated = storage.update_settings({"sync_user": "", "sync_token": "", "sync_last_at": 0, "sync_vault_key_dpapi": ""})
    return {"ok": True, "settings": updated}


def sync_push(
    storage: BrowserStorage,
    local_proxy_url: str | None = None,
    password_manager: "PasswordManager | None" = None,
) -> dict[str, Any]:
    s = storage.get_settings()
    user = str(s.get("sync_user") or "")
    token = str(s.get("sync_token") or "")
    if not user or not token:
        return {"ok": False, "error": "Аккаунт не подключён"}
    payload = export_sync_payload(storage, password_manager=password_manager)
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


def sync_pull_and_merge(
    storage: BrowserStorage,
    local_proxy_url: str | None = None,
    password_manager: "PasswordManager | None" = None,
) -> dict[str, Any]:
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
        merge_sync_payload(storage, remote_data, password_manager=password_manager)
    now = int(time.time())
    storage.update_settings({"sync_last_at": now})
    return {"ok": True, "has_data": isinstance(remote_data, dict), "settings": storage.get_settings()}
