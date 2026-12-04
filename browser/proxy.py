"""Built-in high-speed local proxy router (HTTP, HTTPS, SOCKS4/4a, SOCKS5) with instant domain/CIDR bypass."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import ipaddress
import logging
import re
import socket
import ssl
import struct
import threading
import time
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger("lumen.proxy")

BUFFER_SIZE = 65536
CONNECT_TIMEOUT = 12.0


def extract_host(raw: str) -> str:
    """Extract normalized lowercase hostname from a URL, host:port, or domain string."""
    s = (raw or "").strip()
    if not s:
        return ""
    if "://" in s:
        try:
            h = urlparse(s).hostname or ""
            return h.strip(".").lower()
        except Exception:
            pass
    # Strip path/query if pasted without scheme
    s = s.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].strip()
    if s.startswith("[") and "]" in s:
        s = s[1 : s.index("]")]
    elif ":" in s and s.count(":") == 1:
        host_part, port_part = s.split(":", 1)
        if port_part.isdigit():
            s = host_part
    return s.strip(".").lower()


@dataclass(frozen=True)
class ProxyConfig:
    enabled: bool = False
    proxy_type: str = "socks5"  # "http" | "https" | "socks4" | "socks5"
    host: str = ""
    port: int = 1080
    username: str = ""
    password: str = ""
    bypass_local: bool = True
    blacklist: str = ""

    @classmethod
    def from_settings(cls, settings: dict[str, Any]) -> "ProxyConfig":
        ptype = str(settings.get("proxy_type", "socks5") or "socks5").strip().lower()
        if ptype not in ("http", "https", "socks4", "socks5"):
            ptype = "socks5"
        try:
            port = int(settings.get("proxy_port", 1080) or 1080)
        except Exception:
            port = 1080
        port = max(1, min(65535, port))
        return cls(
            enabled=bool(settings.get("proxy_enabled", False)),
            proxy_type=ptype,
            host=extract_host(str(settings.get("proxy_host", "") or "")) or str(settings.get("proxy_host", "") or "").strip(),
            port=port,
            username=str(settings.get("proxy_username", "") or ""),
            password=str(settings.get("proxy_password", "") or ""),
            bypass_local=bool(settings.get("proxy_bypass_local", True)),
            blacklist=str(settings.get("proxy_blacklist", "") or ""),
        )


class ProxyRuleSet:
    """Fast compiled bypass matcher for domains, wildcards, exact hosts, and IPv4/IPv6 CIDRs."""

    _LOCAL_SUFFIXES = ("localhost", "local", "internal", "lan", "home", "arpa")

    def __init__(self, blacklist_text: str, bypass_local: bool = True):
        self.bypass_local = bypass_local
        exact: set[str] = set()
        suffixes: set[str] = set()
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        wildcards: list[re.Pattern[str]] = []

        for raw_line in re.split(r"[\r\n,;]+", blacklist_text or ""):
            line = raw_line.split("#", 1)[0].strip()
            if not line:
                continue

            is_exact = line.startswith("=")
            if is_exact:
                line = line[1:].strip()

            if "://" in line:
                line = extract_host(line)
            else:
                line = line.split("/", 1)[0] if ("*" in line or not _looks_like_cidr(line)) else line
                if not _looks_like_cidr(line):
                    line = extract_host(line) if ":" in line and not line.startswith("[") else line.strip().lower()

            line = line.strip().lower().rstrip(".")
            if not line:
                continue

            # CIDR or single IP
            if _looks_like_cidr(line) or _is_ip_literal(line):
                try:
                    networks.append(ipaddress.ip_network(line, strict=False))
                    continue
                except ValueError:
                    pass

            if is_exact:
                exact.add(line)
                continue

            if line.startswith("*."):
                dom = line[2:].lstrip(".")
                if dom and "*" not in dom and "?" not in dom:
                    suffixes.add(dom)
                    continue
            elif line.startswith("."):
                dom = line.lstrip(".")
                if dom and "*" not in dom and "?" not in dom:
                    suffixes.add(dom)
                    continue

            if "*" in line or "?" in line:
                regex_src = "^" + re.escape(line).replace(r"\*", ".*").replace(r"\?", ".") + "$"
                wildcards.append(re.compile(regex_src, re.IGNORECASE))
            else:
                suffixes.add(line)

        self.exact_hosts: frozenset[str] = frozenset(exact)
        self.suffix_domains: frozenset[str] = frozenset(suffixes)
        self.ip_networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = tuple(networks)
        self.wildcards: tuple[re.Pattern[str], ...] = tuple(wildcards)

    def is_bypassed(self, host: str) -> bool:
        h = (host or "").strip().strip("[]").rstrip(".").lower()
        if not h:
            return True

        if self.bypass_local:
            if h == "localhost" or "." not in h and ":" not in h:
                return True
            for sfx in self._LOCAL_SUFFIXES:
                if h == sfx or h.endswith("." + sfx):
                    return True
            try:
                ip = ipaddress.ip_address(h)
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
                    return True
            except ValueError:
                pass

        if h in self.exact_hosts:
            return True

        if self.suffix_domains:
            if h in self.suffix_domains:
                return True
            parts = h.split(".")
            for i in range(1, len(parts)):
                if ".".join(parts[i:]) in self.suffix_domains:
                    return True

        for rx in self.wildcards:
            if rx.match(h):
                return True

        if self.ip_networks:
            try:
                ip = ipaddress.ip_address(h)
                for net in self.ip_networks:
                    if ip in net:
                        return True
            except ValueError:
                pass

        return False


def _looks_like_cidr(text: str) -> bool:
    if "/" not in text or "*" in text:
        return False
    base = text.split("/", 1)[0].strip().strip("[]")
    # Only a real IP prefix is a CIDR. 'example.com/path' is a URL path, not a
    # network — treating it as CIDR made the rule silently never match.
    try:
        ipaddress.ip_address(base)
    except ValueError:
        return False
    return True


def _is_ip_literal(text: str) -> bool:
    try:
        ipaddress.ip_address(text.strip("[]"))
        return True
    except ValueError:
        return False


def add_host_to_blacklist(blacklist_text: str, host: str) -> str:
    clean = extract_host(host)
    if not clean:
        return blacklist_text
    rules = ProxyRuleSet(blacklist_text, bypass_local=False)
    if rules.is_bypassed(clean):
        return blacklist_text
    lines = [ln.rstrip() for ln in (blacklist_text or "").splitlines() if ln.strip()]
    lines.append(clean)
    return "\n".join(lines)


def remove_host_from_blacklist(blacklist_text: str, host: str) -> str:
    clean = extract_host(host)
    if not clean:
        return blacklist_text
    kept: list[str] = []
    for raw_line in (blacklist_text or "").splitlines():
        # A single line may hold several comma/semicolon-separated rules.
        # Evaluate each independently so removing one host never deletes an
        # unrelated sibling that merely shared the line.
        tokens = re.split(r"[,;]", raw_line)
        survivors = [
            tok.strip()
            for tok in tokens
            if tok.strip() and not ProxyRuleSet(tok.strip(), bypass_local=False).is_bypassed(clean)
        ]
        if survivors:
            kept.append(", ".join(survivors))
    return "\n".join(kept)


def _set_nodelay(writer: asyncio.StreamWriter) -> None:
    try:
        sock = writer.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except Exception:
        pass


async def _open_socks5(cfg: ProxyConfig, target_host: str, target_port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(cfg.host, cfg.port),
        timeout=CONNECT_TIMEOUT,
    )
    _set_nodelay(writer)
    try:
        has_auth = bool(cfg.username or cfg.password)
        if has_auth:
            writer.write(b"\x05\x02\x00\x02")
        else:
            writer.write(b"\x05\x01\x00")
        await writer.drain()

        greeting = await asyncio.wait_for(reader.readexactly(2), timeout=CONNECT_TIMEOUT)
        if greeting[0] != 5:
            raise OSError(f"Invalid SOCKS5 version: {greeting[0]}")
        method = greeting[1]
        if method == 0xFF:
            raise OSError("SOCKS5 proxy rejected authentication methods")
        if method == 0x02:
            u_b = cfg.username.encode("utf-8")[:255]
            p_b = cfg.password.encode("utf-8")[:255]
            writer.write(bytes([1, len(u_b)]) + u_b + bytes([len(p_b)]) + p_b)
            await writer.drain()
            auth_resp = await asyncio.wait_for(reader.readexactly(2), timeout=CONNECT_TIMEOUT)
            if auth_resp[1] != 0:
                raise OSError("SOCKS5 authentication failed")
        elif method != 0x00:
            raise OSError(f"Unsupported SOCKS5 auth method: {method}")

        clean_host = target_host.strip("[]")
        try:
            ip_obj = ipaddress.ip_address(clean_host)
            if ip_obj.version == 4:
                addr_part = b"\x01" + ip_obj.packed
            else:
                addr_part = b"\x04" + ip_obj.packed
        except ValueError:
            host_b = clean_host.encode("idna")
            if len(host_b) > 255:
                raise OSError("Hostname too long for SOCKS5")
            addr_part = b"\x03" + bytes([len(host_b)]) + host_b

        req = b"\x05\x01\x00" + addr_part + struct.pack("!H", target_port)
        writer.write(req)
        await writer.drain()

        rep_hdr = await asyncio.wait_for(reader.readexactly(4), timeout=CONNECT_TIMEOUT)
        if rep_hdr[0] != 5:
            raise OSError("Invalid SOCKS5 reply")
        if rep_hdr[1] != 0:
            raise OSError(f"SOCKS5 connect failed (code {rep_hdr[1]})")
        atyp = rep_hdr[3]
        if atyp == 1:
            await asyncio.wait_for(reader.readexactly(4 + 2), timeout=CONNECT_TIMEOUT)
        elif atyp == 4:
            await asyncio.wait_for(reader.readexactly(16 + 2), timeout=CONNECT_TIMEOUT)
        elif atyp == 3:
            ln = (await asyncio.wait_for(reader.readexactly(1), timeout=CONNECT_TIMEOUT))[0]
            await asyncio.wait_for(reader.readexactly(ln + 2), timeout=CONNECT_TIMEOUT)
        else:
            raise OSError(f"Unknown SOCKS5 ATYP: {atyp}")

        return reader, writer
    except BaseException:
        writer.close()
        raise


async def _open_socks4(cfg: ProxyConfig, target_host: str, target_port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(cfg.host, cfg.port),
        timeout=CONNECT_TIMEOUT,
    )
    _set_nodelay(writer)
    try:
        user_b = (cfg.username or "").encode("utf-8", errors="ignore") + b"\x00"
        clean_host = target_host.strip("[]")
        ip_packed = None
        try:
            ip_obj = ipaddress.ip_address(clean_host)
            if ip_obj.version == 4:
                ip_packed = ip_obj.packed
            else:
                # SOCKS4/4a cannot carry IPv6; fail fast instead of sending the
                # literal as a bogus SOCKS4a domain name.
                raise OSError("SOCKS4 proxy does not support IPv6 targets; use SOCKS5")
        except ValueError:
            pass

        if ip_packed is not None:
            pkt = b"\x04\x01" + struct.pack("!H", target_port) + ip_packed + user_b
        else:
            # SOCKS4a domain extension
            host_b = clean_host.encode("idna") + b"\x00"
            pkt = b"\x04\x01" + struct.pack("!H", target_port) + b"\x00\x00\x00\x01" + user_b + host_b

        writer.write(pkt)
        await writer.drain()

        resp = await asyncio.wait_for(reader.readexactly(8), timeout=CONNECT_TIMEOUT)
        if resp[1] != 0x5A:
            raise OSError(f"SOCKS4 connect rejected (code {resp[1]})")
        return reader, writer
    except BaseException:
        writer.close()
        raise


async def _open_http_proxy_connect(cfg: ProxyConfig, target_host: str, target_port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    ssl_ctx = ssl.create_default_context() if cfg.proxy_type == "https" else None
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(cfg.host, cfg.port, ssl=ssl_ctx),
        timeout=CONNECT_TIMEOUT,
    )
    _set_nodelay(writer)
    try:
        host_fmt = f"[{target_host}]" if ":" in target_host and not target_host.startswith("[") else target_host
        lines = [
            f"CONNECT {host_fmt}:{target_port} HTTP/1.1",
            f"Host: {host_fmt}:{target_port}",
            "Proxy-Connection: keep-alive",
        ]
        if cfg.username or cfg.password:
            token = base64.b64encode(f"{cfg.username}:{cfg.password}".encode("utf-8")).decode("ascii")
            lines.append(f"Proxy-Authorization: Basic {token}")
        req_bytes = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
        writer.write(req_bytes)
        await writer.drain()

        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=CONNECT_TIMEOUT)
        status_line = head.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
        parts = status_line.split(" ", 2)
        code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
        if code < 200 or code >= 300:
            raise OSError(f"HTTP proxy CONNECT rejected: {status_line}")
        return reader, writer
    except BaseException:
        writer.close()
        raise


async def _open_upstream(
    cfg: ProxyConfig,
    target_host: str,
    target_port: int,
    use_proxy: bool,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    if not use_proxy:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(target_host, target_port),
            timeout=CONNECT_TIMEOUT,
        )
        _set_nodelay(writer)
        return reader, writer

    if cfg.proxy_type == "socks5":
        return await _open_socks5(cfg, target_host, target_port)
    if cfg.proxy_type == "socks4":
        return await _open_socks4(cfg, target_host, target_port)
    return await _open_http_proxy_connect(cfg, target_host, target_port)


def test_proxy_connection(
    settings_or_cfg: dict[str, Any] | ProxyConfig,
    test_host: str = "www.google.com",
    test_port: int = 443,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Synchronously test upstream proxy connectivity & auth and measure handshake latency."""
    cfg = settings_or_cfg if isinstance(settings_or_cfg, ProxyConfig) else ProxyConfig.from_settings(settings_or_cfg)
    if not cfg.host:
        return {"ok": False, "error": "Proxy host is empty"}

    async def _probe() -> dict[str, Any]:
        t0 = time.perf_counter()
        reader, writer = await asyncio.wait_for(
            _open_upstream(cfg, test_host, test_port, use_proxy=True),
            timeout=timeout,
        )
        ms = max(1, round((time.perf_counter() - t0) * 1000))
        try:
            writer.close()
        except Exception:
            pass
        return {"ok": True, "latency_ms": ms}

    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(_probe())
    except Exception as exc:
        return {"ok": False, "error": str(exc) or exc.__class__.__name__}
    finally:
        try:
            loop.close()
        except Exception:
            pass


