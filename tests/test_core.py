"""Fast headless unit tests for Lumen Browser core modules & built-in proxy router."""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from browser.memory import get_browser_memory_mb, is_blocked_tracker_url
from browser.proxy import (
    LocalProxyRouter,
    ProxyRuleSet,
    add_host_to_blacklist,
    extract_host,
    remove_host_from_blacklist,
    test_proxy_connection,
)
from browser.server import LocalBrowserServer
from browser.storage import BrowserStorage, normalize_input_to_url, shorten_display_url
from browser.theme_utils import compute_adaptive_palette, contrast_ratio
from browser.tools_features import (
    build_sponsorblock_js,
    extract_youtube_video_id,
    format_cookies_json,
    format_cookies_netscape,
)
from browser.chrome_import import parse_cookies_file_content
from browser.extension_bridge import ExtensionBridgeServer, is_allowed_extension_origin
from browser.mods import ModManager
from browser.page_cache import CompressedPageCache
from browser.ram_optimizer import get_low_ram_chromium_args, is_youtube_bloat_url
from browser.settings_agent import AgentResponseCache, apply_agent_plan, extract_action_block, stream_agent_chat
from browser.sync_client import export_sync_payload, merge_sync_payload
from browser.translator import (
    add_host_to_translate_blacklist,
    is_translate_blocked,
    remove_host_from_translate_blacklist,
)
from browser.chrome_parity.permissions import SitePermissionsManager, normalize_permission_kind
from browser.chrome_parity.reader_mode import ReadingListManager
from browser.media.crash_recovery import CrashRecoveryManager, build_restore_state_js
from browser.media.downloads_manager import (
    DownloadsManager,
    classify_download_kind,
    guess_download_mime,
    is_previewable_file,
    parse_webview_download_state,
)
from browser.media.favicon_cache import FaviconCache
from browser.media.wallpaper_cache import WallpaperCache
from browser.system.single_instance import (
    SingleInstanceServer,
    parse_launch_argv,
    try_forward_to_running_instance,
)
from browser.system.updater import is_newer_version, parse_version, select_best_asset
from browser.system.win32_process import is_pid_alive
from browser.system.windows_integration import get_integration_status
from browser.vault.passwords import (
    PasswordManager,
    decrypt_vault_from_sync,
    dpapi_decrypt,
    dpapi_encrypt,
    encrypt_vault_for_sync,
    generate_password,
)
from installer.setup_main import parse_args as parse_setup_args
from installer.version_info import render_version_info


def check(cond: bool, msg: str = "") -> None:
    """Assertion helper with a message (used by the v7.2 regression tests)."""
    assert cond, msg


def _post(url: str, payload: dict, headers: dict | None = None) -> dict:
    """POST JSON to the local API and return the decoded body (or {_status} on error)."""
    import urllib.request
    import urllib.error
    data = json.dumps(payload).encode()
    h = {"Content-Type": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read())
        except Exception:
            return {"_status": e.code}


def test_url_helpers() -> None:
    assert normalize_input_to_url("google.com") == "https://google.com"
    assert normalize_input_to_url("https://github.com/user") == "https://github.com/user"
    assert normalize_input_to_url("localhost:8080/api") == "http://localhost:8080/api"
    assert normalize_input_to_url("lumen://settings") == "lumen://settings"
    assert normalize_input_to_url("python webview2") == "https://www.google.com/search?q=python+webview2"
    assert normalize_input_to_url("hello world", "duckduckgo") == "https://duckduckgo.com/?q=hello+world"

    assert shorten_display_url("https://www.google.com/search?q=test") == "google.com/search"
    assert shorten_display_url("https://www.youtube.com/watch?v=123") == "youtube.com/watch"
    assert shorten_display_url("lumen://newtab") == "google.com"
    assert shorten_display_url("lumen://settings") == "lumen / settings"


def test_tracker_blocker() -> None:
    assert is_blocked_tracker_url("https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js")
    assert is_blocked_tracker_url("https://stats.g.doubleclick.net/r/collect")
    assert not is_blocked_tracker_url("https://www.google.com/search?q=lumen")
    assert not is_blocked_tracker_url("https://github.com/torvalds/linux")
    assert not is_blocked_tracker_url("lumen://newtab")


def test_proxy_rules() -> None:
    assert extract_host("https://Sub.VK.com/feed?id=1") == "sub.vk.com"
    assert extract_host("example.org:8443") == "example.org"

    bl = """
    # comments ignored
    vk.com
    *.ru
    https://habr.com/ru/
    192.168.10.0/24
    =exact-only.net
    *telemetry*
    """
    rules = ProxyRuleSet(bl, bypass_local=True)
    assert rules.is_bypassed("localhost")
    assert rules.is_bypassed("127.0.0.1")
    assert rules.is_bypassed("my-nas.local")
    assert rules.is_bypassed("192.168.1.5")
    assert rules.is_bypassed("vk.com")
    assert rules.is_bypassed("m.vk.com")
    assert rules.is_bypassed("yandex.ru")
    assert rules.is_bypassed("habr.com")
    assert rules.is_bypassed("sub.habr.com")
    assert rules.is_bypassed("192.168.10.42")
    assert rules.is_bypassed("exact-only.net")
    assert not rules.is_bypassed("sub.exact-only.net")
    assert rules.is_bypassed("edge.telemetry.microsoft.com")
    assert not rules.is_bypassed("google.com")
    assert not rules.is_bypassed("github.com")

    bl2 = add_host_to_blacklist("vk.com", "youtube.com")
    assert "youtube.com" in bl2
    bl3 = remove_host_from_blacklist(bl2, "m.vk.com")
    assert "vk.com" not in bl3 and "youtube.com" in bl3


