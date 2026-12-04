"""Low-RAM Chromium/WebView2 launch flags and YouTube RAM Diet (ambient blur, previews, telemetry)."""

from __future__ import annotations

from typing import Any

YOUTUBE_BLOAT_SUBSTRINGS: tuple[str, ...] = (
    "/api/stats/",
    "/youtubei/v1/log_event",
    "/ptracking",
    "/pcs/activeview",
    "/pagead/",
    "/error_204",
    "/generate_204",
    "/youtubei/v1/att/",
    "doubleclick.net",
    "googlesyndication.com",
)


def is_youtube_bloat_url(url: str) -> bool:
    """Return True if URL is heavy YouTube telemetry, tracking, or ad bloat safe to block."""
    if not url or not url.startswith(("http://", "https://")):
        return False
    low = url.lower()
    if "youtube.com" not in low and "youtu.be" not in low and "googlevideo.com" not in low:
        return False
    return any(tok in low for tok in YOUTUBE_BLOAT_SUBSTRINGS)


YOUTUBE_RAM_DIET_JS = r"""
(() => {
  try {
    const h = (location.hostname || '').toLowerCase();
    if (h !== 'youtube.com' && !h.endsWith('.youtube.com')) return;
    if (window.__lumenYtDietInstalled) return;
    window.__lumenYtDietInstalled = true;

    const STYLE_ID = 'lumen-yt-ram-diet';
    const css = `
      #cinematics, #cinematics-container, ytd-watch-flexy #cinematics,
      .ytp-ambient-mode-canvas, .html5-video-player .ytp-ce-element-shadow {
        display: none !important;
        visibility: hidden !important;
      }
      ytd-video-preview, #video-preview, #mouseover-overlay, #hover-overlays {
        display: none !important;
        pointer-events: none !important;
      }
      /* Virtualize offscreen feed cards natively via Chromium content-visibility without shifting scroll */
      ytd-rich-grid-renderer ytd-rich-item-renderer {
        content-visibility: auto;
        contain-intrinsic-size: auto 320px;
      }
    `;
    const injectStyle = () => {
      let el = document.getElementById(STYLE_ID);
      if (!el) {
        el = document.createElement('style');
        el.id = STYLE_ID;
        (document.head || document.documentElement).appendChild(el);
      }
      if (el.textContent !== css) el.textContent = css;
    };
    injectStyle();

    const pruneDom = () => {
      try {
        injectStyle();
        // Clean up hidden hover-preview video decoders without touching feed layout or scroll position
        document.querySelectorAll('ytd-video-preview video, #video-preview video').forEach((v) => {
          try { v.pause(); v.removeAttribute('src'); v.load(); v.remove(); } catch (_) {}
        });
        const flexy = document.querySelector('ytd-watch-flexy[is-cinematics-enabled]');
        if (flexy) flexy.removeAttribute('is-cinematics-enabled');
      } catch (_) {}
    };

    document.addEventListener('DOMContentLoaded', pruneDom, { once: true });
    setInterval(pruneDom, 12000);
  } catch (_) {}
})();
"""


def get_low_ram_chromium_args(settings: dict[str, Any]) -> list[str]:
    """Return tuned Chromium/WebView2 launch flags to dramatically lower baseline RAM."""
    mode = str(settings.get("ram_saver_mode", "aggressive") or "aggressive").lower()
    if mode == "off":
        return [
            "--disable-background-networking",
            "--disable-features=msEdgeSidebarV2,msSmartScreenProtection,msEdgeCollections",
            "--renderer-process-limit=4",
            "--process-per-site",
        ]
    limit = 2 if mode == "aggressive" else 3
    v8_mb = 256 if mode == "aggressive" else 384
    return [
        "--disable-background-networking",
        "--disable-features=msEdgeSidebarV2,msSmartScreenProtection,msEdgeCollections,BackForwardCache,Translate,OptimizationHints",
        f"--renderer-process-limit={limit}",
        "--process-per-site",
        f"--js-flags=--max-old-space-size={v8_mb}",
        "--aggressive-cache-discard",
        "--disk-cache-size=209715200",
        "--media-cache-size=67108864",
    ]