class LocalProxyRouter:
    """In-process async IOCP local proxy router for instant dynamic proxy & blacklist switching."""

    def __init__(self, settings: dict[str, Any] | None = None):
        self._lock = threading.RLock()
        self._config = ProxyConfig.from_settings(settings or {})
        self._rules = ProxyRuleSet(self._config.blacklist, self._config.bypass_local)

        self._loop: asyncio.AbstractEventLoop | None = None
        self._server: asyncio.AbstractServer | None = None
        self._thread: threading.Thread | None = None
        self._ready_evt = threading.Event()
        self._active_tunnels: set[tuple[asyncio.StreamWriter, asyncio.StreamWriter, str, bool]] = set()
        self.port: int = 0

    @property
    def local_proxy_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def snapshot(self) -> tuple[ProxyConfig, ProxyRuleSet]:
        with self._lock:
            return self._config, self._rules

    def is_host_bypassed(self, host: str) -> bool:
        _, rules = self.snapshot()
        return rules.is_bypassed(host)

    def _routing_changed(self, cfg: ProxyConfig, host: str, use_proxy: bool) -> bool:
        """True if a config edit landed while the upstream handshake was in flight."""
        cfg_now, rules_now = self.snapshot()
        now_proxy = cfg_now.enabled and bool(cfg_now.host) and not rules_now.is_bypassed(host)
        if now_proxy != use_proxy:
            return True
        if use_proxy and (
            cfg_now.host != cfg.host
            or cfg_now.port != cfg.port
            or cfg_now.proxy_type != cfg.proxy_type
            or cfg_now.username != cfg.username
            or cfg_now.password != cfg.password
        ):
            return True
        return False

    def start(self) -> int:
        if self._thread is not None and self._thread.is_alive():
            return self.port

        self._ready_evt.clear()
        self._thread = threading.Thread(target=self._run_loop, name="LumenProxyRouter", daemon=True)
        self._thread.start()
        self._ready_evt.wait(timeout=5.0)
        return self.port

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop

        async def _boot() -> None:
            self._server = await asyncio.start_server(
                self._handle_client,
                host="127.0.0.1",
                port=0,
                backlog=256,
                limit=262144,
            )
            sock = self._server.sockets[0]
            self.port = int(sock.getsockname()[1])
            self._ready_evt.set()

        try:
            loop.run_until_complete(_boot())
            loop.run_forever()
        except Exception:
            logger.exception("LocalProxyRouter loop crashed")
            self._ready_evt.set()
        finally:
            try:
                if self._server is not None:
                    self._server.close()
                    loop.run_until_complete(self._server.wait_closed())
            except Exception:
                pass
            try:
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for t in pending:
                    t.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            loop.close()

    def stop(self) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return

        def _shutdown() -> None:
            for cw, uw, _, _ in list(self._active_tunnels):
                try:
                    cw.close()
                except Exception:
                    pass
                try:
                    uw.close()
                except Exception:
                    pass
            self._active_tunnels.clear()
            if self._server is not None:
                self._server.close()
            for t in asyncio.all_tasks(loop):
                t.cancel()
            loop.stop()

        try:
            loop.call_soon_threadsafe(_shutdown)
            if self._thread is not None and self._thread.is_alive():
                self._thread.join(timeout=1.5)
        except Exception:
            pass

    def update_config(self, settings: dict[str, Any], force_invalidate: bool = False) -> None:
        new_cfg = ProxyConfig.from_settings(settings)
        new_rules = ProxyRuleSet(new_cfg.blacklist, new_cfg.bypass_local)

        with self._lock:
            old_cfg = self._config
            server_changed = (
                old_cfg.enabled != new_cfg.enabled
                or old_cfg.proxy_type != new_cfg.proxy_type
                or old_cfg.host != new_cfg.host
                or old_cfg.port != new_cfg.port
                or old_cfg.username != new_cfg.username
                or old_cfg.password != new_cfg.password
            )
            self._config = new_cfg
            self._rules = new_rules

        loop = self._loop
        if loop is None or loop.is_closed():
            return

        def _drop_stale() -> None:
            # Drop any open keep-alive tunnels whose routing decision changed
            for item in list(self._active_tunnels):
                cw, uw, host, was_proxied = item
                should_proxy = new_cfg.enabled and bool(new_cfg.host) and not new_rules.is_bypassed(host)
                if force_invalidate or (was_proxied != should_proxy) or (server_changed and (was_proxied or should_proxy)):
                    try:
                        cw.close()
                    except Exception:
                        pass
                    try:
                        uw.close()
                    except Exception:
                        pass
                    self._active_tunnels.discard(item)

        try:
            loop.call_soon_threadsafe(_drop_stale)
        except Exception:
            pass

    async def _handle_client(self, c_reader: asyncio.StreamReader, c_writer: asyncio.StreamWriter) -> None:
        _set_nodelay(c_writer)
        u_writer: asyncio.StreamWriter | None = None
        tunnel_entry: tuple[asyncio.StreamWriter, asyncio.StreamWriter, str, bool] | None = None

        try:
            raw_head = await asyncio.wait_for(c_reader.readuntil(b"\r\n\r\n"), timeout=15.0)
        except Exception:
            c_writer.close()
            return

        try:
            head_text = raw_head.decode("latin-1")
            lines = head_text.split("\r\n")
            req_line = lines[0]
            parts = req_line.split(" ")
            if len(parts) < 3:
                c_writer.close()
                return

            method, target, proto = parts[0].upper(), parts[1], parts[2]
            headers = lines[1:-2]  # strip trailing empty lines

            cfg, rules = self.snapshot()

            if method == "CONNECT":
                host, port = _parse_host_port(target, 443)
                use_proxy = cfg.enabled and bool(cfg.host) and not rules.is_bypassed(host)
                try:
                    u_reader, u_writer = await _open_upstream(cfg, host, port, use_proxy)
                except Exception as exc:
                    logger.debug("CONNECT failed (%s:%s proxy=%s): %s", host, port, use_proxy, exc)
                    c_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    await c_writer.drain()
                    c_writer.close()
                    return

                if self._routing_changed(cfg, host, use_proxy):
                    # Config changed during the handshake — drop both ends so the
                    # client retries with the new routing instead of tunneling stale.
                    u_writer.close()
                    c_writer.close()
                    return

                c_writer.write(b"HTTP/1.1 200 Connection Established\r\nProxy-Agent: Lumen\r\n\r\n")
                await c_writer.drain()

                tunnel_entry = (c_writer, u_writer, host, use_proxy)
                self._active_tunnels.add(tunnel_entry)
                await self._relay_bidirectional(c_reader, c_writer, u_reader, u_writer)
                return

            # Plain HTTP request (absolute-form URI)
            parsed = urlparse(target)
            host = (parsed.hostname or "").strip("[]")
            if not host:
                for h in headers:
                    if h.lower().startswith("host:"):
                        host, _ = _parse_host_port(h.split(":", 1)[1].strip(), 80)
                        break
            port = parsed.port or 80
            if not host:
                c_writer.close()
                return

            use_proxy = cfg.enabled and bool(cfg.host) and not rules.is_bypassed(host)

            if use_proxy and cfg.proxy_type in ("http", "https"):
                # Forward absolute-form HTTP request to upstream HTTP/HTTPS proxy
                ssl_ctx = ssl.create_default_context() if cfg.proxy_type == "https" else None
                try:
                    u_reader, u_writer = await asyncio.wait_for(
                        asyncio.open_connection(cfg.host, cfg.port, ssl=ssl_ctx),
                        timeout=CONNECT_TIMEOUT,
                    )
                    _set_nodelay(u_writer)
                except Exception:
                    c_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    await c_writer.drain()
                    c_writer.close()
                    return

                if self._routing_changed(cfg, host, use_proxy):
                    u_writer.close()
                    c_writer.close()
                    return

                out_headers = _rewrite_http_headers(
                    headers,
                    host=host,
                    port=port,
                    for_upstream_proxy=True,
                    cfg=cfg,
                )
                out_raw = ("\r\n".join([f"{method} {target} {proto}"] + out_headers) + "\r\n\r\n").encode("latin-1")
                u_writer.write(out_raw)
                await u_writer.drain()
            else:
                # Direct or SOCKS4/5 tunnel -> rewrite to origin-form HTTP
                try:
                    u_reader, u_writer = await _open_upstream(cfg, host, port, use_proxy)
                except Exception:
                    c_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                    await c_writer.drain()
                    c_writer.close()
                    return

                if self._routing_changed(cfg, host, use_proxy):
                    u_writer.close()
                    c_writer.close()
                    return

                origin_path = parsed.path or "/"
                if parsed.query:
                    origin_path += "?" + parsed.query
                out_headers = _rewrite_http_headers(
                    headers,
                    host=host,
                    port=port,
                    for_upstream_proxy=False,
                    cfg=cfg,
                )
                out_raw = ("\r\n".join([f"{method} {origin_path} {proto}"] + out_headers) + "\r\n\r\n").encode("latin-1")
                u_writer.write(out_raw)
                await u_writer.drain()

            tunnel_entry = (c_writer, u_writer, host, use_proxy)
            self._active_tunnels.add(tunnel_entry)
            await self._relay_bidirectional(c_reader, c_writer, u_reader, u_writer)
        except Exception:
            pass
        finally:
            if tunnel_entry is not None:
                self._active_tunnels.discard(tunnel_entry)
            try:
                c_writer.close()
            except Exception:
                pass
            if u_writer is not None:
                try:
                    u_writer.close()
                except Exception:
                    pass

    async def _relay_bidirectional(
        self,
        c_reader: asyncio.StreamReader,
        c_writer: asyncio.StreamWriter,
        u_reader: asyncio.StreamReader,
        u_writer: asyncio.StreamWriter,
    ) -> None:
        async def _pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
            try:
                while True:
                    chunk = await src.read(BUFFER_SIZE)
                    if not chunk:
                        break
                    dst.write(chunk)
                    await dst.drain()
            except Exception:
                pass
            finally:
                try:
                    if dst.can_write_eof():
                        dst.write_eof()
                except Exception:
                    pass

        t1 = asyncio.create_task(_pump(c_reader, u_writer))
        t2 = asyncio.create_task(_pump(u_reader, c_writer))
        await asyncio.gather(t1, t2, return_exceptions=True)