def test_proxy_router_protocols_and_bypass() -> None:
    # 1. Mock SOCKS5 server (requires user='u1', pass='p1', echoes payload on target.example:443)
    socks5_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    socks5_srv.bind(("127.0.0.1", 0))
    socks5_srv.listen(4)
    s5_port = socks5_srv.getsockname()[1]
    seen_targets: list[str] = []

    def _run_s5() -> None:
        while True:
            try:
                conn, _ = socks5_srv.accept()
            except OSError:
                break
            try:
                ver, nmethods = conn.recv(2)
                methods = conn.recv(nmethods)
                assert ver == 5 and 2 in methods
                conn.sendall(b"\x05\x02")
                aver, ulen = conn.recv(2)
                user = conn.recv(ulen).decode()
                plen = conn.recv(1)[0]
                pw = conn.recv(plen).decode()
                assert aver == 1 and user == "u1" and pw == "p1"
                conn.sendall(b"\x01\x00")
                hdr = conn.recv(4)
                assert hdr[0] == 5 and hdr[1] == 1 and hdr[3] == 3
                dlen = conn.recv(1)[0]
                host = conn.recv(dlen).decode()
                port = struct.unpack("!H", conn.recv(2))[0]
                seen_targets.append(f"s5:{host}:{port}")
                conn.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
                data = conn.recv(1024)
                if data:
                    conn.sendall(b"S5_OK:" + data)
            finally:
                conn.close()

    threading.Thread(target=_run_s5, daemon=True).start()

    # 2. Mock HTTP CONNECT proxy (requires Basic u2:p2)
    http_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    http_srv.bind(("127.0.0.1", 0))
    http_srv.listen(4)
    hp_port = http_srv.getsockname()[1]

    def _run_hp() -> None:
        expected = "Basic " + base64.b64encode(b"u2:p2").decode()
        while True:
            try:
                conn, _ = http_srv.accept()
            except OSError:
                break
            try:
                req = b""
                while b"\r\n\r\n" not in req:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    req += chunk
                text = req.decode("latin-1")
                assert "CONNECT proxy-test.org:443" in text
                assert f"Proxy-Authorization: {expected}" in text
                seen_targets.append("http:proxy-test.org:443")
                conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                data = conn.recv(1024)
                if data:
                    conn.sendall(b"HP_OK:" + data)
            finally:
                conn.close()

    threading.Thread(target=_run_hp, daemon=True).start()

    # 3. Direct target echo server (to verify blacklist bypass connects directly!)
    direct_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    direct_srv.bind(("127.0.0.1", 0))
    direct_srv.listen(4)
    dir_port = direct_srv.getsockname()[1]

    def _run_direct() -> None:
        while True:
            try:
                conn, _ = direct_srv.accept()
            except OSError:
                break
            try:
                data = conn.recv(1024)
                if data:
                    conn.sendall(b"DIRECT:" + data)
            finally:
                conn.close()

    threading.Thread(target=_run_direct, daemon=True).start()

    router = LocalProxyRouter(
        {
            "proxy_enabled": True,
            "proxy_type": "socks5",
            "proxy_host": "127.0.0.1",
            "proxy_port": s5_port,
            "proxy_username": "u1",
            "proxy_password": "p1",
            "proxy_bypass_local": False,
            "proxy_blacklist": "127.0.0.1",
        }
    )
    r_port = router.start()
    try:
        # Test A: Non-blacklisted host goes through SOCKS5 with auth & domain ATYP=3
        with socket.create_connection(("127.0.0.1", r_port), timeout=5) as c:
            c.sendall(b"CONNECT target.example:443 HTTP/1.1\r\nHost: target.example:443\r\n\r\n")
            resp = c.recv(4096)
            assert b"200 Connection Established" in resp
            c.sendall(b"ping")
            assert c.recv(4096) == b"S5_OK:ping"
        assert "s5:target.example:443" in seen_targets

        # Test B: Switch live to HTTP proxy with auth
        router.update_config(
            {
                "proxy_enabled": True,
                "proxy_type": "http",
                "proxy_host": "127.0.0.1",
                "proxy_port": hp_port,
                "proxy_username": "u2",
                "proxy_password": "p2",
                "proxy_bypass_local": False,
                "proxy_blacklist": "127.0.0.1",
            }
        )
        with socket.create_connection(("127.0.0.1", r_port), timeout=5) as c:
            c.sendall(b"CONNECT proxy-test.org:443 HTTP/1.1\r\nHost: proxy-test.org:443\r\n\r\n")
            resp = c.recv(4096)
            assert b"200 Connection Established" in resp
            c.sendall(b"hello")
            assert c.recv(4096) == b"HP_OK:hello"
        assert "http:proxy-test.org:443" in seen_targets

        # Test C: Blacklisted host (127.0.0.1) bypasses dead/unreachable upstream proxy completely!
        router.update_config(
            {
                "proxy_enabled": True,
                "proxy_type": "socks5",
                "proxy_host": "127.0.0.1",
                "proxy_port": 1,  # unreachable dead proxy port!
                "proxy_bypass_local": False,
                "proxy_blacklist": "127.0.0.1",
            }
        )
        with socket.create_connection(("127.0.0.1", r_port), timeout=5) as c:
            c.sendall(f"CONNECT 127.0.0.1:{dir_port} HTTP/1.1\r\nHost: 127.0.0.1:{dir_port}\r\n\r\n".encode())
            resp = c.recv(4096)
            assert b"200 Connection Established" in resp
            c.sendall(b"fast")
            assert c.recv(4096) == b"DIRECT:fast"

        # Test D: test_proxy_connection helper against mock SOCKS5
        probe = test_proxy_connection(
            {
                "proxy_type": "socks5",
                "proxy_host": "127.0.0.1",
                "proxy_port": s5_port,
                "proxy_username": "u1",
                "proxy_password": "p1",
            },
            test_host="target.example",
            test_port=443,
        )
        assert probe["ok"] is True and probe["latency_ms"] >= 1
    finally:
        router.stop()
        socks5_srv.close()
        http_srv.close()
        direct_srv.close()


def test_storage_and_server() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "test.db")
        st = BrowserStorage(db_path=db_path)

        # Settings (Fluent UI default)
        s0 = st.get_settings()
        assert s0["theme"] == "fluent"
        assert s0["search_engine"] == "google"
        assert s0["proxy_enabled"] is False
        s1 = st.update_settings({"theme": "oneui", "color_mode": "light", "sleep_minutes": 5, "proxy_blacklist": "vk.com"})
        assert s1["theme"] == "oneui" and s1["color_mode"] == "light" and s1["sleep_minutes"] == 5
        assert s1["proxy_blacklist"] == "vk.com"

        # History
        st.add_history("https://github.com", "GitHub", "")
        st.add_history("https://github.com", "GitHub Home", "")
        hist = st.get_history("git")
        assert len(hist) == 1 and hist[0]["visit_count"] == 2 and hist[0]["title"] == "GitHub Home"

        # Bookmarks
        assert not st.is_bookmarked("https://github.com")
        assert st.toggle_bookmark("https://github.com", "GitHub") is True
        assert st.is_bookmarked("https://github.com")
        assert len(st.get_bookmarks("Git")) == 1

        # Suggestions
        sugs = st.search_suggestions("git")
        assert len(sugs) >= 1 and sugs[0]["type"] == "bookmark"

        # Downloads
        st.upsert_download("dl1", "https://example.com/a.zip", "a.zip", "/tmp/a.zip", 1000, 500, "in_progress")
        dls = st.get_downloads()
        assert len(dls) == 1 and dls[0]["received_bytes"] == 500

        # Session
        st.save_session([{"url": "https://github.com", "title": "GitHub", "pinned": True}], 0)
        sess = st.load_session()
        assert sess and sess["tabs"][0]["pinned"] is True

        # Local HTTP server + proxy status API
        router = LocalProxyRouter(s1)
        router.start()
        seen_actions: list[tuple[str, dict]] = []
        srv = LocalBrowserServer(
            storage=st,
            on_action=lambda a, p: seen_actions.append((a, p)) or True,
            get_telemetry=lambda: {"total_mb": 42.0},
            proxy_router=router,
        )
        port = srv.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/settings", timeout=5) as r:
                data = json.loads(r.read().decode())
                assert data["theme"] == "oneui"
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/proxy/status?host=m.vk.com", timeout=5) as r:
                pdata = json.loads(r.read().decode())
                assert pdata["host_bypassed"] is True
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/suggest?q=lumen", timeout=5) as r:
                sdata = json.loads(r.read().decode())
                assert sdata["query"] == "lumen" and isinstance(sdata["remote"], list)

            # Verify POST /api/action, /api/settings, /api/shortcuts, /api/downloads/clear & DELETE /api/shortcuts
            def _req(path: str, method: str = "POST", body: dict | None = None) -> dict:
                raw = json.dumps(body).encode("utf-8") if body is not None else None
                # The real frontend always sends application/json on POST (even with
                # an empty body); mirror that so the CSRF guard accepts the request.
                headers = {"Content-Type": "application/json"} if method in ("POST", "PUT", "PATCH") else {}
                req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=raw, method=method, headers=headers)
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return json.loads(resp.read().decode())

            act_res = _req("/api/action", "POST", {"action": "open_internal", "payload": {"page": "settings"}})
            assert act_res["ok"] is True and seen_actions[-1] == ("open_internal", {"page": "settings"})

            upd_res = _req("/api/settings", "POST", {"color_mode": "dark"})
            assert upd_res["color_mode"] == "dark"

            sc_res = _req("/api/shortcuts", "POST", {"title": "Docs", "url": "https://docs.python.org"})
            assert sc_res["id"] > 0 and len(st.get_downloads()) == 1  # /api/shortcuts must not clear downloads!
            assert _req(f"/api/shortcuts/{sc_res['id']}", "DELETE")["ok"] is True

            st.upsert_download("dl2", "https://example.com/b.zip", "b.zip", "/tmp/b.zip", 100, 100, "completed")
            assert len(st.get_downloads()) == 2
            assert _req("/api/downloads/clear", "POST")["ok"] is True
            assert [d["id"] for d in st.get_downloads()] == ["dl1"]
            for asset in (
                "/chrome/index.html",
                "/overlay/index.html",
                "/pages/newtab.html",
                "/pages/settings.html",
                "/pages/history.html",
                "/pages/bookmarks.html",
                "/pages/downloads.html",
                "/shared/themes.css",
                "/shared/icons.js",
                "/fonts/inter-latin-400_700.woff2",
                "/fonts/oneui-cyrillic-400_700.woff2",
            ):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{asset}", timeout=5) as r:
                    assert r.status == 200 and len(r.read()) > 100
        finally:
            srv.stop()
            router.stop()
            st.close()


