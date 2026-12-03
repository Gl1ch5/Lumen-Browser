"""Rebuilt native SponsorBlock extension for YouTube (ajayyy/SponsorBlock protocol & player UI).

Features:
- Privacy-preserving SHA-256 hash prefix API (`/api/skipSegments/{sha256[:4]}`) with direct fallback
- Official category palette, actionTypes (`skip`, `mute`, `poi`, `full`), and per-category selection
- Color-coded segment markers rendered directly on YouTube's `.ytp-progress-list` timeline
- Interactive Skip Notice with 1-click Undo / Un-skip (prevents re-skipping the undone segment)
- Automatic mute/unmute for `mute` segments & "Jump to highlight" pill for `poi_highlight`
- Persistent skips counter & seconds-saved telemetry via WebMessage bridge
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from typing import Any
from urllib.parse import parse_qs, quote, urlparse
import urllib.request

logger = logging.getLogger("lumen.sponsorblock")

SPONSORBLOCK_API_BASE = "https://sponsor.ajay.app"

SPONSORBLOCK_CATEGORIES: tuple[dict[str, Any], ...] = (
    {"id": "sponsor", "color": "#00d400", "name_ru": "Спонсор", "name_en": "Sponsor", "default": True},
    {"id": "selfpromo", "color": "#ffff00", "name_ru": "Самореклама", "name_en": "Self Promotion", "default": True},
    {"id": "interaction", "color": "#cc00ff", "name_ru": "Подписка и лайки", "name_en": "Interaction Reminder", "default": True},
    {"id": "intro", "color": "#00ffff", "name_ru": "Интро / Заставка", "name_en": "Intro / Intermission", "default": True},
    {"id": "outro", "color": "#0202ed", "name_ru": "Аутро / Титры", "name_en": "Outro / Endcards", "default": True},
    {"id": "preview", "color": "#008fd6", "name_ru": "Превью / Повтор", "name_en": "Preview / Recap", "default": False},
    {"id": "music_offtopic", "color": "#ff9900", "name_ru": "Немузыкальная часть", "name_en": "Non-Music Section", "default": True},
    {"id": "filler", "color": "#7300ff", "name_ru": "Офтоп / Вода", "name_en": "Filler Tangent", "default": False},
    {"id": "poi_highlight", "color": "#ff1684", "name_ru": "Главный момент", "name_en": "Highlight", "default": True},
)

DEFAULT_SPONSORBLOCK_CATEGORIES: list[str] = [
    c["id"] for c in SPONSORBLOCK_CATEGORIES if c["default"]
]
ALL_CATEGORY_IDS: frozenset[str] = frozenset(c["id"] for c in SPONSORBLOCK_CATEGORIES)

_SB_CACHE_LOCK = threading.Lock()
_SB_CACHE: dict[tuple[str, tuple[str, ...]], tuple[float, list[dict[str, Any]]]] = {}
_SB_TTL = 1800.0


def normalize_categories(raw: Any) -> list[str]:
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                raw = parsed
            else:
                raw = [s.strip() for s in raw.split(",") if s.strip()]
        except Exception:
            raw = [s.strip() for s in raw.split(",") if s.strip()]
    if not isinstance(raw, (list, tuple, set)):
        return list(DEFAULT_SPONSORBLOCK_CATEGORIES)
    out = [str(c).strip() for c in raw if str(c).strip() in ALL_CATEGORY_IDS]
    return out or list(DEFAULT_SPONSORBLOCK_CATEGORIES)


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


def compute_video_hash_prefix(video_id: str, length: int = 4) -> str:
    digest = hashlib.sha256(video_id.encode("utf-8")).hexdigest()
    return digest[: max(4, min(32, int(length)))]


def _open_sb_request(api_url: str, local_proxy_url: str | None = None, timeout: float = 3.5) -> Any:
    req = urllib.request.Request(
        api_url,
        headers={
            "User-Agent": "LumenBrowser-SponsorBlock/7.1",
            "Accept": "application/json",
        },
    )
    if local_proxy_url:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": local_proxy_url, "https": local_proxy_url})
        )
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _parse_segment_items(raw_items: Any, allowed_cats: set[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(raw_items, list):
        return out
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        cat = str(item.get("category") or "sponsor")
        if allowed_cats and cat not in allowed_cats:
            continue
        action = str(item.get("actionType") or "skip")
        seg = item.get("segment")
        if not isinstance(seg, list) or len(seg) != 2:
            continue
        try:
            start_s = float(seg[0])
            end_s = float(seg[1])
        except Exception:
            continue
        # poi_highlight / full can have start == end (0 duration)
        if action in ("skip", "mute") and end_s <= start_s + 0.35:
            continue
        out.append(
            {
                "start": round(start_s, 3),
                "end": round(end_s, 3),
                "category": cat,
                "actionType": action,
                "uuid": str(item.get("UUID") or ""),
                "videoDuration": float(item.get("videoDuration") or 0.0),
                "locked": int(item.get("locked") or 0),
                "votes": int(item.get("votes") or 0),
            }
        )
    out.sort(key=lambda s: (s["start"], s["end"]))
    return out


def fetch_sponsorblock_segments(
    video_id: str,
    local_proxy_url: str | None = None,
    categories: list[str] | None = None,
    use_hash_prefix: bool = True,
) -> list[dict[str, Any]]:
    """Fetch segments from official SponsorBlock servers using privacy-preserving hash prefix API."""
    if not video_id:
        return []
    cat_list = normalize_categories(categories) if categories is not None else list(DEFAULT_SPONSORBLOCK_CATEGORIES)
    cat_tuple = tuple(sorted(cat_list))
    cache_key = (video_id, cat_tuple)
    now = time.time()

    with _SB_CACHE_LOCK:
        cached = _SB_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _SB_TTL:
            return list(cached[1])

    cats_q = quote(json.dumps(cat_list))
    actions_q = quote(json.dumps(["skip", "mute", "poi", "full"]))
    allowed_set = set(cat_list)
    segments: list[dict[str, Any]] = []
    fetched_ok = False

    if use_hash_prefix:
        prefix = compute_video_hash_prefix(video_id, 4)
        api_url = (
            f"{SPONSORBLOCK_API_BASE}/api/skipSegments/{prefix}"
            f"?categories={cats_q}&actionTypes={actions_q}"
        )
        try:
            with _open_sb_request(api_url, local_proxy_url=local_proxy_url) as resp:
                raw = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if isinstance(raw, list):
                fetched_ok = True
                for video_entry in raw:
                    if isinstance(video_entry, dict) and str(video_entry.get("videoID") or "") == video_id:
                        segments = _parse_segment_items(video_entry.get("segments"), allowed_set)
                        break
        except urllib.error.HTTPError as he:
            if he.code == 404:
                fetched_ok = True
                segments = []
        except Exception:
            logger.debug("SponsorBlock hash-prefix lookup failed for %s; trying direct", video_id)

    if not fetched_ok:
        direct_url = (
            f"{SPONSORBLOCK_API_BASE}/api/skipSegments"
            f"?videoID={quote(video_id)}&categories={cats_q}&actionTypes={actions_q}"
        )
        try:
            with _open_sb_request(direct_url, local_proxy_url=local_proxy_url) as resp:
                raw = json.loads(resp.read().decode("utf-8", errors="ignore"))
            segments = _parse_segment_items(raw, allowed_set)
        except Exception:
            segments = []

    with _SB_CACHE_LOCK:
        if len(_SB_CACHE) > 256:
            _SB_CACHE.clear()
        _SB_CACHE[cache_key] = (now, list(segments))
    return segments


def clear_sponsorblock_cache() -> None:
    with _SB_CACHE_LOCK:
        _SB_CACHE.clear()


def build_sponsorblock_disable_js() -> str:
    return r"""
