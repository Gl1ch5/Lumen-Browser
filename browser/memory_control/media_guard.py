"""Video/media activity guard: protects tabs with loaded or buffered videos from RAM discard."""

from __future__ import annotations

from typing import Any

# Injected lightweight page observer: detects loaded/playing HTML5 <video> elements (including paused buffered videos)
# and signals Lumen ONLY when state changes, plus notifies quiet scroll settle for fresh visual snapshots.
MEDIA_GUARD_JS = r"""
(() => {
  try {
    if (window.__lumenMediaGuardInstalled) return;
    window.__lumenMediaGuardInstalled = true;

    let lastSig = '';
    const inspectMedia = () => {
      let hasLoadedVideo = false;
      let isVideoPlaying = false;
      let maxBuffered = 0;
      const vids = document.querySelectorAll('video');
      for (const v of vids) {
        if (!v) continue;
        // Ignore tiny decorative/preview loop videos (<120px) or background ambient loops without controls/audio
        const rect = v.getBoundingClientRect ? v.getBoundingClientRect() : { width: 0, height: 0 };
        const hasSource = !!(v.currentSrc || v.src || v.querySelector('source'));
        const ready = Number(v.readyState || 0);
        let buf = 0;
        try {
          if (v.buffered && v.buffered.length > 0) {
            buf = v.buffered.end(v.buffered.length - 1) - v.buffered.start(0);
          }
        } catch (_) {}
        const largeEnough = (rect.width >= 140 && rect.height >= 80) || (v.videoWidth >= 200 && v.videoHeight >= 120);
        const meaningful = hasSource && (ready >= 2 || buf >= 0.5) && (largeEnough || !v.muted || !v.loop);
        if (meaningful) {
          hasLoadedVideo = true;
          if (buf > maxBuffered) maxBuffered = buf;
          if (!v.paused && !v.ended) {
            isVideoPlaying = true;
          }
        }
      }
      const sig = `${hasLoadedVideo ? 1 : 0}:${isVideoPlaying ? 1 : 0}`;
      if (sig !== lastSig) {
        lastSig = sig;
        try {
          if (window.chrome && window.chrome.webview) {
            window.chrome.webview.postMessage({
              __lumen: 'media_state',
              hasLoadedVideo,
              isVideoPlaying,
              bufferedSec: Math.round(maxBuffered * 10) / 10,
            });
          }
        } catch (_) {}
      }
    };

    const mediaEvents = ['loadeddata', 'canplay', 'playing', 'pause', 'ended', 'emptied'];
    for (const ev of mediaEvents) {
      document.addEventListener(ev, (e) => {
        if (e && e.target && e.target.tagName === 'VIDEO') {
          inspectMedia();
        }
      }, true);
    }

    // Subtle debounced scroll settle hint so freeze-snapshot stays fresh without polling
    let scrollTimer = null;
    let lastHintTs = 0;
    window.addEventListener('scroll', () => {
      clearTimeout(scrollTimer);
      scrollTimer = setTimeout(() => {
        const now = Date.now();
        if (now - lastHintTs < 10000) return;
        lastHintTs = now;
        try {
          if (window.chrome && window.chrome.webview) {
            window.chrome.webview.postMessage({ __lumen: 'snapshot_hint' });
          }
        } catch (_) {}
      }, 1400);
    }, { passive: true });

    setTimeout(inspectMedia, 900);
    setInterval(inspectMedia, 4500);
  } catch (_) {}
})();
"""


def evaluate_tab_protection(
    tab: Any,
    settings: dict[str, Any],
    *,
    is_active: bool = False,
    allow_pinned: bool = False,
    allow_video_discard: bool = False,
) -> tuple[bool, str]:
    """Return (is_protected, reason) deciding if a tab must not be unloaded from RAM."""
    if is_active:
        return True, "active"
    if getattr(tab, "is_playing_audio", False):
        return True, "audio"
    if getattr(tab, "pinned", False) and not allow_pinned:
        return True, "pinned"
    protect_video = bool(settings.get("protect_video_tabs", True))
    if protect_video and not allow_video_discard:
        if getattr(tab, "has_loaded_video", False) or getattr(tab, "is_video_playing", False):
            return True, "video"
    return False, ""