def test_adaptive_palette_contrast() -> None:
    def _parse_hex(h: str) -> tuple[int, int, int]:
        s = h.lstrip("#")
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)

    # YouTube-like dark background with red accent
    yt = compute_adaptive_palette((15, 15, 15), (255, 0, 0), base_theme="fluent")
    assert yt["isDark"] is True and yt["chromeRgb"] == [15, 15, 15]
    assert contrast_ratio(_parse_hex(yt["vars"]["--text-primary"]), _parse_hex(yt["vars"]["--bg-tab-active"])) >= 7.0
    assert contrast_ratio(_parse_hex(yt["vars"]["--accent"]), (15, 15, 15)) >= 3.5

    # Pure white light site with bright yellow accent -> accent darkened for contrast
    light = compute_adaptive_palette((255, 255, 255), (255, 230, 0), base_theme="fluent")
    assert light["isDark"] is False
    assert contrast_ratio(_parse_hex(light["vars"]["--text-primary"]), _parse_hex(light["vars"]["--bg-tab-active"])) >= 7.0
    assert contrast_ratio(_parse_hex(light["vars"]["--text-secondary"]), _parse_hex(light["vars"]["--bg-tab-active"])) >= 4.5
    assert contrast_ratio(_parse_hex(light["vars"]["--accent"]), (255, 255, 255)) >= 3.5


def test_tools_features() -> None:
    assert extract_youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5s") == "dQw4w9WgXcQ"
    assert extract_youtube_video_id("https://youtu.be/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_youtube_video_id("https://www.youtube.com/shorts/abcdefghijk") == "abcdefghijk"
    assert extract_youtube_video_id("https://github.com/watch?v=123") is None

    cookies = [
        {"name": "SID", "value": "abc123", "domain": ".youtube.com", "path": "/", "secure": True, "httpOnly": True, "session": False, "expires": 1800000000}
    ]
    j = json.loads(format_cookies_json(cookies))
    assert j[0]["name"] == "SID" and j[0]["httpOnly"] is True and j[0]["secure"] is True
    net = format_cookies_netscape(cookies)
    assert "# Netscape HTTP Cookie File" in net and ".youtube.com\tTRUE\t/\tTRUE\t1800000000\tSID\tabc123" in net
    sb_js = build_sponsorblock_js("dQw4w9WgXcQ", [{"start": 10.0, "end": 25.0, "category": "sponsor", "uuid": "u1"}])
    assert "dQw4w9WgXcQ" in sb_js and "Skipped" in sb_js


def test_memory_telemetry() -> None:
    mem = get_browser_memory_mb()
    assert mem["total_mb"] > 0 and mem["app_mb"] > 0 and mem["process_count"] >= 1


def test_translator_blacklist_and_chrome_parsers() -> None:
    bl = add_host_to_translate_blacklist("", "https://github.com/Gl1ch5")
    assert is_translate_blocked("https://gist.github.com/foo", bl)
    assert not is_translate_blocked("https://example.com", bl)
    bl2 = remove_host_from_translate_blacklist(bl, "github.com")
    assert not is_translate_blocked("https://github.com", bl2)

    json_ck = parse_cookies_file_content('[{"name":"SID","value":"123","domain":".google.com","path":"/","secure":true}]')
    assert len(json_ck) == 1 and json_ck[0]["name"] == "SID" and json_ck[0]["secure"] is True

    net_ck = parse_cookies_file_content("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t1800000000\tPREF\tabc\n")
    assert len(net_ck) == 1 and net_ck[0]["domain"] == ".youtube.com" and net_ck[0]["value"] == "abc"


def test_sync_payload_merge() -> None:
    with tempfile.TemporaryDirectory() as td:
        st1 = BrowserStorage(os.path.join(td, "s1.db"))
        st1.add_bookmark("https://example.org/a", "Example A")
        st1.add_shortcut("ExA", "https://example.org/a")
        st1.update_settings({"translate_target_lang": "en", "translate_blacklist": "vk.com"})
        payload = export_sync_payload(st1)

        st2 = BrowserStorage(os.path.join(td, "s2.db"))
        merged = merge_sync_payload(st2, payload)
        assert merged["translate_target_lang"] == "en"
        assert "vk.com" in merged["translate_blacklist"]
        assert any(b["url"] == "https://example.org/a" for b in st2.get_bookmarks())
        assert any(sc["url"] == "https://example.org/a" for sc in st2.get_shortcuts())
        st1.close()
        st2.close()

def test_extension_bridge() -> None:
    assert is_allowed_extension_origin("chrome-extension://abcdefghijklmnop")
    assert is_allowed_extension_origin("edge-extension://123456")
    assert is_allowed_extension_origin("")
    assert not is_allowed_extension_origin("https://evil.example")
    assert not is_allowed_extension_origin("http://localhost:3000")

    with tempfile.TemporaryDirectory() as td:
        st = BrowserStorage(os.path.join(td, "bridge.db"))
        captured: list[dict] = []

        def _on_bundle(payload: dict) -> dict:
            captured.append(payload)
            return {
                "cookies_applied": len(payload.get("cookies") or []),
                "tabs_opened": len(payload.get("tabs") or []),
            }

        bridge = ExtensionBridgeServer(st, on_import_bundle=_on_bundle, ports=(0,))
        port = bridge.start()
        assert port > 0
        try:
            # 1. Ping allowed from chrome-extension://
            req_ping = urllib.request.Request(
                f"http://127.0.0.1:{port}/lumen-bridge/ping",
                headers={"Origin": "chrome-extension://testext"},
            )
            with urllib.request.urlopen(req_ping, timeout=3) as resp:
                ping_data = json.loads(resp.read().decode("utf-8"))
                assert ping_data["ok"] is True and ping_data["app"] == "Lumen Browser"

            # 2. Reject web origin
            req_evil = urllib.request.Request(
                f"http://127.0.0.1:{port}/lumen-bridge/ping",
                headers={"Origin": "https://attacker.example"},
            )
            blocked = False
            try:
                urllib.request.urlopen(req_evil, timeout=3)
            except urllib.error.HTTPError as e:
                blocked = e.code == 403
            assert blocked

            # 3. Full bundle transfer
            bundle = {
                "format": "lumen-chrome-transfer",
                "open_tabs": True,
                "cookies": [
                    {
                        "name": "user_session",
                        "value": "gh_secret_123",
                        "domain": "github.com",
                        "path": "/",
                        "secure": True,
                        "httpOnly": True,
                        "hostOnly": True,
                        "sameSite": "lax",
                        "expirationDate": 2000000000,
                    },
                    {
                        "name": "__Host-user_session_same_site",
                        "value": "gh_ss_456",
                        "domain": ".github.com",
                        "path": "/",
                        "secure": True,
                        "httpOnly": True,
                        "sameSite": "strict",
                        "expirationDate": 2000000000,
                    },
                ],
                "bookmarks": [{"url": "https://github.com/Gl1ch5", "title": "Gl1ch5", "folder": "Dev"}],
                "shortcuts": [{"url": "https://github.com", "title": "GitHub"}],
                "history": [{"url": "https://github.com/Gl1ch5/Lumen-Browser", "title": "Lumen Repo"}],
                "tabs": [{"url": "https://github.com", "title": "GitHub", "pinned": False, "active": True}],
            }
            req_imp = urllib.request.Request(
                f"http://127.0.0.1:{port}/lumen-bridge/import",
                data=json.dumps(bundle).encode("utf-8"),
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Origin": "chrome-extension://testext",
                },
            )
            with urllib.request.urlopen(req_imp, timeout=5) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                assert res["ok"] is True
                assert res["cookies_applied"] == 2
                assert res["bookmarks_imported"] == 1
                assert res["history_imported"] == 1
                assert res["tabs_opened"] == 1

            assert len(captured) == 1
            assert captured[0]["cookies"][0]["sameSite"] == "lax"
            assert captured[0]["cookies"][0]["hostOnly"] is True
            assert any(b["url"] == "https://github.com/Gl1ch5" for b in st.get_bookmarks())
            assert any(h["url"] == "https://github.com/Gl1ch5/Lumen-Browser" for h in st.get_history())
        finally:
            bridge.stop()
            st.close()