(() => {
  try {
    if (window.__lumenSbTimer) { clearInterval(window.__lumenSbTimer); window.__lumenSbTimer = null; }
    if (window.__lumenSbBarTimer) { clearInterval(window.__lumenSbBarTimer); window.__lumenSbBarTimer = null; }
    if (window.__lumenSbVideo && window.__lumenSbTimeHandler) {
      try { window.__lumenSbVideo.removeEventListener('timeupdate', window.__lumenSbTimeHandler); } catch (_) {}
    }
    window.__lumenSbSegs = [];
    window.__lumenSbEnabled = false;
    ['lumen-sb-bar', 'lumen-sb-notice', 'lumen-sb-poi-btn', 'lumen-sb-full-pill', 'lumen-sb-style'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.remove();
    });
  } catch (_) {}
})();
"""


def build_sponsorblock_js(
    video_id: str,
    segments: list[dict[str, Any]],
    *,
    show_bar: bool = True,
    show_notice: bool = True,
    mute_segments: bool = True,
    lang: str = "ru",
) -> str:
    """Build the self-contained SponsorBlock player script injected into YouTube tabs."""
    cat_meta = {
        c["id"]: {
            "color": c["color"],
            "label": c["name_ru"] if lang == "ru" else c["name_en"],
        }
        for c in SPONSORBLOCK_CATEGORIES
    }
    cfg = {
        "vid": video_id,
        "segments": segments or [],
        "showBar": bool(show_bar),
        "showNotice": bool(show_notice),
        "muteSegments": bool(mute_segments),
        "lang": lang if lang in ("ru", "en") else "ru",
        "cats": cat_meta,
    }
    cfg_json = json.dumps(cfg, ensure_ascii=False)
    return f"""
