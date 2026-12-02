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
                headers = {"Content-Type": "application/json"} if raw is not None else {}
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
    assert "dQw4w9WgXcQ" in sb_js and "Skipped " in sb_js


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
    print("ALL CORE TESTS PASSED")