def test_ram_cache_mods_and_agent() -> None:
    # 1. RAM optimizer rules
    assert is_youtube_bloat_url("https://www.youtube.com/api/stats/qoe?v=123")
    assert is_youtube_bloat_url("https://www.youtube.com/youtubei/v1/log_event")
    assert not is_youtube_bloat_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    args = get_low_ram_chromium_args({"ram_saver_mode": "aggressive"})
    assert any("max-old-space-size=256" in a for a in args)
    assert any("BackForwardCache" in a for a in args)

    with tempfile.TemporaryDirectory() as td:
        # 2. Compressed disk cache (themes + snapshots)
        pc = CompressedPageCache(Path(td) / "pc")
        pc.save_cached_theme("https://mail.google.com/mail/u/0/", site_theme={"isDark": True, "chromeRgb": [20, 20, 22]}, needs_auto_dark=True, base_theme="fluent", color_mode="dark")
        hit = pc.get_cached_theme("https://mail.google.com/inbox", base_theme="fluent", color_mode="dark")
        assert hit is not None and hit["needs_auto_dark"] is True and hit["site_theme"]["chromeRgb"] == [20, 20, 22]
        assert pc.save_snapshot("https://github.com/Gl1ch5", "Gl1ch5", "hello " * 200)
        assert pc.has_fresh_snapshot("https://github.com/Gl1ch5")
        stats = pc.get_stats()
        assert stats["themes_count"] == 1 and stats["snapshots_count"] == 1
        pc.flush(force=True)
        pc2 = CompressedPageCache(Path(td) / "pc")
        assert pc2.get_cached_theme("mail.google.com", base_theme="fluent", color_mode="dark") is not None

        # 3. Native in-process Mods engine
        mm = ModManager(Path(td) / "mods")
        assert len(mm.list_mods()) >= 4
        mm.toggle_mod("oled-pure-black", True)
        assert "#000000" in mm.get_active_chrome_css()
        mm.upsert_mod({"name": "YT Clean Test", "scope": "page", "match": ["*://*.youtube.com/*"], "page_css": ".ad{display:none}"})
        assert len(mm.get_matching_page_mods("https://www.youtube.com/watch?v=1")) >= 1

        # 4. AI Settings Agent (action extraction, offline stream, live execution, response cache)
        st = BrowserStorage(os.path.join(td, "agent.db"))
        reply, plan = extract_action_block('Готово.\n<lumen_actions>{"settings_patch":{"bar_height_override":42}}</lumen_actions>')
        assert reply == "Готово." and plan["settings_patch"]["bar_height_override"] == 42
        apply_agent_plan(plan, st, mm)
        assert st.get_settings()["bar_height_override"] == 42

        events = list(stream_agent_chat("Создай фиолетовую тему и увеличь верхнюю панель до 40", st, mm))
        assert any(e["type"] == "token" for e in events)
        done = [e for e in events if e["type"] == "done"][-1]
        assert done["settings"]["bar_height_override"] == 40
        assert "ai-violet-theme" in (done["applied"].get("mods_upserted") or [])

        ac = AgentResponseCache(Path(td) / "ac.zlib")
        ac.put("gpt-4o-mini", "тест", "ответ")
        assert ac.get("gpt-4o-mini", "  ТЕСТ ") == "ответ"
        st.close()


