"""DPAPI-encrypted local password manager, E2E-encrypted cloud sync, generator & page autofill."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import logging
import os
import secrets
import sqlite3
import string
import threading
import time
from typing import Any
from urllib.parse import urlparse

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..paths import get_db_path

logger = logging.getLogger("lumen.passwords")


# ---- Windows DPAPI (CryptProtectData / CryptUnprotectData) ----

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_DPAPI_ENTROPY = b"LumenBrowser.Vault.v1"


def dpapi_encrypt(plaintext: bytes) -> bytes:
    """Encrypt bytes with Windows DPAPI bound to the current user account."""
    if not plaintext:
        return b""
    in_buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    ent_buf = ctypes.create_string_buffer(_DPAPI_ENTROPY, len(_DPAPI_ENTROPY))
    in_blob = _DATA_BLOB(len(plaintext), in_buf)
    ent_blob = _DATA_BLOB(len(_DPAPI_ENTROPY), ent_buf)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "LumenVault",
        ctypes.byref(ent_blob),
        None,
        None,
        0x01,  # CRYPTPROTECT_UI_FORBIDDEN
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptProtectData failed: {ctypes.get_last_error()}")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)


def dpapi_decrypt(ciphertext: bytes) -> bytes:
    """Decrypt bytes previously encrypted by dpapi_encrypt."""
    if not ciphertext:
        return b""
    in_buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    ent_buf = ctypes.create_string_buffer(_DPAPI_ENTROPY, len(_DPAPI_ENTROPY))
    in_blob = _DATA_BLOB(len(ciphertext), in_buf)
    ent_blob = _DATA_BLOB(len(_DPAPI_ENTROPY), ent_buf)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        ctypes.byref(ent_blob),
        None,
        None,
        0x01,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptUnprotectData failed: {ctypes.get_last_error()}")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)


# ---- E2E Sync Encryption (AES-256-GCM + PBKDF2-SHA256) ----

def _derive_sync_key(secret_material: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256",
        secret_material.encode("utf-8"),
        salt,
        120_000,
        dklen=32,
    )


def encrypt_vault_for_sync(entries: list[dict[str, Any]], secret_material: str) -> dict[str, Any]:
    """Encrypt password vault entries end-to-end with AES-256-GCM before uploading to cloud sync."""
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_sync_key(secret_material, salt)
    plain = json.dumps(entries, ensure_ascii=False).encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, plain, b"lumen-vault-v1")
    return {
        "v": 1,
        "alg": "AES-256-GCM-PBKDF2",
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
        "count": len(entries),
    }


def decrypt_vault_from_sync(blob: dict[str, Any], secret_material: str) -> list[dict[str, Any]]:
    """Decrypt E2E password vault payload from cloud sync."""
    if not isinstance(blob, dict) or not blob.get("ct") or not secret_material:
        return []
    try:
        salt = base64.b64decode(str(blob["salt"]))
        nonce = base64.b64decode(str(blob["nonce"]))
        ct = base64.b64decode(str(blob["ct"]))
        key = _derive_sync_key(secret_material, salt)
        plain = AESGCM(key).decrypt(nonce, ct, b"lumen-vault-v1")
        data = json.loads(plain.decode("utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        logger.warning("Failed decrypting synced password vault (key mismatch or corrupt blob)")
        return []


# ---- Cryptographically Strong Password Generator ----

def generate_password(
    length: int = 18,
    use_upper: bool = True,
    use_lower: bool = True,
    use_digits: bool = True,
    use_symbols: bool = True,
) -> str:
    length = max(8, min(64, int(length or 18)))
    pools: list[str] = []
    if use_lower:
        pools.append("abcdefghijkmnopqrstuvwxyz")
    if use_upper:
        pools.append("ABCDEFGHJKLMNPQRSTUVWXYZ")
    if use_digits:
        pools.append("23456789")
    if use_symbols:
        pools.append("!@#$%^&*-_=+?")
    if not pools:
        pools = [string.ascii_lowercase, string.ascii_uppercase, string.digits]

    chars = [secrets.choice(pool) for pool in pools]
    all_chars = "".join(pools)
    while len(chars) < length:
        chars.append(secrets.choice(all_chars))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars[:length])


def normalize_origin(url_or_host: str) -> tuple[str, str]:
    """Return (origin, host) normalized for matching saved credentials."""
    raw = str(url_or_host or "").strip()
    if not raw:
        return "", ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        p = urlparse(raw)
        host = (p.hostname or "").lower().strip(".")
        if host.startswith("www."):
            host = host[4:]
        scheme = p.scheme or "https"
        port = f":{p.port}" if p.port and p.port not in (80, 443) else ""
        origin = f"{scheme}://{host}{port}" if host else ""
        return origin, host
    except Exception:
        return "", ""


# ---- Local DPAPI SQLite Password Manager ----

class PasswordManager:
    """Thread-safe DPAPI-backed credential vault stored alongside browser.db."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or get_db_path()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS passwords (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    origin TEXT NOT NULL,
                    host TEXT NOT NULL,
                    username TEXT NOT NULL,
                    password_enc BLOB NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(host, username)
                );
                CREATE INDEX IF NOT EXISTS idx_passwords_host ON passwords(host);

                CREATE TABLE IF NOT EXISTS password_never_save (
                    host TEXT PRIMARY KEY,
                    created_at REAL NOT NULL
                );
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def upsert(
        self,
        url_or_origin: str,
        username: str,
        password: str,
        title: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        origin, host = normalize_origin(url_or_origin)
        user = str(username or "").strip()
        pw = str(password or "")
        if not host or not pw:
            raise ValueError("host and password are required")
        enc = dpapi_encrypt(pw.encode("utf-8"))
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO passwords(origin, host, username, password_enc, title, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(host, username) DO UPDATE SET
                    origin = excluded.origin,
                    password_enc = excluded.password_enc,
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE title END,
                    notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE notes END,
                    updated_at = excluded.updated_at
                """,
                (origin, host, user, sqlite3.Binary(enc), title.strip(), notes.strip(), now, now),
            )
            self._conn.execute("DELETE FROM password_never_save WHERE host = ?", (host,))
            self._conn.commit()
            row = self._conn.execute(
                "SELECT id, origin, host, username, title, notes, created_at, updated_at FROM passwords WHERE host = ? AND username = ?",
                (host, user),
            ).fetchone()
        return dict(row) if row else {"origin": origin, "host": host, "username": user}

    def list_entries(self, query: str = "", include_passwords: bool = False) -> list[dict[str, Any]]:
        q = str(query or "").strip().lower()
        with self._lock:
            if q:
                like = f"%{q}%"
                rows = self._conn.execute(
                    """
                    SELECT * FROM passwords
                    WHERE lower(host) LIKE ? OR lower(username) LIKE ? OR lower(title) LIKE ?
                    ORDER BY updated_at DESC
                    """,
                    (like, like, like),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM passwords ORDER BY updated_at DESC").fetchall()

        out: list[dict[str, Any]] = []
        for r in rows:
            item = {
                "id": int(r["id"]),
                "origin": r["origin"],
                "host": r["host"],
                "username": r["username"],
                "title": r["title"],
                "notes": r["notes"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            if include_passwords:
                try:
                    item["password"] = dpapi_decrypt(bytes(r["password_enc"])).decode("utf-8")
                except Exception:
                    item["password"] = ""
            out.append(item)
        return out

    def get_decrypted_password(self, entry_id: int) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT password_enc FROM passwords WHERE id = ?", (int(entry_id),)).fetchone()
        if not row:
            return None
        try:
            return dpapi_decrypt(bytes(row["password_enc"])).decode("utf-8")
        except Exception:
            logger.exception("DPAPI decrypt failed for entry %s", entry_id)
            return None

    def get_for_url(self, url: str) -> list[dict[str, Any]]:
        origin, host = normalize_origin(url)
        if not host:
            return []
        cur_scheme = origin.split("://", 1)[0] if "://" in origin else "https"
        parts = host.split(".")
        candidates = {host}
        if len(parts) >= 2:
            candidates.add(".".join(parts[-2:]))

        with self._lock:
            placeholders = ",".join("?" for _ in candidates)
            rows = self._conn.execute(
                f"SELECT * FROM passwords WHERE host IN ({placeholders}) ORDER BY (host = ?) DESC, updated_at DESC",
                (*candidates, host),
            ).fetchall()

        out: list[dict[str, Any]] = []
        for r in rows:
            # Scheme must match: an https credential is never offered to an
            # http:// page (downgrade / MITM leak).
            saved_origin = str(r["origin"] or "")
            saved_scheme = saved_origin.split("://", 1)[0] if "://" in saved_origin else "https"
            if saved_scheme != cur_scheme:
                continue
            try:
                pw = dpapi_decrypt(bytes(r["password_enc"])).decode("utf-8")
            except Exception:
                continue
            out.append(
                {
                    "id": int(r["id"]),
                    "origin": r["origin"],
                    "host": r["host"],
                    "username": r["username"],
                    "password": pw,
                    "title": r["title"],
                }
            )
        return out

    def has_exact_credential(self, url_or_origin: str, username: str, password: str) -> bool:
        _, host = normalize_origin(url_or_origin)
        if not host:
            return False
        for item in self.get_for_url(url_or_origin):
            if item["host"] == host and item["username"] == username.strip() and item["password"] == password:
                return True
        return False

    def delete(self, entry_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM passwords WHERE id = ?", (int(entry_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def is_never_saved(self, url_or_origin: str) -> bool:
        _, host = normalize_origin(url_or_origin)
        if not host:
            return False
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM password_never_save WHERE host = ?", (host,)).fetchone()
        return row is not None

    def mark_never_save(self, url_or_origin: str) -> None:
        _, host = normalize_origin(url_or_origin)
        if not host:
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO password_never_save(host, created_at) VALUES (?, ?)",
                (host, time.time()),
            )
            self._conn.commit()

    def export_encrypted_sync(self, secret_material: str) -> dict[str, Any] | None:
        if not secret_material:
            return None
        entries = self.list_entries(include_passwords=True)
        slim = [
            {
                "origin": e["origin"],
                "host": e["host"],
                "username": e["username"],
                "password": e["password"],
                "title": e["title"],
                "notes": e["notes"],
                "updated_at": e["updated_at"],
            }
            for e in entries
            if e.get("password")
        ]
        return encrypt_vault_for_sync(slim, secret_material)

    def merge_encrypted_sync(self, blob: dict[str, Any], secret_material: str) -> int:
        remote_items = decrypt_vault_from_sync(blob, secret_material)
        merged = 0
        for item in remote_items:
            if not isinstance(item, dict):
                continue
            origin = str(item.get("origin") or item.get("host") or "").strip()
            user = str(item.get("username") or "").strip()
            pw = str(item.get("password") or "")
            if not origin or not pw:
                continue
            # Last-write-wins by updated_at: never clobber a newer local password
            # with an older remote one (upsert otherwise always overwrites).
            remote_ts = float(item.get("updated_at") or 0)
            _, host_n = normalize_origin(origin)
            with self._lock:
                existing = self._conn.execute(
                    "SELECT updated_at FROM passwords WHERE host = ? AND username = ?",
                    (host_n, user),
                ).fetchone()
            if existing and remote_ts > 0 and float(existing["updated_at"] or 0) >= remote_ts:
                continue
            try:
                self.upsert(
                    origin,
                    user,
                    pw,
                    title=str(item.get("title") or ""),
                    notes=str(item.get("notes") or ""),
                )
                merged += 1
            except Exception:
                pass
        return merged


# ---- Page Autofill & Credential Capture Script ----

PASSWORD_AUTOFILL_JS = r"""
(() => {
  if (window.__lumenPwInit) return;
  window.__lumenPwInit = true;
  if (!/^https?:$/i.test(location.protocol)) return;

  let cachedCreds = [];
  let popupEl = null;
  let activePassInput = null;

  function setNativeValue(el, val) {
    if (!el) return;
    try {
      const proto = Object.getPrototypeOf(el);
      const desc = Object.getOwnPropertyDescriptor(proto, 'value')
        || Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
      if (desc && desc.set) desc.set.call(el, val);
      else el.value = val;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    } catch (_) {}
  }

  function findUsernameInput(passEl) {
    const scope = passEl.form || passEl.closest('form') || document;
    const inputs = Array.from(scope.querySelectorAll('input')).filter((el) => {
      if (el === passEl || el.disabled || el.readOnly) return false;
      const t = (el.type || 'text').toLowerCase();
      if (!['text', 'email', 'tel', ''].includes(t)) return false;
      const r = el.getBoundingClientRect();
      return r.width > 20 && r.height > 10;
    });
    if (!inputs.length) return null;
    // Prefer closest preceding input or one with email/user hints
    const scored = inputs.map((el) => {
      const hint = ((el.name || '') + ' ' + (el.id || '') + ' ' + (el.autocomplete || '') + ' ' + (el.placeholder || '')).toLowerCase();
      let score = 0;
      if (el.type === 'email' || /email|mail|login|user|phone|account/.test(hint)) score += 10;
      if (el.compareDocumentPosition(passEl) & Node.DOCUMENT_POSITION_FOLLOWING) score += 5;
      return { el, score };
    });
    scored.sort((a, b) => b.score - a.score);
    return scored[0].el;
  }

  function hidePopup() {
    if (popupEl) {
      popupEl.remove();
      popupEl = null;
    }
  }

  function showPopupFor(inputEl) {
    hidePopup();
    if (!inputEl) return;
    const rect = inputEl.getBoundingClientRect();
    if (rect.width < 20 || rect.height < 10) return;
    const isPass = (inputEl.type || '').toLowerCase() === 'password';
    const passEl = isPass ? inputEl : ((inputEl.form || document).querySelector('input[type="password"]'));
    activePassInput = passEl || inputEl;

    if (!cachedCreds.length && !isPass) return;

    const box = document.createElement('div');
    box.id = 'lumen-pw-popup';
    box.style.cssText = [
      'position:fixed',
      `left:${Math.max(8, Math.min(window.innerWidth - 268, Math.round(rect.left)))}px`,
      `top:${Math.min(window.innerHeight - 160, Math.round(rect.bottom + 4))}px`,
      'width:260px',
      'z-index:2147483647',
      'background:#1c1c1f',
      'color:#f4f4f5',
      'border:1px solid rgba(255,255,255,0.14)',
      'border-radius:8px',
      'padding:4px',
      'font:500 12.5px/1.35 "Segoe UI",Inter,sans-serif',
      'box-shadow:0 8px 24px rgba(0,0,0,0.45)'
    ].join(';');

    cachedCreds.forEach((c) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.style.cssText = 'display:flex;flex-direction:column;align-items:flex-start;width:100%;padding:6px 8px;border:none;border-radius:6px;background:transparent;color:#f4f4f5;cursor:pointer;text-align:left;';
      btn.innerHTML = `<span style="font-weight:600">${(c.username || '(без логина)').replace(/[<>&]/g, '')}</span><span style="font-size:11px;color:#a1a1aa">${(c.host || '').replace(/[<>&]/g, '')} · ••••••••</span>`;
      btn.onmouseenter = () => { btn.style.background = 'rgba(255,255,255,0.08)'; };
      btn.onmouseleave = () => { btn.style.background = 'transparent'; };
      btn.onmousedown = (ev) => {
        ev.preventDefault();
        const uEl = passEl ? findUsernameInput(passEl) : inputEl;
        if (uEl && c.username) setNativeValue(uEl, c.username);
        if (passEl && c.password) setNativeValue(passEl, c.password);
        hidePopup();
      };
      box.appendChild(btn);
    });

    if (isPass) {
      const genBtn = document.createElement('button');
      genBtn.type = 'button';
      genBtn.style.cssText = 'display:block;width:100%;padding:6px 8px;margin-top:2px;border:none;border-top:1px solid rgba(255,255,255,0.08);border-radius:6px;background:transparent;color:#93c5fd;cursor:pointer;text-align:left;font-weight:500;';
      genBtn.textContent = 'Сгенерировать надёжный пароль';
      genBtn.onmouseenter = () => { genBtn.style.background = 'rgba(255,255,255,0.08)'; };
      genBtn.onmouseleave = () => { genBtn.style.background = 'transparent'; };
      genBtn.onmousedown = (ev) => {
        ev.preventDefault();
        try {
          window.chrome.webview.postMessage({ __lumen: 'password_generate' });
        } catch (_) {}
        hidePopup();
      };
      box.appendChild(genBtn);
    }

    document.documentElement.appendChild(box);
    popupEl = box;
  }

  window.__lumenSetCredentials = (items) => {
    cachedCreds = Array.isArray(items) ? items : [];
  };

  window.__lumenFillGeneratedPassword = (pw) => {
    if (activePassInput && pw) {
      setNativeValue(activePassInput, pw);
    }
  };

  document.addEventListener('focusin', (ev) => {
    const el = ev.target;
    if (!el || el.tagName !== 'INPUT') return;
    const t = (el.type || 'text').toLowerCase();
    if (t === 'password' || (['text', 'email'].includes(t) && cachedCreds.length && (el.form || document).querySelector('input[type="password"]'))) {
      showPopupFor(el);
    }
  }, true);

  document.addEventListener('mousedown', (ev) => {
    if (popupEl && !popupEl.contains(ev.target)) hidePopup();
  }, true);

  window.addEventListener('scroll', hidePopup, true);

  function captureFromScope(scope) {
    try {
      const passInputs = Array.from((scope || document).querySelectorAll('input[type="password"]'));
      const filledPass = passInputs.find((p) => p.value && p.value.length >= 2);
      if (!filledPass) return;
      const userEl = findUsernameInput(filledPass);
      const username = userEl ? (userEl.value || '').trim() : '';
      window.chrome.webview.postMessage({
        __lumen: 'password_capture',
        url: location.href,
        origin: location.origin,
        title: document.title || location.hostname,
        username,
        password: filledPass.value
      });
    } catch (_) {}
  }

  document.addEventListener('submit', (ev) => {
    captureFromScope(ev.target);
  }, true);

  document.addEventListener('click', (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest('button, input[type="submit"]') : null;
    if (btn) {
      setTimeout(() => captureFromScope(btn.form || document), 40);
    }
  }, true);
})();
"""


def build_autofill_push_js(credentials: list[dict[str, Any]]) -> str:
    safe = [
        {
            "id": c["id"],
            "host": c["host"],
            "username": c["username"],
            "password": c["password"],
        }
        for c in credentials
    ]
    return f"if (window.__lumenSetCredentials) window.__lumenSetCredentials({json.dumps(safe, ensure_ascii=False)});"
