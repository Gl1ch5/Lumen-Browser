"""Shared outbound HTTP helpers for Lumen Browser.

urllib's default redirect handler forwards ALL request headers (including
Authorization) to the redirect target, so a malicious or compromised endpoint
can steal API keys / sync tokens with a single 302. build_safe_opener strips
credential headers on every redirect.
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.request
from urllib.parse import urlparse


def is_public_fetch_target(url: str) -> bool:
    """True only if the URL's host resolves exclusively to public addresses.

    Blocks loopback / private / link-local / reserved / multicast targets so a
    user-supplied URL (wallpaper fetch, favicon) cannot be turned into an SSRF
    probe of the local API, LAN services or cloud metadata (169.254.169.254).
    IP literals are checked directly; hostnames are resolved and EVERY answer
    must be public. Unresolvable hosts are rejected.
    """
    try:
        host = (urlparse(url).hostname or "").strip()
    except Exception:
        return False
    if not host:
        return False
    try:
        literal = ipaddress.ip_address(host)
        return _ip_is_public(literal)
    except ValueError:
        pass  # not an IP literal -> resolve
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return False
    if not infos:
        return False
    for info in infos:
        addr = info[4][0]
        try:
            if not _ip_is_public(ipaddress.ip_address(addr)):
                return False
        except ValueError:
            return False
    return True


def _ip_is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def assert_public_fetch_target(url: str) -> None:
    if not is_public_fetch_target(url):
        raise ValueError("Адрес недоступен: внутренние и локальные адреса запрещены")


class _StripAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None:
            new_req.remove_header("Authorization")
            new_req.remove_header("Proxy-authorization")
        return new_req


def build_safe_opener(proxy_url: str | None = None) -> urllib.request.OpenerDirector:
    """Opener that never leaks credentials across redirects.

    With proxy_url, all traffic goes through the local proxy router (which
    applies per-host bypass rules itself). Without it, connections are direct
    and environment proxy variables are ignored for determinism.
    """
    handlers: list = [_StripAuthOnRedirect()]
    if proxy_url:
        handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)