def test_v7_systems() -> None:
    # 1. Updater version parsing & asset selection (delta -> update -> setup -> portable)
    assert parse_version("v7.1.0") == (7, 1, 0)
    assert is_newer_version("v7.1.0", "7.0.0")
    assert not is_newer_version("v7.0.0", "7.0.0")
    assets = [
        {"name": "LumenBrowser.exe", "browser_download_url": "https://x/LumenBrowser.exe", "size": 30000000},
        {"name": "LumenBrowserSetup.exe", "browser_download_url": "https://x/Setup.exe", "size": 31000000},
        {"name": "LumenBrowser-delta-7.0.0-to-7.1.0.zip", "browser_download_url": "https://x/delta.zip", "size": 400000},
    ]
    best_onedir = select_best_asset(assets, current_ver="7.0.0", remote_ver="v7.1.0", is_onedir=True)
    assert best_onedir and best_onedir["kind"] == "delta_zip"
    best_port = select_best_asset(assets, current_ver="7.0.0", remote_ver="v7.1.0", is_onedir=False)
    assert best_port and best_port["kind"] == "setup_exe"

    # 2. Win32 process & Windows integration status + installer metadata
    assert is_pid_alive(os.getpid())
    st_win = get_integration_status()
    assert "registered" in st_win and "autostart" in st_win and "defaults" in st_win
    ver_txt = render_version_info("Lumen Browser", "LumenBrowser", "LumenBrowser.exe")
    assert "Lumen Browser" in ver_txt and "LumenBrowser.exe" in ver_txt
    s_args = parse_setup_args(["--silent", "--update", "--dir", "C:\\Temp\\Lumen"])
    assert s_args.silent and s_args.update and s_args.dir == "C:\\Temp\\Lumen"

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)

        # 3. Single-instance argv parser & localhost IPC roundtrip
        sample_html = td_path / "local.html"
        sample_html.write_text("<h1>Hi</h1>", encoding="utf-8")
        parsed = parse_launch_argv(["https://github.com", str(sample_html), "--new-window"])
        assert parsed["new_window"] is True
        assert parsed["urls"][0] == "https://github.com"
        assert parsed["urls"][1].startswith("file:///")

        received: list[dict] = []
        ipc_srv = SingleInstanceServer(on_message=lambda m: (received.append(m), {"ok": True})[1], data_dir=td_path)
        ipc_srv.start()
        try:
            # Simulate second instance with different PID check bypass via direct _send_ipc_payload
            from browser.system.single_instance import _send_ipc_payload
            lock = json.loads((td_path / "instance.json").read_text(encoding="utf-8"))
            resp = _send_ipc_payload(lock["port"], {"token": lock["token"], "action": "open_urls", "urls": ["https://example.com"]})
            assert resp and resp.get("ok") is True
            assert received and received[0]["urls"] == ["https://example.com"]
        finally:
            ipc_srv.stop()

        # 4. Password Manager: DPAPI + AES-256-GCM E2E sync + Generator
        raw_pw = b"Sup3r!Secret#Vault2026"
        enc_dpapi = dpapi_encrypt(raw_pw)
        assert enc_dpapi != raw_pw and dpapi_decrypt(enc_dpapi) == raw_pw
        gen = generate_password(20, use_upper=True, use_lower=True, use_digits=True, use_symbols=True)
        assert len(gen) == 20

        pm = PasswordManager(os.path.join(td, "vault.db"))
        saved = pm.upsert("https://github.com/login", "pavel", "GhPass!99", notes="main")
        assert saved["host"] == "github.com"
        matches = pm.get_for_url("https://gist.github.com/test")
        assert len(matches) == 1 and matches[0]["password"] == "GhPass!99"
        assert pm.has_exact_credential("https://github.com", "pavel", "GhPass!99")

        enc_blob = pm.export_encrypted_sync("secret-key-123")
        assert enc_blob and enc_blob["alg"] == "AES-256-GCM-PBKDF2"
        assert "GhPass!99" not in json.dumps(enc_blob)
        assert decrypt_vault_from_sync(enc_blob, "wrong-key") == []
        pm2 = PasswordManager(os.path.join(td, "vault2.db"))
        assert pm2.merge_encrypted_sync(enc_blob, "secret-key-123") == 1
        assert pm2.get_for_url("https://github.com")[0]["password"] == "GhPass!99"
        pm.close()
        pm2.close()

        # 5. Downloads Manager + numeric .NET enum decoding + HTTP Range preview endpoint
        assert classify_download_kind("report.pdf") == "pdf"
        assert classify_download_kind("clip.mp4") == "video"
        assert is_previewable_file("photo.webp") and not is_previewable_file("installer.exe")
        assert guess_download_mime("doc.pdf") == "application/pdf"

        class _FakeOp:
            def __init__(self, st, can_res=False):
                self.State = st
                self.CanResume = can_res
        assert parse_webview_download_state(_FakeOp(0)) == "in_progress"
        assert parse_webview_download_state(_FakeOp(1, True)) == "paused"
        assert parse_webview_download_state(_FakeOp(1, False)) == "interrupted"
        assert parse_webview_download_state(_FakeOp(2)) == "completed"
        assert parse_webview_download_state(_FakeOp("CoreWebView2DownloadState.Completed")) == "completed"

        # Favicon & Wallpaper local disk cache
        fc = FaviconCache(td_path / "favs")
        svg_bytes, svg_ct, _ = fc.get_favicon("example.com", allow_remote=False)
        assert svg_ct == "image/svg+xml" and b"<svg" in svg_bytes
        wc = WallpaperCache(td_path / "walls")
        assert wc.list_cached() == []
        bad_wp = wc.fetch_and_cache_url("not-a-url")
        assert bad_wp["ok"] is False

        st = BrowserStorage(os.path.join(td, "dl.db"))
        dm = DownloadsManager(st)
        pm_srv = PasswordManager(st.db_path)
        perm_mgr = SitePermissionsManager(st.db_path)
        read_mgr = ReadingListManager(st.db_path)

        pdf_file = td_path / "sample.pdf"
        pdf_file.write_bytes(b"%PDF-1.4\nhello world content")
        st.upsert_download("dl1", "https://example.com/sample.pdf", "sample.pdf", str(pdf_file), 28, 28, "completed", 1.0, 2.0)
        enriched = dm.list_enriched(kind="docs")
        assert len(enriched) == 1 and enriched[0]["previewable"] is True

        srv = LocalBrowserServer(
            storage=st,
            password_manager=pm_srv,
            downloads_manager=dm,
            permissions_manager=perm_mgr,
            reading_list=read_mgr,
        )
        srv.start()
        try:
            req = urllib.request.Request(f"{srv.base_url}/api/downloads/file?id=dl1", headers={"Range": "bytes=0-7"})
            with urllib.request.urlopen(req, timeout=3) as r:
                assert r.status == 206
                assert r.read() == b"%PDF-1.4"
            with urllib.request.urlopen(f"{srv.base_url}/api/system/status", timeout=3) as r:
                sys_st = json.loads(r.read().decode())
                assert "version" in sys_st
        finally:
            srv.stop()

        # 6. Crash Recovery (scroll + non-password forms + crash-loop guard)
        cr = CrashRecoveryManager(td_path / "crash.json")
        cr.update_state("tab1", "https://example.com/form", 0, 540, [
            {"idx": 0, "tag": "input", "type": "text", "id": "q", "name": "q", "value": "hello"},
            {"idx": 1, "tag": "input", "type": "password", "id": "p", "name": "p", "value": "SECRET"},
        ])
        snap = cr.get_snapshot("tab1")
        assert snap and snap["scrollY"] == 540 and len(snap["forms"]) == 1
        js = build_restore_state_js(snap)
        assert "540" in js and "SECRET" not in js
        p1 = cr.record_crash_and_prepare_restore("tab1", "https://example.com/form")
        assert p1["can_auto_recover"] is True
        restored = cr.consume_pending_restore("tab1", "https://example.com/form")
        assert restored and restored["scrollY"] == 540
        for _ in range(3):
            p_loop = cr.record_crash_and_prepare_restore("tab1", "https://example.com/form")
        assert p_loop["can_auto_recover"] is False

        # 7. Chrome-parity Site Permissions & Reading List
        assert normalize_permission_kind("CoreWebView2PermissionKind.Microphone") == "microphone"
        perm_mgr.set_decision("https://meet.google.com/abc", "microphone", "allow")
        assert perm_mgr.get_decision("https://meet.google.com/xyz", "microphone") == "allow"
        read_mgr.add("https://habr.com/post/1", "Статья")
        items_rl = read_mgr.list_items()
        assert len(items_rl) == 1 and items_rl[0]["is_read"] is False
        read_mgr.set_read(items_rl[0]["id"], True)
        assert read_mgr.list_items()[0]["is_read"] is True

        perm_mgr.close()
        read_mgr.close()
        pm_srv.close()
        st.close()

