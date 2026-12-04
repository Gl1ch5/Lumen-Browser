"""Shared outbound HTTP helpers for Lumen Browser.

urllib's default redirect handler forwards ALL request headers (including
Authorization) to the redirect target, so a malicious or compromised endpoint
can steal API keys / sync tokens with a single 302. build_safe_opener strips
credential headers on every redirect.
"""

from __future__ import annotations

import urllib.request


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