def _parse_host_port(authority: str, default_port: int) -> tuple[str, int]:
    s = authority.strip()
    if s.startswith("["):
        end = s.find("]")
        if end != -1:
            host = s[1:end]
            rest = s[end + 1 :]
            if rest.startswith(":") and rest[1:].isdigit():
                return host, int(rest[1:])
            return host, default_port
    if s.count(":") >= 2 and not s.startswith("["):
        # Unbracketed IPv6 literal — it cannot also carry a :port suffix.
        return s, default_port
    if ":" in s:
        h, p = s.rsplit(":", 1)
        if p.isdigit():
            return h, int(p)
    return s, default_port


def _rewrite_http_headers(
    headers: list[str],
    host: str,
    port: int,
    for_upstream_proxy: bool,
    cfg: ProxyConfig,
) -> list[str]:
    has_host = False
    is_upgrade = False
    out: list[str] = []

    for h in headers:
        if not h or ":" not in h:
            continue
        k, v = h.split(":", 1)
        kl = k.strip().lower()
        if kl in ("proxy-connection", "proxy-authorization"):
            continue
        if kl == "connection":
            if "upgrade" in v.lower():
                is_upgrade = True
                out.append(h)
            continue
        if kl == "host":
            has_host = True
        if kl == "upgrade":
            is_upgrade = True
        out.append(h)

    if not has_host:
        host_hdr = f"{host}:{port}" if port not in (80, 443) else host
        out.insert(0, f"Host: {host_hdr}")

    if not is_upgrade:
        out.append("Connection: close")

    if for_upstream_proxy and (cfg.username or cfg.password):
        token = base64.b64encode(f"{cfg.username}:{cfg.password}".encode("utf-8")).decode("ascii")
        out.append(f"Proxy-Authorization: Basic {token}")

    return out
