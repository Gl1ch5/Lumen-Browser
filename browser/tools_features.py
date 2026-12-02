"""Built-in browser power tools: YouTube SponsorBlock, Cookie Extractor formatters, Unlock Copy, PiP."""

from __future__ import annotations

import json
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse
import urllib.request

_SB_CACHE_LOCK = threading.Lock()
_SB_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_SB_TTL = 1800.0


def extract_youtube_video_id(url: str) -> str | None:
    if not url:
        return None
    try:
        p = urlparse(url)
        host = (p.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if host == "youtu.be":
            vid = p.path.strip("/").split("/", 1)[0]
            return vid if len(vid) >= 6 else None
        if host in ("youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com"):
            if p.path == "/watch":
                vid = (parse_qs(p.query).get("v") or [""])[0]
                return vid if len(vid) >= 6 else None
            for prefix in ("/shorts/", "/embed/", "/live/"):
                if p.path.startswith(prefix):
                    vid = p.path[len(prefix) :].split("/", 1)[0]
                    return vid if len(vid) >= 6 else None
    except Exception:
        pass
    return None


def fetch_sponsorblock_segments(video_id: str, local_proxy_url: str | None = None) -> list[dict[str, Any]]:
    if not video_id:
        return []
    now = time.time()
    with _SB_CACHE_LOCK:
        cached = _SB_CACHE.get(video_id)
        if cached and (now - cached[0]) < _SB_TTL:
            return cached[1]

    cats = json.dumps(["sponsor", "selfpromo", "interaction", "intro", "outro", "music_offtopic"])
    api_url = f"https://sponsor.ajay.app/api/skipSegments?videoID={video_id}&categories={urllib.request.quote(cats)}"
    req = urllib.request.Request(api_url, headers={"User-Agent": "LumenBrowser/1.0"})
    segments: list[dict[str, Any]] = []
    try:
        if local_proxy_url:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": local_proxy_url, "https": local_proxy_url})
            )
            ctx = opener.open(req, timeout=2.5)
        else:
            ctx = urllib.request.urlopen(req, timeout=2.5)
        with ctx as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="ignore"))
        if isinstance(raw, list):
            for item in raw:
                seg = item.get("segment")
                if isinstance(seg, list) and len(seg) == 2:
                    start_s = float(seg[0])
                    end_s = float(seg[1])
                    if end_s > start_s + 0.4:
                        segments.append(
                            {
                                "start": start_s,
                                "end": end_s,
                                "category": str(item.get("category", "sponsor")),
                                "uuid": str(item.get("UUID", "")),
                            }
                        )
    except Exception:
        # 404 from SponsorBlock simply means no segments submitted for this video
        segments = []

    with _SB_CACHE_LOCK:
        if len(_SB_CACHE) > 256:
            _SB_CACHE.clear()
        _SB_CACHE[video_id] = (now, segments)
    return segments


def build_sponsorblock_js(video_id: str, segments: list[dict[str, Any]]) -> str:
    segs_json = json.dumps(segments)
    vid_json = json.dumps(video_id)
    return f"""
(() => {{
  try {{
    const vid = {vid_json};
    const segs = {segs_json};
    window.__lumenSbVid = vid;
    window.__lumenSbSegs = segs;
    window.__lumenSbLastSkip = '';

    const showToast = (label) => {{
      let toast = document.getElementById('lumen-sb-toast');
      if (!toast) {{
        toast = document.createElement('div');
        toast.id = 'lumen-sb-toast';
        toast.style.cssText = 'position:fixed;bottom:76px;right:20px;z-index:999999;padding:6px 12px;border-radius:6px;background:rgba(20,20,24,0.88);color:#fff;font:500 12px/1.2 sans-serif;pointer-events:none;opacity:0;transition:opacity 150ms ease;';
        (document.body || document.documentElement).appendChild(toast);
      }}
      toast.textContent = label;
      toast.style.opacity = '1';
      clearTimeout(window.__lumenSbToastTimer);
      window.__lumenSbToastTimer = setTimeout(() => {{ toast.style.opacity = '0'; }}, 1600);
    }};

    if (window.__lumenSbInterval) clearInterval(window.__lumenSbInterval);
    if (!segs || !segs.length) return;

    window.__lumenSbInterval = setInterval(() => {{
      if (window.__lumenSbVid !== vid) return;
      const v = document.querySelector('video.html5-main-video') || document.querySelector('video');
      if (!v || v.paused || !isFinite(v.currentTime)) return;
      const t = v.currentTime;
      for (const s of window.__lumenSbSegs) {{
        if (t >= s.start && t < s.end - 0.35) {{
          const key = vid + ':' + s.uuid;
          if (window.__lumenSbLastSkip === key && Math.abs(t - s.end) < 1.2) continue;
          window.__lumenSbLastSkip = key;
          v.currentTime = s.end;
          const cat = (s.category || 'sponsor').replace('_', ' ');
          showToast('Skipped ' + cat);
          break;
        }}
      }}
    }}, 220);
  }} catch (e) {{}}
}})();
"""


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