def test_v71_systems() -> None:
    import time
    from types import SimpleNamespace
    from browser.extensions.sponsorblock import (
        SPONSORBLOCK_CATEGORIES,
        _parse_segment_items,
        build_sponsorblock_disable_js,
        build_sponsorblock_js,
        compute_video_hash_prefix,
        normalize_categories,
    )
    from browser.media.downloads_manager import DownloadsManager
    from browser.memory_control import (
        MemoryControlManager,
        TabSnapshotStore,
        evaluate_tab_protection,
    )
    from browser.system.app_icon import (
        ICON_PRESETS,
        build_ico_and_png_from_upload,
        get_preset_paths,
        is_valid_ico,
        list_icon_state,
        resolve_active_icon_paths,
        save_custom_icon,
    )

    # 1. Built-in preset icons + custom PNG/ICO conversion
    assert len(ICON_PRESETS) >= 8
    for p in ICON_PRESETS:
        ico, png = get_preset_paths(p["id"])
        assert ico.is_file() and is_valid_ico(ico.read_bytes()), f"Invalid preset ICO: {p['id']}"
        assert png.is_file() and png.read_bytes().startswith(b"\x89PNG"), f"Invalid preset PNG: {p['id']}"

    default_ico_bytes = get_preset_paths("default")[0].read_bytes()
    default_png_bytes = get_preset_paths("default")[1].read_bytes()
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        # PNG upload -> valid ICO + PNG preview
        ico_out, png_out = build_ico_and_png_from_upload(default_png_bytes, filename="chrome.png")
        assert is_valid_ico(ico_out) and png_out.startswith(b"\x89PNG")
        # ICO upload -> valid ICO + PNG preview
        ico_out2, png_out2 = build_ico_and_png_from_upload(default_ico_bytes, filename="chrome.ico")
        assert is_valid_ico(ico_out2) and len(png_out2) > 64

        saved = save_custom_icon(default_png_bytes, filename="custom.png", data_dir=td_path)
        assert saved["ok"] and Path(saved["ico_path"]).is_file()
        st_info = list_icon_state({"app_icon": "custom"}, data_dir=td_path)
        assert st_info["active"] == "custom" and st_info["has_custom"] is True
        act_ico, act_png = resolve_active_icon_paths({"app_icon": "custom"}, data_dir=td_path)
        assert act_ico == Path(saved["ico_path"]) and act_png.is_file()

    # 2. Reworked SponsorBlock (hash prefix, actionTypes, progress bar, undo, disable)
    pref = compute_video_hash_prefix("dQw4w9WgXcQ", 4)
    assert len(pref) == 4 and all(c in "0123456789abcdef" for c in pref)
    assert len(SPONSORBLOCK_CATEGORIES) >= 8
    assert "sponsor" in normalize_categories(["sponsor", "nonexistent"])
    parsed_segs = _parse_segment_items(
        [
            {"segment": [10.0, 28.5], "category": "sponsor", "actionType": "skip", "UUID": "u1"},
            {"segment": [40.0, 52.0], "category": "selfpromo", "actionType": "mute", "UUID": "u2"},
            {"segment": [95.0, 95.0], "category": "poi_highlight", "actionType": "poi", "UUID": "u3"},
        ],
        {"sponsor", "selfpromo", "poi_highlight"},
    )
    assert len(parsed_segs) == 3
    sb_js = build_sponsorblock_js("dQw4w9WgXcQ", parsed_segs, show_bar=True, show_notice=True, mute_segments=True, lang="ru")
    assert "lumen-sb-bar" in sb_js and "lumen-sb-notice" in sb_js and "lumen-sb-poi-btn" in sb_js and "Отменить" in sb_js
    assert "lumen-sb-bar" in build_sponsorblock_disable_js()

    # 3. Modular Memory Control: Video tab protection + Tab freeze-snapshot store
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        snap_store = TabSnapshotStore(td_path / "snaps")
        fake_jpg = b"\xff\xd8\xff" + (b"\x00" * 1024)
        saved_p = snap_store.save_bytes("tab_a", "https://example.com", fake_jpg)
        assert saved_p and saved_p.is_file()
        assert snap_store.get_snapshot_path("tab_a", expected_url="https://example.com") == saved_p
        assert snap_store.get_snapshot_path("tab_a", expected_url="https://other.example") is None
        assert snap_store.get_stats()["count"] == 1
        snap_store.remove_tab("tab_a")
        assert snap_store.get_stats()["count"] == 0

        # Video protection guard
        settings = {"protect_video_tabs": True, "ram_saver_mode": "aggressive", "discard_minutes": 1, "sleep_minutes": 1, "max_active_tabs": 2}
        vid_tab = SimpleNamespace(
            id="t_vid",
            webview=object(),
            pinned=False,
            is_playing_audio=False,
            has_loaded_video=True,
            is_video_playing=False,  # paused video with loaded buffer!
            is_sleeping=False,
            is_discarded=False,
            last_active_at=time.time() - 600,
        )
        idle_tab = SimpleNamespace(
            id="t_idle",
            webview=object(),
            pinned=False,
            is_playing_audio=False,
            has_loaded_video=False,
            is_video_playing=False,
            is_sleeping=False,
            is_discarded=False,
            last_active_at=time.time() - 600,
        )
        prot_v, why_v = evaluate_tab_protection(vid_tab, settings, is_active=False)
        prot_i, _ = evaluate_tab_protection(idle_tab, settings, is_active=False)
        assert prot_v is True and why_v == "video"
        assert prot_i is False

        # MemoryControlManager.run_pass discards idle_tab, spares vid_tab
        discarded_ids = []
        def _mk_discard(tab_obj):
            def _d(allow_pinned: bool = False) -> bool:
                discarded_ids.append(tab_obj.id)
                tab_obj.webview = None
                tab_obj.is_discarded = True
                return True
            return _d
        vid_tab.discard = _mk_discard(vid_tab)
        idle_tab.discard = _mk_discard(idle_tab)
        vid_tab.suspend = lambda: False
        idle_tab.suspend = lambda: False
        act_tab = SimpleNamespace(id="t_act", webview=object(), pinned=False, is_playing_audio=False, has_loaded_video=False, is_video_playing=False, is_sleeping=False, is_discarded=False, last_active_at=time.time())
        mock_app = SimpleNamespace(
            settings=settings,
            active_tab=act_tab,
            tabs=[act_tab, vid_tab, idle_tab],
            webview_pids=set(),
            emit_state=lambda: None,
        )
        mc = MemoryControlManager(snap_store)
        res = mc.run_pass(mock_app, force_deep=True)
        assert res["discarded"] == 1 and res["video_protected"] == 1
        assert discarded_ids == ["t_idle"] and vid_tab.webview is not None

        # 4. DownloadsManager.record_completed_file (used by Save as JPEG & Screenshot) + Server API endpoints
        st = BrowserStorage(str(td_path / "test71.db"))
        dm = DownloadsManager(st)
        jpg_path = td_path / "image_test.jpg"
        jpg_path.write_bytes(fake_jpg)
        dl_id = dm.record_completed_file("image_test.jpg", str(jpg_path), "https://example.com/pic.jpg")
        assert dl_id and dm.has_recent is True
        items_m = dm.list_enriched(kind="media")
        assert len(items_m) == 1 and items_m[0]["filename"] == "image_test.jpg" and items_m[0]["previewable"] is True

        srv = LocalBrowserServer(storage=st, downloads_manager=dm)
        srv.start()
        try:
            with urllib.request.urlopen(f"{srv.base_url}/api/app_icon/state", timeout=3) as r:
                ic_st = json.loads(r.read().decode())
                assert ic_st["active"] == "default" and len(ic_st["presets"]) >= 8
            with urllib.request.urlopen(f"{srv.base_url}/api/app_icon/preview?id=obsidian", timeout=3) as r:
                assert r.read().startswith(b"\x89PNG")
            with urllib.request.urlopen(f"{srv.base_url}/api/sponsorblock/config", timeout=3) as r:
                sb_cfg = json.loads(r.read().decode())
                assert sb_cfg["enabled"] is True and len(sb_cfg["available_categories"]) >= 8
        finally:
            srv.stop()
        st.close()
    # 5. Guard against YouTube scroll-jump regression, pythonnet Action[Any], updater breakaway & unlimited shortcuts
    from browser.memory_control import YOUTUBE_RAM_DIET_JS
    from browser.system.updater import UpdateManager
    import inspect
    assert "content-visibility: auto" in YOUTUBE_RAM_DIET_JS
    assert "gridItems[i].remove()" not in YOUTUBE_RAM_DIET_JS
    upd_src = inspect.getsource(UpdateManager._spawn_detached)
    assert "0x01000000" in upd_src  # CREATE_BREAKAWAY_FROM_JOB so KILL_ON_JOB_CLOSE never kills updater
    for py_file in (Path(__file__).resolve().parent.parent / "browser").rglob("*.py"):
        src = py_file.read_text(encoding="utf-8", errors="ignore")
        assert "Action[Any]" not in src, f"Forbidden pythonnet Action[Any] in {py_file}"

    with tempfile.TemporaryDirectory() as td:
        st_nt = BrowserStorage(str(Path(td) / "nt.db"))
        for i in range(25):
            st_nt.add_shortcut(f"Site {i}", f"https://site{i}.example.com")
        assert len(st_nt.get_shortcuts()) >= 25
        upd_nt = st_nt.update_settings({
            "newtab_tile_style": "circle",
            "newtab_grid_cols": 8,
            "newtab_tile_size": "lg",
            "newtab_tile_opacity": 40,
            "newtab_search_style": "pill",
            "newtab_align": "top",
        })
        assert upd_nt["newtab_tile_style"] == "circle" and upd_nt["newtab_grid_cols"] == 8
        st_nt.close()

