"""Built-in browser power tools: Cookie Extractor formatters, Unlock Copy, PiP, and SponsorBlock re-exports."""

from __future__ import annotations

import json
from typing import Any

from .extensions.sponsorblock import (
    ALL_CATEGORY_IDS,
    DEFAULT_SPONSORBLOCK_CATEGORIES,
    SPONSORBLOCK_CATEGORIES,
    build_sponsorblock_disable_js,
    build_sponsorblock_js,
    clear_sponsorblock_cache,
    compute_video_hash_prefix,
    extract_youtube_video_id,
    fetch_sponsorblock_segments,
    normalize_categories,
)

__all__ = [
    "ALL_CATEGORY_IDS",
    "DEFAULT_SPONSORBLOCK_CATEGORIES",
    "SPONSORBLOCK_CATEGORIES",
    "build_sponsorblock_disable_js",
    "build_sponsorblock_js",
    "clear_sponsorblock_cache",
    "compute_video_hash_prefix",
    "extract_youtube_video_id",
    "fetch_sponsorblock_segments",
    "normalize_categories",
    "format_cookies_json",
    "format_cookies_netscape",
    "UNLOCK_COPY_JS",
    "PIP_TOGGLE_JS",
]


def format_cookies_json(cookies: list[dict[str, Any]]) -> str:
    out = []
    for c in cookies:
        out.append(
            {
                "domain": c.get("domain", ""),
                "expirationDate": c.get("expires", 0) or None,
                "httpOnly": bool(c.get("httpOnly", False)),
                "name": c.get("name", ""),
                "path": c.get("path", "/"),
                "secure": bool(c.get("secure", False)),
                "session": bool(c.get("session", False)),
                "value": c.get("value", ""),
            }
        )
    return json.dumps(out, indent=2, ensure_ascii=False)


def format_cookies_netscape(cookies: list[dict[str, Any]]) -> str:
    lines = ["# Netscape HTTP Cookie File", "# Exported by Lumen Browser", ""]
    for c in cookies:
        domain = str(c.get("domain", "") or "")
        include_sub = "TRUE" if domain.startswith(".") else "FALSE"
        path = str(c.get("path", "/") or "/")
        secure = "TRUE" if c.get("secure") else "FALSE"
        exp = int(c.get("expires", 0) or 0)
        name = str(c.get("name", "") or "")
        val = str(c.get("value", "") or "")
        lines.append(f"{domain}\t{include_sub}\t{path}\t{secure}\t{exp}\t{name}\t{val}")
    return "\n".join(lines) + "\n"


UNLOCK_COPY_JS = r"""
(() => {
  try {
    const events = ['contextmenu', 'selectstart', 'copy', 'cut', 'mousedown', 'mouseup'];
    for (const ev of events) {
      window.addEventListener(ev, (e) => e.stopPropagation(), true);
      document['on' + ev] = null;
      if (document.body) document.body['on' + ev] = null;
    }
    let st = document.getElementById('lumen-unlock-copy');
    if (!st) {
      st = document.createElement('style');
      st.id = 'lumen-unlock-copy';
      (document.head || document.documentElement).appendChild(st);
    }
    st.textContent = '*, *::before, *::after { -webkit-user-select: text !important; user-select: text !important; }';
    return 'ok';
  } catch (e) {
    return 'err';
  }
})()
"""

PIP_TOGGLE_JS = r"""
(async () => {
  try {
    if (document.pictureInPictureElement) {
      await document.exitPictureInPicture();
      return 'exited';
    }
    const vids = Array.from(document.querySelectorAll('video')).filter(v => v.readyState >= 1);
    const playing = vids.find(v => !v.paused) || vids[0];
    if (playing && playing.requestPictureInPicture) {
      playing.removeAttribute('disablepictureinpicture');
      await playing.requestPictureInPicture();
      return 'entered';
    }
    return 'no_video';
  } catch (e) {
    return 'err';
  }
})()
"""