(() => {{
  try {{
    const CFG = {cfg_json};
    const isRu = CFG.lang === 'ru';
    window.__lumenSbEnabled = true;
    window.__lumenSbVid = CFG.vid;
    window.__lumenSbSegs = CFG.segments || [];

    if (window.__lumenSbTimer) {{ clearInterval(window.__lumenSbTimer); window.__lumenSbTimer = null; }}
    if (window.__lumenSbBarTimer) {{ clearInterval(window.__lumenSbBarTimer); window.__lumenSbBarTimer = null; }}
    if (window.__lumenSbVideo && window.__lumenSbTimeHandler) {{
      try {{ window.__lumenSbVideo.removeEventListener('timeupdate', window.__lumenSbTimeHandler); }} catch (_) {{}}
    }}

    const cleanupUi = () => {{
      ['lumen-sb-bar', 'lumen-sb-notice', 'lumen-sb-poi-btn', 'lumen-sb-full-pill'].forEach((id) => {{
        const el = document.getElementById(id);
        if (el) el.remove();
      }});
    }};
    cleanupUi();

    // Ensure crisp flat styles matching Lumen UI
    if (!document.getElementById('lumen-sb-style')) {{
      const st = document.createElement('style');
      st.id = 'lumen-sb-style';
      st.textContent = `
        #lumen-sb-bar {{
          position: absolute;
          inset: 0;
          pointer-events: none;
          z-index: 42;
          overflow: visible;
        }}
        .lumen-sb-seg {{
          position: absolute;
          top: 0;
          bottom: 0;
          opacity: 0.78;
          pointer-events: none;
        }}
        .lumen-sb-seg-poi {{
          width: 4px !important;
          margin-left: -2px;
          opacity: 0.96;
          border-radius: 1px;
        }}
        #lumen-sb-notice {{
          position: fixed;
          right: 18px;
          bottom: 72px;
          z-index: 2147483645;
          display: flex;
          align-items: center;
          gap: 10px;
          padding: 8px 12px;
          border-radius: 8px;
          background: rgba(20, 20, 24, 0.94);
          border: 1px solid rgba(255, 255, 255, 0.14);
          color: #f4f4f5;
          font: 500 12.5px/1.3 "Segoe UI", Inter, sans-serif;
          transition: opacity 150ms ease;
        }}
        #lumen-sb-notice .sb-swatch {{
          width: 8px;
          height: 8px;
          border-radius: 2px;
          flex-shrink: 0;
        }}
        #lumen-sb-notice .sb-btn {{
          border: 1px solid rgba(255, 255, 255, 0.18);
          background: rgba(255, 255, 255, 0.08);
          color: #ffffff;
          border-radius: 5px;
          padding: 3px 8px;
          font: 500 11.5px/1.2 "Segoe UI", Inter, sans-serif;
          cursor: pointer;
        }}
        #lumen-sb-notice .sb-btn:hover {{
          background: rgba(255, 255, 255, 0.16);
        }}
        #lumen-sb-notice .sb-x {{
          border: none;
          background: transparent;
          color: rgba(255, 255, 255, 0.65);
          cursor: pointer;
          font-size: 14px;
          line-height: 1;
          padding: 2px 4px;
        }}
        #lumen-sb-poi-btn {{
          position: fixed;
          right: 18px;
          bottom: 120px;
          z-index: 2147483644;
          display: inline-flex;
          align-items: center;
          gap: 8px;
          padding: 7px 12px;
          border-radius: 8px;
          background: rgba(20, 20, 24, 0.92);
          border: 1px solid rgba(255, 22, 132, 0.55);
          color: #f4f4f5;
          font: 500 12px/1.2 "Segoe UI", Inter, sans-serif;
          cursor: pointer;
        }}
        #lumen-sb-poi-btn:hover {{
          background: rgba(34, 24, 32, 0.96);
        }}
        #lumen-sb-full-pill {{
          position: fixed;
          right: 18px;
          top: 68px;
          z-index: 2147483643;
          padding: 5px 10px;
          border-radius: 6px;
          background: rgba(20, 20, 24, 0.9);
          border: 1px solid rgba(255, 255, 255, 0.16);
          color: #f4f4f5;
          font: 500 11.5px/1.2 "Segoe UI", Inter, sans-serif;
          pointer-events: none;
        }}
      `;
      (document.head || document.documentElement).appendChild(st);
    }}

    if (!window.__lumenSbSegs.length) return;

    const skippedSet = new Set();
    const undoneSet = new Set();
    let mutedBySb = false;
    let prevMuteState = false;
    let activeMuteUuid = '';

    const fmtSec = (sec) => {{
      const s = Math.max(0, Math.round(sec));
      if (s < 60) return s + (isRu ? 'с' : 's');
      return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
    }};

    const catInfo = (cat) => CFG.cats[cat] || {{ color: '#00d400', label: cat || 'Sponsor' }};

    const getVideo = () => document.querySelector('video.html5-main-video') || document.querySelector('video');

    const postStat = (seg, savedSec) => {{
      try {{
        if (window.chrome && window.chrome.webview) {{
          window.chrome.webview.postMessage({{
            __lumen: 'sponsorblock_skip',
            videoId: CFG.vid,
            uuid: seg.uuid || '',
            category: seg.category || 'sponsor',
            savedSec: Math.max(0, Number(savedSec) || 0),
          }});
        }}
      }} catch (_) {{}}
    }};

    const showSkipNotice = (seg, backToTime) => {{
      if (!CFG.showNotice) return;
      const old = document.getElementById('lumen-sb-notice');
      if (old) old.remove();
      const ci = catInfo(seg.category);
      const saved = Math.max(0, seg.end - Math.max(seg.start, backToTime));
      const box = document.createElement('div');
      box.id = 'lumen-sb-notice';
      const sw = document.createElement('span');
      sw.className = 'sb-swatch';
      sw.style.background = ci.color;
      const txt = document.createElement('span');
      txt.textContent = (isRu ? 'Пропущено: ' : 'Skipped: ') + ci.label + ' (' + fmtSec(saved) + ')';
      const undo = document.createElement('button');
      undo.className = 'sb-btn';
      undo.type = 'button';
      undo.textContent = isRu ? 'Отменить' : 'Undo';
      undo.addEventListener('click', () => {{
        const v = getVideo();
        const key = seg.uuid || (seg.start + ':' + seg.end);
        undoneSet.add(key);
        if (v) v.currentTime = Math.max(0, seg.start);
        box.remove();
      }});
      const closeBtn = document.createElement('button');
      closeBtn.className = 'sb-x';
      closeBtn.type = 'button';
      closeBtn.textContent = '×';
      closeBtn.addEventListener('click', () => box.remove());

      box.append(sw, txt, undo, closeBtn);
      (document.body || document.documentElement).appendChild(box);
      clearTimeout(window.__lumenSbNoticeTimer);
      window.__lumenSbNoticeTimer = setTimeout(() => {{
        if (box.parentElement) box.remove();
      }}, 4200);
    }};

    // Render full-video label if present
    const fullSeg = window.__lumenSbSegs.find((s) => s.actionType === 'full');
    if (fullSeg) {{
      const ci = catInfo(fullSeg.category);
      const pill = document.createElement('div');
      pill.id = 'lumen-sb-full-pill';
      pill.style.borderColor = ci.color;
      pill.textContent = (isRu ? 'Видео целиком: ' : 'Full video: ') + ci.label;
      (document.body || document.documentElement).appendChild(pill);
      setTimeout(() => {{ if (pill.parentElement) pill.remove(); }}, 6000);
    }}

    // Render Highlight jump button if poi_highlight exists
    const poiSeg = window.__lumenSbSegs.find((s) => s.actionType === 'poi' || s.category === 'poi_highlight');
    if (poiSeg) {{
      const btn = document.createElement('button');
      btn.id = 'lumen-sb-poi-btn';
      btn.type = 'button';
      btn.textContent = (isRu ? 'К главному моменту · ' : 'Jump to highlight · ') + fmtSec(poiSeg.start);
      btn.addEventListener('click', () => {{
        const v = getVideo();
        if (v) v.currentTime = Math.max(0, poiSeg.start);
        btn.remove();
      }});
      (document.body || document.documentElement).appendChild(btn);
      setTimeout(() => {{ if (btn.parentElement) btn.remove(); }}, 12000);
    }}

    // Render colored segment markers directly on YouTube timeline
    const renderProgressBar = () => {{
      if (!CFG.showBar || window.__lumenSbVid !== CFG.vid) return;
      const v = getVideo();
      const progList = document.querySelector('.ytp-progress-list');
      if (!v || !progList || !isFinite(v.duration) || v.duration <= 0) return;
      const dur = v.duration;
      let bar = document.getElementById('lumen-sb-bar');
      if (!bar || bar.parentElement !== progList) {{
        if (bar) bar.remove();
        bar = document.createElement('div');
        bar.id = 'lumen-sb-bar';
        progList.appendChild(bar);
      }}
      const sig = CFG.vid + ':' + Math.round(dur) + ':' + window.__lumenSbSegs.length;
      if (bar.dataset.sig === sig) return;
      bar.dataset.sig = sig;
      bar.innerHTML = '';

      for (const s of window.__lumenSbSegs) {{
        if (s.actionType === 'full') continue;
        const ci = catInfo(s.category);
        const leftPct = Math.max(0, Math.min(100, (s.start / dur) * 100));
        const isPoi = s.actionType === 'poi' || s.category === 'poi_highlight';
        const widthPct = isPoi ? 0.5 : Math.max(0.35, Math.min(100 - leftPct, ((s.end - s.start) / dur) * 100));
        const segEl = document.createElement('div');
        segEl.className = 'lumen-sb-seg' + (isPoi ? ' lumen-sb-seg-poi' : '');
        segEl.style.left = leftPct.toFixed(3) + '%';
        if (!isPoi) segEl.style.width = widthPct.toFixed(3) + '%';
        segEl.style.background = ci.color;
        bar.appendChild(segEl);
      }}
    }};

    const checkSegments = () => {{
      if (!window.__lumenSbEnabled || window.__lumenSbVid !== CFG.vid) return;
      const v = getVideo();
      if (!v || !isFinite(v.currentTime)) return;
      const t = v.currentTime;

      // Handle mute segments
      if (CFG.muteSegments) {{
        const inMute = window.__lumenSbSegs.find(
          (s) => s.actionType === 'mute' && t >= s.start && t < s.end - 0.15
        );
        if (inMute) {{
          const mKey = inMute.uuid || (inMute.start + ':' + inMute.end);
          if (!undoneSet.has(mKey) && activeMuteUuid !== mKey) {{
            if (!mutedBySb) prevMuteState = !!v.muted;
            v.muted = true;
            mutedBySb = true;
            activeMuteUuid = mKey;
          }}
        }} else if (mutedBySb) {{
          v.muted = prevMuteState;
          mutedBySb = false;
          activeMuteUuid = '';
        }}
      }}

      if (v.paused) return;

      for (const s of window.__lumenSbSegs) {{
        if ((s.actionType || 'skip') !== 'skip') continue;
        if (t >= s.start && t < s.end - 0.35) {{
          const key = s.uuid || (s.start + ':' + s.end);
          if (undoneSet.has(key)) continue;
          const prevTime = t;
          const targetEnd = isFinite(v.duration) && s.end >= v.duration - 0.25 ? Math.max(0, v.duration - 0.05) : s.end;
          v.currentTime = targetEnd;
          if (!skippedSet.has(key)) {{
            skippedSet.add(key);
            postStat(s, Math.max(0, targetEnd - prevTime));
          }}
          showSkipNotice(s, prevTime);
          break;
        }}
      }}
    }};

    const bindVideo = () => {{
      const v = getVideo();
      if (v && window.__lumenSbVideo !== v) {{
        if (window.__lumenSbVideo && window.__lumenSbTimeHandler) {{
          try {{ window.__lumenSbVideo.removeEventListener('timeupdate', window.__lumenSbTimeHandler); }} catch (_) {{}}
        }}
        window.__lumenSbVideo = v;
        window.__lumenSbTimeHandler = checkSegments;
        v.addEventListener('timeupdate', checkSegments);
      }}
    }};

    bindVideo();
    renderProgressBar();
    window.__lumenSbTimer = setInterval(() => {{
      if (window.__lumenSbVid !== CFG.vid) {{
        clearInterval(window.__lumenSbTimer);
        return;
      }}
      bindVideo();
      checkSegments();
    }}, 180);
    window.__lumenSbBarTimer = setInterval(() => {{
      if (window.__lumenSbVid !== CFG.vid) {{
        clearInterval(window.__lumenSbBarTimer);
        return;
      }}
      renderProgressBar();
    }}, 1200);
  }} catch (_) {{}}
}})();
"""