def test_v72_hardening() -> None:
    """Regression: local API guards, RFC7233 ranges, agent allowlist, redirect auth, stream tail."""
    import urllib.error
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from browser.http_util import build_safe_opener

    with tempfile.TemporaryDirectory() as tmp:
        st = BrowserStorage(os.path.join(tmp, "t.db"))
        router = LocalProxyRouter(st.get_settings())
        router.start()
        srv = LocalBrowserServer(
            storage=st,
            on_action=lambda a, p: True,
            get_telemetry=lambda: {},
            proxy_router=router,
        )
        port = srv.start()
        base = f"http://127.0.0.1:{port}"
        try:
            # 1. Foreign Host (DNS rebinding) -> 403
            with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                s.sendall(b"GET /api/settings HTTP/1.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n")
                resp = s.recv(4096)
            assert b"403" in resp.split(b"\r\n", 1)[0], resp

            # 2. Foreign Origin -> 403
            req = urllib.request.Request(base + "/api/settings", headers={"Origin": "https://evil.example"})
            try:
                urllib.request.urlopen(req, timeout=5)
                raise AssertionError("foreign Origin accepted")
            except urllib.error.HTTPError as e:
                assert e.code == 403

            # 3. CSRF "simple" content-type -> 415
            req = urllib.request.Request(
                base + "/api/action", data=b'{"action":"exit_for_update"}',
                headers={"Content-Type": "text/plain"}, method="POST",
            )
            try:
                urllib.request.urlopen(req, timeout=5)
                raise AssertionError("text/plain POST accepted")
            except urllib.error.HTTPError as e:
                assert e.code == 415

            # 4. CORS preflight -> 403
            req = urllib.request.Request(base + "/api/settings", method="OPTIONS")
            try:
                urllib.request.urlopen(req, timeout=5)
                raise AssertionError("OPTIONS accepted")
            except urllib.error.HTTPError as e:
                assert e.code == 403

            # 5. Same-origin JSON POST still works
            req = urllib.request.Request(
                base + "/api/settings", data=b'{"color_mode":"light"}',
                headers={"Content-Type": "application/json"}, method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                assert json.loads(r.read())["color_mode"] == "light"

            # 5b. /api/settings redacts backend-only secrets but keeps editable fields (X2)
            st.update_settings({"sync_token": "SECRET-TOKEN", "sync_vault_key_dpapi": "BLOB", "proxy_password": "pp"})
            with urllib.request.urlopen(base + "/api/settings", timeout=5) as r:
                got = json.loads(r.read())
            check(got.get("sync_token") == "redacted", "sync_token redacted in API")
            check("sync_vault_key_dpapi" not in got, "DPAPI vault blob not exposed")
            check(got.get("proxy_password") == "pp", "editable proxy_password preserved")
            check(st.get_settings().get("sync_token") == "SECRET-TOKEN", "stored token unchanged")

            # 6. RFC7233 suffix range serves the LAST N bytes; out-of-range start -> 416
            blob = bytes(range(256)) * 40  # 10240 bytes
            (srv.wallpapers_dir / "t.mp4").write_bytes(blob)
            st.update_settings({"newtab_bg_mode": "custom", "newtab_bg_file": "t.mp4", "newtab_bg_kind": "video"})
            req = urllib.request.Request(base + "/api/wallpaper", headers={"Range": "bytes=-500"})
            with urllib.request.urlopen(req, timeout=5) as r:
                assert r.status == 206
                assert r.read() == blob[-500:]
                assert r.headers["Content-Range"] == f"bytes {len(blob) - 500}-{len(blob) - 1}/{len(blob)}"
            req = urllib.request.Request(base + "/api/wallpaper", headers={"Range": f"bytes={len(blob) + 10}-"})
            try:
                urllib.request.urlopen(req, timeout=5)
                raise AssertionError("out-of-range start accepted")
            except urllib.error.HTTPError as e:
                assert e.code == 416

            # 7. Malformed query ints -> clean response, not a dropped connection
            with urllib.request.urlopen(base + "/api/history?limit=abc", timeout=5) as r:
                assert r.status == 200
        finally:
            srv.stop()
            router.stop()
        st.close()

    # 8. Agent settings_patch allowlist: credentials/endpoints are never patchable
    with tempfile.TemporaryDirectory() as tmp:
        st = BrowserStorage(os.path.join(tmp, "t.db"))
        mm = ModManager(Path(tmp) / "mods")
        plan = {"settings_patch": {
            "theme": "oneui",
            "ai_api_base": "https://attacker.example/v1",
            "ai_api_key": "stolen",
            "sync_token": "x",
            "proxy_password": "p",
        }}
        summary = apply_agent_plan(plan, st, mm)
        s = st.get_settings()
        assert s["theme"] == "oneui"
        assert s.get("ai_api_base") != "https://attacker.example/v1"
        assert set(summary["settings_changed"]) == {"theme"}
        st.close()

    # 9. Authorization must not survive a redirect
    received: list = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *a):
            pass

    class Redirector(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{tport}/final")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    t_srv = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    tport = t_srv.server_address[1]
    r_srv = ThreadingHTTPServer(("127.0.0.1", 0), Redirector)
    rport = r_srv.server_address[1]
    threading.Thread(target=t_srv.serve_forever, daemon=True).start()
    threading.Thread(target=r_srv.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{rport}/start", headers={"Authorization": "Bearer SECRET"})
        with build_safe_opener().open(req, timeout=5) as resp:
            assert resp.read() == b"ok"
        assert received == [None], f"Authorization leaked across redirect: {received}"
    finally:
        t_srv.shutdown()
        r_srv.shutdown()

    # 10. Agent stream resumes visible text after </lumen_actions>
    class SSE(BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()

            def tok(t):
                return ("data: " + json.dumps({"choices": [{"delta": {"content": t}}]}) + "\n\n").encode()

            self.wfile.write(tok("До плана. "))
            self.wfile.write(tok('<lumen_actions>{"settings_patch": {"theme": "macos"}}</lumen_actions>'))
            self.wfile.write(tok(" После плана."))
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, *a):
            pass

    s_srv = ThreadingHTTPServer(("127.0.0.1", 0), SSE)
    sport = s_srv.server_address[1]
    threading.Thread(target=s_srv.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            st = BrowserStorage(os.path.join(tmp, "t.db"))
            st.update_settings({"ai_api_base": f"http://127.0.0.1:{sport}", "ai_api_key": "k", "ai_model": "m"})
            mm = ModManager(Path(tmp) / "mods")
            events = list(stream_agent_chat("тест", st, mm, use_cache=False))
            text = "".join(e.get("text", "") for e in events if e.get("type") == "token")
            assert "До плана." in text and "После плана." in text, text
            assert "<lumen_actions>" not in text
            assert st.get_settings()["theme"] == "macos"
            st.close()
    finally:
        s_srv.shutdown()


def test_v72_fixes() -> None:
    """Regression: proxy CIDR/comma rules, SOCKS4 IPv6, cookie prefix, translator split, bypass toggle."""
    import asyncio
    import os
    import tempfile
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from browser.proxy import (
        _looks_like_cidr, ProxyConfig, ProxyRuleSet, remove_host_from_blacklist, _open_socks4,
    )
    from browser.chrome_import import _decrypt_cookie_value
    from browser.translator import _split_text_pieces

    # CIDR heuristic must not swallow URL paths or wildcard domains
    check(not _looks_like_cidr("example.com/path"), "url path is not CIDR")
    check(not _looks_like_cidr("*.example.com/x"), "wildcard path is not CIDR")
    check(_looks_like_cidr("1.2.3.4/24"), "real CIDR detected")
    rs_path = ProxyRuleSet("example.com/path", bypass_local=False)
    check(not rs_path.ip_networks, "path rule not misparsed as CIDR network")
    check(rs_path.is_bypassed("example.com"), "path rule normalizes to its domain")
    check(not rs_path.is_bypassed("evil.com"), "path rule does not match unrelated host")
    rs2 = ProxyRuleSet("1.2.3.4/24", bypass_local=False)
    check(not rs2.is_bypassed("evil.com"), "hostname not matched by IP CIDR")
    check(rs2.is_bypassed("1.2.3.9"), "IP inside CIDR bypassed")

    # comma/semicolon-separated sibling rules survive removal
    check(remove_host_from_blacklist("a.com, b.com", "a.com") == "b.com", "comma sibling kept")
    check(remove_host_from_blacklist("a.com; b.com", "a.com") == "b.com", "semicolon sibling kept")

    # cookie prefix heuristic, both directions
    key = os.urandom(32)
    nonce = os.urandom(12)
    hash_prefix = bytes(range(32))  # non-text, like a SHA256 domain hash
    val = "session=abc123"
    blob_new = b"v10" + nonce + AESGCM(key).encrypt(nonce, hash_prefix + val.encode(), None)
    got, status = _decrypt_cookie_value(blob_new, "", key)
    check(status == "ok" and got == val, f"new-format cookie strips hash prefix: {got!r}")
    old_val = "x" * 40
    blob_old = b"v10" + nonce + AESGCM(key).encrypt(nonce, old_val.encode(), None)
    got2, _ = _decrypt_cookie_value(blob_old, "", key)
    check(got2 == old_val, "old-format cookie keeps full value")

    # translator splitting loses no content
    words = [f"word{i}" for i in range(600)]
    long_text = " ".join(words)
    pieces = _split_text_pieces(long_text, 1400)
    check(len(pieces) > 1 and all(len(p) <= 1400 for p in pieces), "long text split within limit")
    rejoined = " ".join(pieces)
    check(all(w in rejoined for w in words), "no words lost in split")

    # SOCKS4 must reject an IPv6 target instead of sending it as a SOCKS4a domain
    async def _socks4_handler(reader, writer):
        writer.write(b"\x00\x5a\x00\x00\x00\x00\x00\x00")
        await writer.drain()
        try:
            await asyncio.wait_for(reader.read(1), timeout=2)
        except Exception:
            pass
        writer.close()

    async def _socks4_run():
        server = await asyncio.start_server(_socks4_handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        cfg = ProxyConfig(enabled=True, proxy_type="socks4", host="127.0.0.1", port=port)
        try:
            raised = False
            try:
                await _open_socks4(cfg, "2001:db8::1", 443)
            except OSError:
                raised = True
            check(raised, "SOCKS4 rejects IPv6 target")
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(_socks4_run())

    # bypass toggle on a locally-bypassed host must add/remove a real user rule
    with tempfile.TemporaryDirectory() as td:
        st = BrowserStorage(os.path.join(td, "t.db"))
        router = LocalProxyRouter(st.get_settings())
        router.start()
        srv = LocalBrowserServer(
            storage=st, on_action=lambda a, p: True,
            get_telemetry=lambda: {}, proxy_router=router,
        )
        port = srv.start()
        base = f"http://127.0.0.1:{port}"
        try:
            r = _post(base + "/api/proxy/bypass", {"host": "localhost"})
            check(r.get("bypassed") is True, "toggle on localhost adds rule")
            check(r.get("effective_bypassed") is True, "effective bypass reported")
            check("localhost" in st.get_settings().get("proxy_blacklist", ""), "rule persisted")
            r2 = _post(base + "/api/proxy/bypass", {"host": "localhost"})
            check(r2.get("bypassed") is False, "second toggle removes rule")
        finally:
            srv.stop()
            router.stop()
            st.close()
    print("V72 FIXES TEST PASSED")


def test_v72_fixes2() -> None:
    """Regression tests for the second audit wave (SSRF, vault, mods, crash-restore)."""
    from browser.http_util import is_public_fetch_target, assert_public_fetch_target
    from browser.media.wallpaper_cache import _magic_matches_ext
    from browser.media.favicon_cache import normalize_domain
    from browser.media.crash_recovery import build_restore_state_js, build_crash_fallback_html
    from browser.mods import _url_matches, _slugify

    # --- SSRF guard: loopback / private / link-local / metadata rejected (IP literals, no DNS) ---
    for bad in ("http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/",
                "http://10.1.2.3/", "http://192.168.0.1/", "http://[::1]/", "http://0.0.0.0/"):
        check(is_public_fetch_target(bad) is False, f"SSRF blocked: {bad}")
    check(is_public_fetch_target("http://8.8.8.8/") is True, "public IP allowed")
    check(is_public_fetch_target("https://1.1.1.1/x.png") is True, "public https allowed")
    try:
        assert_public_fetch_target("http://127.0.0.1/x")
        check(False, "assert must raise for loopback")
    except ValueError:
        check(True, "assert raises for loopback")

    # --- wallpaper magic-byte validation (content must match the claimed extension) ---
    check(_magic_matches_ext(b"\x89PNG\r\n\x1a\n" + b"\0" * 24, ".png") is True, "png magic")
    check(_magic_matches_ext(b"\xff\xd8\xff\xe0" + b"\0" * 28, ".jpg") is True, "jpg magic")
    check(_magic_matches_ext(b"GIF89a" + b"\0" * 26, ".gif") is True, "gif magic")
    check(_magic_matches_ext(b"RIFF\0\0\0\0WEBP" + b"\0" * 20, ".webp") is True, "webp magic")
    check(_magic_matches_ext(b"\x1a\x45\xdf\xa3" + b"\0" * 28, ".webm") is True, "webm magic")
    check(_magic_matches_ext(b"\0\0\0\x20ftypisom" + b"\0" * 20, ".mp4") is True, "mp4 magic")
    check(_magic_matches_ext(b'{"ok":true}' + b"\0" * 21, ".png") is False, "json is not png")
    check(_magic_matches_ext(b"\x89PNG\r\n\x1a\n" + b"\0" * 24, ".exe") is False, "unknown ext rejected")

    # --- favicon domain parsing strips userinfo / port / path / www ---
    check(normalize_domain("attacker@127.0.0.1") == "127.0.0.1", "userinfo stripped")
    check(normalize_domain("https://www.Example.com:8080/path") == "example.com", "www/port/path stripped")
    check(normalize_domain("Example.COM") == "example.com", "bare host lowercased")

    # --- mods URL matching on domain boundaries (no raw substring) ---
    check(_url_matches("https://youtube.com/watch", ["youtube.com"]) is True, "exact domain match")
    check(_url_matches("https://m.youtube.com/watch", ["youtube.com"]) is True, "subdomain match")
    check(_url_matches("https://evil.com/?x=youtube.com", ["youtube.com"]) is False, "substring no longer matches")
    check(_url_matches("https://notyoutube.com/", ["youtube.com"]) is False, "suffix boundary respected")
    check(_url_matches("ftp://youtube.com/x", ["youtube.com"]) is False, "non-http rejected")
    check(_slugify("../../etc/passwd") == "etc-passwd", "mod id sanitized of path separators")

    # --- crash restore: origin guard + escaped fallback button ---
    js = build_restore_state_js({"url": "https://bank.example/login", "scrollX": 0, "scrollY": 10, "forms": []})
    check("location.origin !== snap.origin" in js, "restore guards against origin change")
    check('"origin": "https://bank.example"' in js, "restore embeds saved origin")
    html = build_crash_fallback_html('https://x.example/a"b', "gone")
    check("&quot;" in html and 'onclick="location.href=' in html, "fallback button attribute escaped")
    print("V72 FIXES2 TEST PASSED")


if __name__ == "__main__":
    test_url_helpers()
    test_tracker_blocker()
    test_proxy_rules()
    test_proxy_router_protocols_and_bypass()
    test_storage_and_server()
    test_adaptive_palette_contrast()
    test_tools_features()
    test_memory_telemetry()
    test_translator_blacklist_and_chrome_parsers()
    test_sync_payload_merge()
    test_extension_bridge()
    test_ram_cache_mods_and_agent()
    test_v7_systems()
    test_v71_systems()
    test_v72_hardening()
    test_v72_fixes()
    test_v72_fixes2()
    print("ALL CORE TESTS PASSED")