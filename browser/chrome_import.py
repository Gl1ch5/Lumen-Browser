"""Import bookmarks, speed-dial shortcuts, history, and cookies from Google Chrome into Lumen."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import datetime
import json
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
from typing import Any

from .storage import BrowserStorage, normalize_input_to_url, shorten_display_url

logger = logging.getLogger("lumen.chrome_import")


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _dpapi_unprotect(encrypted: bytes) -> bytes | None:
    if not encrypted:
        return None
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    buf = (ctypes.c_ubyte * len(encrypted)).from_buffer_copy(encrypted)
    in_blob = _DATA_BLOB(len(encrypted), buf)
    out_blob = _DATA_BLOB()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    )
    if not ok:
        return None
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def get_chrome_user_data_dir() -> Path:
    local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local_app) / "Google" / "Chrome" / "User Data"


def _kernel32_fs() -> Any:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.GetFileSizeEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong)]
    k32.GetFileSizeEx.restype = wintypes.BOOL
    k32.ReadFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    k32.ReadFile.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL
    return k32


def _copy_with_share(src: Path, dst: Path) -> bool:
    try:
        shutil.copy2(src, dst)
        return dst.is_file() and dst.stat().st_size > 0
    except PermissionError:
        pass
    except Exception:
        return False

    k32 = _kernel32_fs()
    GENERIC_READ = 0x80000000
    FILE_SHARE_ALL = 0x00000001 | 0x00000002 | 0x00000004
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80
    INVALID_HANDLE = wintypes.HANDLE(-1).value

    h = k32.CreateFileW(str(src), GENERIC_READ, FILE_SHARE_ALL, None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
    if not h or h == INVALID_HANDLE:
        return False
    try:
        sz = ctypes.c_longlong(0)
        if not k32.GetFileSizeEx(h, ctypes.byref(sz)) or sz.value <= 0:
            return False
        total = int(sz.value)
        buf = (ctypes.c_ubyte * min(total, 1024 * 1024))()
        read_bytes = wintypes.DWORD(0)
        written = 0
        with open(dst, "wb") as out:
            remaining = total
            while remaining > 0:
                chunk_sz = min(remaining, len(buf))
                if not k32.ReadFile(h, buf, chunk_sz, ctypes.byref(read_bytes), None):
                    break
                n = int(read_bytes.value)
                if n <= 0:
                    break
                out.write(bytes(buf[:n]))
                written += n
                remaining -= n
        if written <= 0:
            dst.unlink(missing_ok=True)
            return False
        return dst.is_file() and dst.stat().st_size > 0
    except Exception:
        dst.unlink(missing_ok=True)
        return False
    finally:
        k32.CloseHandle(h)


def _is_file_locked(path: Path) -> bool:
    if not path.is_file():
        return False
    k32 = _kernel32_fs()
    INVALID_HANDLE = wintypes.HANDLE(-1).value
    h = k32.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if not h or h == INVALID_HANDLE:
        return True
    k32.CloseHandle(h)
    return False

def _get_chrome_master_key(user_data_dir: Path) -> bytes | None:
    ls_path = user_data_dir / "Local State"
    if not ls_path.is_file():
        return None
    try:
        data = json.loads(ls_path.read_text(encoding="utf-8", errors="ignore"))
        enc_key_b64 = (data.get("os_crypt") or {}).get("encrypted_key")
        if not enc_key_b64:
            return None
        raw = base64.b64decode(enc_key_b64)
        if raw.startswith(b"DPAPI"):
            raw = raw[5:]
        return _dpapi_unprotect(raw)
    except Exception:
        logger.debug("Failed reading Chrome master key", exc_info=True)
        return None


def _decrypt_cookie_value(enc_val: bytes, plain_val: str, master_key: bytes | None) -> tuple[str, str]:
    """Return (value, status) where status in ('ok', 'v20', 'failed')."""
    if plain_val:
        return plain_val, "ok"
    if not enc_val:
        return "", "ok"
    if enc_val.startswith(b"v20"):
        return "", "v20"
    if enc_val.startswith((b"v10", b"v11")):
        if not master_key or len(enc_val) < 3 + 12 + 16:
            return "", "failed"
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            nonce = enc_val[3:15]
            ciphertext = enc_val[15:]
            dec = AESGCM(master_key).decrypt(nonce, ciphertext, None)
            # Chrome >= 130 prepends a 32-byte SHA256 domain hash to the plaintext.
            # A real hash is uniformly random bytes, so it is essentially never all
            # printable ASCII. Detect the prefix by that signal (NOT by whether the
            # whole blob decodes as UTF-8, which glued hash bytes onto the value or
            # stripped real value bytes in both directions).
            if len(dec) > 32:
                prefix_is_text = all(0x20 <= b <= 0x7E for b in dec[:32])
                try:
                    rest_text = dec[32:].decode("utf-8")
                except UnicodeDecodeError:
                    rest_text = None
                if not prefix_is_text and rest_text is not None:
                    return rest_text, "ok"
            try:
                return dec.decode("utf-8"), "ok"
            except UnicodeDecodeError:
                return dec.decode("utf-8", errors="replace"), "ok"
        except Exception:
            return "", "failed"
    # Legacy DPAPI
    raw = _dpapi_unprotect(enc_val)
    if raw is not None:
        return raw.decode("utf-8", errors="ignore"), "ok"
    return "", "failed"


def _walk_chrome_bookmarks(node: dict[str, Any], folder: str, out: list[dict[str, str]]) -> None:
    if not isinstance(node, dict):
        return
    ntype = node.get("type")
    if ntype == "url":
        url = str(node.get("url") or "").strip()
        name = str(node.get("name") or "").strip()
        if url.startswith(("http://", "https://")):
            out.append({"url": url, "title": name or shorten_display_url(url), "folder": folder or "Chrome"})
        return
    next_folder = str(node.get("name") or folder or "Chrome")
    for ch in node.get("children") or []:
        _walk_chrome_bookmarks(ch, next_folder, out)


def _read_chrome_bookmarks(profile_dir: Path) -> list[dict[str, str]]:
    bm_path = profile_dir / "Bookmarks"
    if not bm_path.is_file():
        return []
    try:
        data = json.loads(bm_path.read_text(encoding="utf-8", errors="ignore"))
        roots = data.get("roots") or {}
        out: list[dict[str, str]] = []
        for root_key, root_label in (("bookmark_bar", "Панель закладок"), ("other", "Другие закладки"), ("synced", "Мобильные закладки")):
            root_node = roots.get(root_key)
            if isinstance(root_node, dict):
                _walk_chrome_bookmarks(root_node, root_label, out)
        return out
    except Exception:
        logger.debug("Failed reading Chrome Bookmarks", exc_info=True)
        return []


def _read_chrome_top_sites(profile_dir: Path, limit: int = 10) -> list[dict[str, str]]:
    ts_path = profile_dir / "Top Sites"
    if not ts_path.is_file():
        return []
    tmp = Path(tempfile.gettempdir()) / f"lumen_chrome_ts_{os.getpid()}.db"
    try:
        if not _copy_with_share(ts_path, tmp):
            return []
        conn = sqlite3.connect(str(tmp))
        try:
            rows = conn.execute("SELECT url, title FROM top_sites ORDER BY url_rank ASC LIMIT ?", (limit,)).fetchall()
            out = []
            for url, title in rows:
                u = str(url or "").strip()
                if u.startswith(("http://", "https://")):
                    out.append({"url": u, "title": str(title or "").strip() or shorten_display_url(u)})
            return out
        finally:
            conn.close()
    except Exception:
        return []
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def _read_chrome_history(profile_dir: Path, limit: int = 200) -> list[dict[str, str]]:
    hist_path = profile_dir / "History"
    if not hist_path.is_file():
        return []
    tmp = Path(tempfile.gettempdir()) / f"lumen_chrome_hist_{os.getpid()}.db"
    try:
        if not _copy_with_share(hist_path, tmp):
            return []
        conn = sqlite3.connect(str(tmp))
        try:
            rows = conn.execute(
                "SELECT url, title FROM urls WHERE hidden = 0 ORDER BY last_visit_time DESC LIMIT ?",
                (limit,),
            ).fetchall()
            out = []
            for url, title in rows:
                u = str(url or "").strip()
                if u.startswith(("http://", "https://")):
                    out.append({"url": u, "title": str(title or "").strip() or shorten_display_url(u)})
            return out
        finally:
            conn.close()
    except Exception:
        return []
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def _chrome_time_to_unix(chrome_us: int) -> int:
    if not chrome_us or chrome_us <= 0:
        return 0
    # Chrome timestamp: microseconds since 1601-01-01
    unix = int(chrome_us / 1_000_000 - 11644473600)
    return unix if unix > 0 else 0


def _read_chrome_cookies(user_data_dir: Path, profile_dir: Path) -> dict[str, Any]:
    ck_path = profile_dir / "Network" / "Cookies"
    if not ck_path.is_file():
        ck_path = profile_dir / "Cookies"
    if not ck_path.is_file():
        return {"cookies": [], "locked": False, "v20_skipped": 0, "found": False}

    if _is_file_locked(ck_path):
        return {"cookies": [], "locked": True, "v20_skipped": 0, "found": True}

    master_key = _get_chrome_master_key(user_data_dir)
    tmp = Path(tempfile.gettempdir()) / f"lumen_chrome_ck_{os.getpid()}.db"
    try:
        if not _copy_with_share(ck_path, tmp):
            return {"cookies": [], "locked": True, "v20_skipped": 0, "found": True}
        conn = sqlite3.connect(str(tmp))
        try:
            rows = conn.execute(
                "SELECT host_key, name, value, encrypted_value, path, expires_utc, is_secure, is_httponly FROM cookies"
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        logger.exception("Failed reading Chrome cookies SQLite")
        return {"cookies": [], "locked": False, "v20_skipped": 0, "found": True}
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass

    cookies: list[dict[str, Any]] = []
    v20_skipped = 0
    for host_key, name, plain_val, enc_val, cpath, expires_utc, is_sec, is_http in rows:
        val, status = _decrypt_cookie_value(bytes(enc_val or b""), str(plain_val or ""), master_key)
        if status == "v20":
            v20_skipped += 1
            continue
        if status != "ok" or not name or not host_key:
            continue
        cookies.append(
            {
                "domain": str(host_key),
                "name": str(name),
                "value": val,
                "path": str(cpath or "/"),
                "expires": _chrome_time_to_unix(int(expires_utc or 0)),
                "secure": bool(is_sec),
                "httpOnly": bool(is_http),
            }
        )
    return {"cookies": cookies, "locked": False, "v20_skipped": v20_skipped, "found": True}


def inspect_chrome_profiles() -> dict[str, Any]:
    """Return available Google Chrome profiles and item counts without modifying data."""
    ud = get_chrome_user_data_dir()
    if not ud.is_dir():
        return {"installed": False, "profiles": []}

    # Friendly names from Local State
    info_cache: dict[str, Any] = {}
    try:
        ls = json.loads((ud / "Local State").read_text(encoding="utf-8", errors="ignore"))
        info_cache = (ls.get("profile") or {}).get("info_cache") or {}
    except Exception:
        pass

    profiles: list[dict[str, Any]] = []
    for entry in sorted(ud.iterdir(), key=lambda p: p.name):
        if not entry.is_dir():
            continue
        if entry.name != "Default" and not entry.name.startswith("Profile "):
            continue
        bms = _read_chrome_bookmarks(entry)
        ts = _read_chrome_top_sites(entry, limit=12)
        ck_path = entry / "Network" / "Cookies"
        if not ck_path.is_file():
            ck_path = entry / "Cookies"
        display_name = str((info_cache.get(entry.name) or {}).get("name") or entry.name)
        profiles.append(
            {
                "id": entry.name,
                "name": display_name,
                "bookmarks_count": len(bms),
                "shortcuts_count": len(ts) if ts else min(8, len(bms)),
                "has_history": (entry / "History").is_file(),
                "has_cookies": ck_path.is_file(),
                "cookies_locked": _is_file_locked(ck_path) if ck_path.is_file() else False,
            }
        )

    return {"installed": len(profiles) > 0, "profiles": profiles}


def _close_chrome_gracefully(profile: str = "Default") -> bool:
    try:
        subprocess.run(
            ["taskkill", "/IM", "chrome.exe"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000,
            timeout=3,
        )
        pdir = get_chrome_user_data_dir() / profile
        ck = pdir / "Network" / "Cookies"
        if not ck.is_file():
            ck = pdir / "Cookies"
        for _ in range(18):
            time.sleep(0.2)
            if not _is_file_locked(ck):
                return True
    except Exception:
        pass
    return False

def import_from_chrome(
    storage: BrowserStorage,
    profile: str = "Default",
    import_bookmarks: bool = True,
    import_shortcuts: bool = True,
    import_history: bool = False,
    import_cookies: bool = True,
    close_chrome_if_locked: bool = False,
) -> dict[str, Any]:
    """Import selected data from Chrome profile into BrowserStorage and return cookies for WebView2."""
    ud = get_chrome_user_data_dir()
    profile_dir = ud / profile
    if not profile_dir.is_dir():
        return {"ok": False, "error": f"Профиль Chrome «{profile}» не найден"}

    res: dict[str, Any] = {
        "ok": True,
        "profile": profile,
        "bookmarks_imported": 0,
        "shortcuts_imported": 0,
        "history_imported": 0,
        "cookies_imported": 0,
        "cookies_v20_skipped": 0,
        "cookies_locked": False,
        "cookies": [],
    }

    bms = _read_chrome_bookmarks(profile_dir) if (import_bookmarks or import_shortcuts) else []

    if import_bookmarks and bms:
        for bm in bms:
            try:
                storage.add_bookmark(bm["url"], bm["title"], folder=bm["folder"])
                res["bookmarks_imported"] += 1
            except Exception:
                pass

    if import_shortcuts:
        top = _read_chrome_top_sites(profile_dir, limit=8)
        if not top and bms:
            top = [{"url": b["url"], "title": b["title"]} for b in bms[:8]]
        for sc in top:
            try:
                storage.add_shortcut(sc["title"], sc["url"])
                res["shortcuts_imported"] += 1
            except Exception:
                pass

    if import_history:
        hist = _read_chrome_history(profile_dir, limit=200)
        for h in hist:
            try:
                storage.add_history(h["url"], h["title"])
                res["history_imported"] += 1
            except Exception:
                pass

    if import_cookies:
        ck_res = _read_chrome_cookies(ud, profile_dir)
        if ck_res.get("locked") and close_chrome_if_locked:
            _close_chrome_gracefully(profile)
            ck_res = _read_chrome_cookies(ud, profile_dir)
        res["cookies_v20_skipped"] = int(ck_res.get("v20_skipped") or 0)
        res["cookies_locked"] = bool(ck_res.get("locked"))
        cookies = ck_res.get("cookies") or []
        res["cookies"] = cookies
        res["cookies_imported"] = len(cookies)

    return res


def parse_cookies_file_content(raw_text: str) -> list[dict[str, Any]]:
    """Parse JSON cookie export or Netscape cookies.txt format."""
    txt = (raw_text or "").strip()
    if not txt:
        return []
    out: list[dict[str, Any]] = []
    if txt.startswith("[") or txt.startswith("{"):
        try:
            data = json.loads(txt)
            if isinstance(data, dict) and isinstance(data.get("cookies"), list):
                data = data["cookies"]
            if isinstance(data, list):
                for c in data:
                    if not isinstance(c, dict):
                        continue
                    name = str(c.get("name") or "").strip()
                    domain = str(c.get("domain") or "").strip()
                    if not name or not domain:
                        continue
                    exp = c.get("expirationDate") or c.get("expires") or 0
                    try:
                        exp_i = int(float(exp))
                    except Exception:
                        exp_i = 0
                    out.append(
                        {
                            "name": name,
                            "value": str(c.get("value") or ""),
                            "domain": domain,
                            "path": str(c.get("path") or "/"),
                            "expires": exp_i,
                            "secure": bool(c.get("secure", False)),
                            "httpOnly": bool(c.get("httpOnly", False)),
                            "hostOnly": bool(c.get("hostOnly", not domain.startswith("."))),
                            "sameSite": str(c.get("sameSite") or ""),
                        }
                    )
            return out
        except Exception:
            return []

    # Netscape cookies.txt
    for line in txt.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, path, sec, exp, name, val = parts[:7]
        try:
            exp_i = int(float(exp))
        except Exception:
            exp_i = 0
        out.append(
            {
                "name": name,
                "value": val,
                "domain": domain,
                "path": path or "/",
                "expires": exp_i,
                "secure": sec.upper() == "TRUE",
                "httpOnly": False,
                "hostOnly": not domain.startswith("."),
                "sameSite": "",
            }
        )
    return out


def inject_cookies_into_webview(core: Any, cookies: list[dict[str, Any]]) -> int:
    """Apply imported cookies directly into CoreWebView2CookieManager (preserving SameSite, hostOnly, HttpOnly, Secure)."""
    if core is None or not cookies:
        return 0
    try:
        from System import DateTime, DateTimeKind
        import Microsoft.Web.WebView2.Core as WVCore
        cm = core.CookieManager
        same_site_enum = getattr(WVCore, "CoreWebView2CookieSameSiteKind", None)
    except Exception:
        return 0

    applied = 0
    now_ts = time.time()
    epoch = DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)
    # Bound the batch: a huge imported cookie file otherwise floods the UI thread
    # with one AddOrUpdateCookieAsync task per cookie.
    max_cookies = 5000
    for c in cookies[:max_cookies]:
        try:
            name = str(c.get("name") or "")
            val = str(c.get("value") or "")
            dom = str(c.get("domain") or "").strip()
            cpath = str(c.get("path") or "/") or "/"
            if not name or not dom:
                continue
            raw_exp = c.get("expires")
            if raw_exp is None:
                raw_exp = c.get("expirationDate")
            try:
                exp = int(float(raw_exp or 0))
            except Exception:
                exp = 0
            if 0 < exp < now_ts:
                continue

            host_only = c.get("hostOnly")
            if name.startswith("__Host-"):
                dom = dom.lstrip(".")
                cpath = "/"
                is_sec = True
            elif name.startswith("__Secure-"):
                if host_only is True:
                    dom = dom.lstrip(".")
                is_sec = True
            else:
                if host_only is True:
                    dom = dom.lstrip(".")
                is_sec = bool(c.get("secure", False))

            same_site_raw = str(c.get("sameSite") or "").strip().lower()
            if same_site_raw in ("no_restriction", "none"):
                is_sec = True

            wv_cookie = cm.CreateCookie(name, val, dom, cpath)
            wv_cookie.IsSecure = is_sec
            wv_cookie.IsHttpOnly = bool(c.get("httpOnly", False))

            if same_site_enum is not None and same_site_raw:
                try:
                    if same_site_raw in ("no_restriction", "none"):
                        wv_cookie.SameSite = getattr(same_site_enum, "None")
                    elif same_site_raw == "strict":
                        wv_cookie.SameSite = same_site_enum.Strict
                    elif same_site_raw == "lax":
                        wv_cookie.SameSite = same_site_enum.Lax
                except Exception:
                    pass

            if 0 < exp < 253402300799:
                try:
                    wv_cookie.Expires = epoch.AddSeconds(float(exp))
                except Exception:
                    pass
            cm.AddOrUpdateCookie(wv_cookie)
            applied += 1
        except Exception:
            continue
    return applied
