"""BrowserTab: manages one browser tab backed by lazy-created, suspendable/discardable WebView2."""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from typing import TYPE_CHECKING, Any

import System.Windows.Forms as WinForms
from System import Action, Boolean, String
from System.Drawing import Color
from System.Threading.Tasks import Task, TaskScheduler
import Microsoft.Web.WebView2.Core as WVCore
from Microsoft.Web.WebView2.WinForms import WebView2

from .chrome_parity.permissions import normalize_permission_kind
from .context_menu import attach_context_menu
from .media.crash_recovery import (
    CRASH_STATE_TRACKER_JS,
    build_crash_fallback_html,
    build_restore_state_js,
)
from .extensions.sponsorblock import (
    build_sponsorblock_disable_js,
    build_sponsorblock_js,
    extract_youtube_video_id,
    fetch_sponsorblock_segments,
    normalize_categories,
)
from .memory_control import (
    MEDIA_GUARD_JS,
    YOUTUBE_RAM_DIET_JS,
    evaluate_tab_protection,
    is_blocked_tracker_url,
    is_youtube_bloat_url,
)
from .proxy import extract_host
from .storage import shorten_display_url
from .theme_utils import compute_adaptive_palette
from .translator import (
    add_host_to_translate_blacklist,
    maybe_auto_translate_tab,
    restore_tab_original,
)
from .vault.passwords import (
    PASSWORD_AUTOFILL_JS,
    build_autofill_push_js,
    generate_password,
)

SITE_THEME_SAMPLER_JS = r"""
(() => {
  try {
    const parseCssColor = (str) => {
      if (!str || str === 'transparent') return null;
      const m = str.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([\d.]+))?\s*\)/i);
      if (m) {
        const a = m[4] !== undefined ? parseFloat(m[4]) : 1;
        if (a <= 0.02) return null;
        return [parseInt(m[1], 10), parseInt(m[2], 10), parseInt(m[3], 10), a];
      }
      if (str[0] === '#') {
        let h = str.slice(1).trim();
        if (h.length === 3) h = h.split('').map(c => c + c).join('');
        if (h.length >= 6) {
          return [parseInt(h.slice(0,2),16), parseInt(h.slice(2,4),16), parseInt(h.slice(4,6),16), 1];
        }
      }
      return null;
    };

    const blend = (fg, bg) => {
      const a = fg[3] ?? 1;
      if (a >= 0.98) return [fg[0], fg[1], fg[2]];
      return [
        Math.round(fg[0] * a + bg[0] * (1 - a)),
        Math.round(fg[1] * a + bg[1] * (1 - a)),
        Math.round(fg[2] * a + bg[2] * (1 - a)),
      ];
    };

    const satOf = (rgb) => {
      const r = rgb[0]/255, g = rgb[1]/255, b = rgb[2]/255;
      const mx = Math.max(r, g, b), mn = Math.min(r, g, b);
      if (mx === mn) return 0;
      const l = (mx + mn) / 2;
      return (mx - mn) / (1 - Math.abs(2 * l - 1));
    };

    const htmlBg = parseCssColor(getComputedStyle(document.documentElement).backgroundColor);
    const bodyBg = document.body ? parseCssColor(getComputedStyle(document.body).backgroundColor) : null;
    const isDarkDoc = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    let baseBg = isDarkDoc ? [20, 20, 22] : [255, 255, 255];
    if (htmlBg && htmlBg[3] > 0.2) baseBg = blend(htmlBg, baseBg);
    if (bodyBg && bodyBg[3] > 0.2) baseBg = blend(bodyBg, baseBg);

    // Sample top edge strip (y=6 across viewport) so chrome blends seamlessly with site headers (YouTube, GitHub, etc.)
    const w = Math.max(200, window.innerWidth || 1000);
    const xs = [0.08, 0.26, 0.50, 0.74, 0.92].map(f => Math.round(w * f));
    const counts = new Map();
    for (const x of xs) {
      const stack = document.elementsFromPoint ? document.elementsFromPoint(x, 6) : [];
      let resolved = baseBg;
      for (const el of stack) {
        if (!el || el === document.documentElement) continue;
        const c = parseCssColor(getComputedStyle(el).backgroundColor);
        if (c && c[3] > 0.18) {
          resolved = blend(c, baseBg);
          break;
        }
      }
      const key = resolved.join(',');
      counts.set(key, (counts.get(key) || 0) + 1);
    }

    let bg = baseBg;
    let bestCnt = -1;
    for (const [k, cnt] of counts.entries()) {
      if (cnt > bestCnt) {
        bestCnt = cnt;
        bg = k.split(',').map(Number);
      }
    }

    // Check meta theme-color
    let metaColor = null;
    const metas = Array.from(document.querySelectorAll('meta[name="theme-color"]'));
    for (const m of metas) {
      const media = m.getAttribute('media');
      if (media && window.matchMedia && !window.matchMedia(media).matches) continue;
      const parsed = parseCssColor(m.getAttribute('content'));
      if (parsed) { metaColor = [parsed[0], parsed[1], parsed[2]]; break; }
    }
    if (bestCnt <= 1 && metaColor) {
      bg = metaColor;
    }

    // Extract clean brand/accent color
    let accent = null;
    if (metaColor && satOf(metaColor) >= 0.28) {
      accent = metaColor;
    }
    if (!accent) {
      const rootStyle = getComputedStyle(document.documentElement);
      for (const v of ['--accent', '--primary', '--brand-color', '--color-accent-fg', '--yt-spec-themed-blue']) {
        const c = parseCssColor(rootStyle.getPropertyValue(v).trim());
        if (c && satOf(c) >= 0.28) { accent = [c[0], c[1], c[2]]; break; }
      }
    }
    if (!accent) {
      const candidates = document.querySelectorAll('a, button, [role="button"], input[type="submit"]');
      let checked = 0;
      for (const el of candidates) {
        if (checked++ > 40) break;
        const st = getComputedStyle(el);
        for (const raw of [st.backgroundColor, st.color]) {
          const c = parseCssColor(raw);
          if (c && c[3] > 0.5 && satOf(c) >= 0.35) {
            accent = [c[0], c[1], c[2]];
            break;
          }
        }
        if (accent) break;
      }
    }
    // Transform bg if auto-dark filter is active on <html>
    if (document.documentElement.getAttribute('data-lumen-autodark') === '1') {
      const inv = bg.map(c => Math.round(232.05 - 0.82 * c));
      // Approximate 180deg hue rotation by reflecting RGB around mean luminance
      const mean = (Math.max(...inv) + Math.min(...inv));
      bg = inv.map(c => Math.max(0, Math.min(255, Math.round(mean - c))));
    }

    // Extract website font & safe @font-face / Google Font stylesheets
    let fontFamily = '';
    const fontLinks = [];
    const fontFaces = [];
    try {
      const bFont = document.body ? getComputedStyle(document.body).fontFamily : '';
      const hEl = document.querySelector('h1, header, nav');
      const hFont = hEl ? getComputedStyle(hEl).fontFamily : '';
      fontFamily = (bFont || hFont || '').trim();
      const firstToken = fontFamily.split(',')[0].replace(/['"]/g, '').trim().toLowerCase();
      for (const ln of document.querySelectorAll('link[rel="stylesheet"][href]')) {
        const href = ln.getAttribute('href') || '';
        if (/fonts\.(googleapis|bunny|gstatic)\.com/i.test(href)) {
          fontLinks.push(ln.href);
        }
        if (fontLinks.length >= 2) break;
      }
      for (const sheet of Array.from(document.styleSheets || [])) {
        try {
          for (const rule of Array.from(sheet.cssRules || [])) {
            if (rule.type === CSSRule.FONT_FACE_RULE) {
              const fam = (rule.style && rule.style.fontFamily || '').replace(/['"]/g, '').trim().toLowerCase();
              if (!firstToken || fam === firstToken) {
                fontFaces.push(rule.cssText);
                if (fontFaces.length >= 4) break;
              }
            }
          }
        } catch (e) {}
        if (fontFaces.length >= 4) break;
      }
    } catch (e) {}

    return JSON.stringify({ bg, accent, fontFamily, fontLinks, fontFaces });
  } catch (e) {
    return JSON.stringify(null);
  }
})()
"""

AUTO_DARK_JS = r"""
((enable) => {
  try {
    const STYLE_ID = 'lumen-autodark-style';
    const removeAutoDark = () => {
      document.documentElement.removeAttribute('data-lumen-autodark');
      const old = document.getElementById(STYLE_ID);
      if (old) old.remove();
    };
    if (!enable || (!location.protocol.startsWith('http') && location.protocol !== 'data:')) {
      removeAutoDark();
      return JSON.stringify({ darkened: false });
    }

    const parseColor = (str) => {
      if (!str || str === 'transparent') return null;
      const m = str.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([\d.]+))?\s*\)/i);
      if (!m) return null;
      const a = m[4] !== undefined ? parseFloat(m[4]) : 1;
      if (a <= 0.05) return null;
      return [parseInt(m[1], 10), parseInt(m[2], 10), parseInt(m[3], 10), a];
    };
    const lum = (rgb) => {
      const f = (c) => { const x = c / 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };
      return 0.2126 * f(rgb[0]) + 0.7152 * f(rgb[1]) + 0.0722 * f(rgb[2]);
    };

    // Measure true underlying page lightness without our filter
    const wasActive = document.documentElement.getAttribute('data-lumen-autodark') === '1';
    if (wasActive) document.documentElement.removeAttribute('data-lumen-autodark');

    let base = [255, 255, 255];
    const htmlC = parseColor(getComputedStyle(document.documentElement).backgroundColor);
    const bodyC = document.body ? parseColor(getComputedStyle(document.body).backgroundColor) : null;
    if (htmlC && htmlC[3] > 0.2) base = [htmlC[0], htmlC[1], htmlC[2]];
    if (bodyC && bodyC[3] > 0.2) base = [bodyC[0], bodyC[1], bodyC[2]];

    const w = Math.max(200, window.innerWidth || 1000);
    const h = Math.max(200, window.innerHeight || 700);
    let lightCount = 0;
    let total = 0;
    let lumSum = 0;
    for (const fx of [0.2, 0.5, 0.8]) {
      for (const fy of [0.2, 0.5, 0.8]) {
        const stack = document.elementsFromPoint ? document.elementsFromPoint(Math.round(w * fx), Math.round(h * fy)) : [];
        let c = base;
        for (const el of stack) {
          if (!el || el === document.documentElement) continue;
          const p = parseColor(getComputedStyle(el).backgroundColor);
          if (p && p[3] > 0.35) { c = [p[0], p[1], p[2]]; break; }
        }
        const l = lum(c);
        lumSum += l;
        if (l > 0.45) lightCount++;
        total++;
      }
    }

    const avgLum = total ? lumSum / total : lum(base);
    const isPredominantlyLight = avgLum > 0.45 && (lightCount / Math.max(1, total)) >= 0.5;

    if (!isPredominantlyLight) {
      removeAutoDark();
      return JSON.stringify({ darkened: false });
    }

    let styleEl = document.getElementById(STYLE_ID);
    if (!styleEl) {
      styleEl = document.createElement('style');
      styleEl.id = STYLE_ID;
      (document.head || document.documentElement).appendChild(styleEl);
    }
    styleEl.textContent = `
      html[data-lumen-autodark="1"] {
        filter: invert(0.91) hue-rotate(180deg) contrast(0.96) !important;
        background-color: #161618 !important;
      }
      html[data-lumen-autodark="1"] img,
      html[data-lumen-autodark="1"] video,
      html[data-lumen-autodark="1"] picture,
      html[data-lumen-autodark="1"] canvas,
      html[data-lumen-autodark="1"] iframe,
      html[data-lumen-autodark="1"] [style*="background-image"] {
        filter: invert(1) hue-rotate(180deg) !important;
      }
      html[data-lumen-autodark="1"] [style*="background-image"] img,
      html[data-lumen-autodark="1"] picture img {
        filter: none !important;
      }
    `;
    document.documentElement.setAttribute('data-lumen-autodark', '1');
    return JSON.stringify({ darkened: true });
  } catch (e) {
    return JSON.stringify({ darkened: false });
  }
})(__ENABLE__)
"""

if TYPE_CHECKING:
    from .app import BrowserApp

logger = logging.getLogger("lumen.tab")

INTERNAL_PAGES = {
    "newtab": "pages/newtab.html",
    "history": "pages/history.html",
    "downloads": "pages/downloads.html",
    "bookmarks": "pages/bookmarks.html",
    "passwords": "pages/passwords.html",
    "reading": "pages/reading.html",
    "taskmanager": "pages/taskmanager.html",
    "viewer": "pages/viewer.html",
    "settings": "pages/settings.html",
    "welcome": "pages/welcome.html",
}

INTERNAL_TITLES = {
    "newtab": "New Tab",
    "history": "History",
    "downloads": "Downloads",
    "bookmarks": "Bookmarks",
    "passwords": "Пароли",
    "reading": "Список для чтения",
    "taskmanager": "Диспетчер задач",
    "viewer": "Предпросмотр",
    "settings": "Settings",
    "welcome": "Настройка Lumen",
}

class BrowserTab:
    """Single browser tab with full Chromium WebView2 lifecycle & low-RAM suspension/discard."""

    def __init__(
        self,
        app: "BrowserApp",
        url: str = "lumen://newtab",
        title: str = "",
        favicon: str = "",
        pinned: bool = False,
        private: bool = False,
        lazy: bool = False,
    ):
        self.app = app
        self.id: str = uuid.uuid4().hex[:10]
        self.url: str = url or "lumen://newtab"
        self.title: str = title or self._default_title_for(self.url)
        self.favicon: str = favicon or ""
        self.pinned: bool = pinned
        self.private: bool = private

        self.is_loading: bool = False
        self.can_go_back: bool = False
        self.can_go_forward: bool = False
        self.is_playing_audio: bool = False
        self.has_loaded_video: bool = False
        self.is_video_playing: bool = False
        self.is_muted: bool = False
        self.is_sleeping: bool = False
        self.is_discarded: bool = lazy
        self.zoom_factor: float = 1.0
        self.last_active_at: float = time.time()
        self.site_theme: dict[str, Any] | None = None

        self.webview: WebView2 | None = None
        self.core: Any = None
        self._creating: bool = False
        self._ready: bool = False
        self._pending_url: str | None = None
        self._pending_deferral: Any = None
        self._pending_newwin_args: Any = None
        self._disposed: bool = False
        self._adblock_hooked: bool = False
        self._spa_sample_gen: int = 0
        self._translate_gen: int = 0
        self._silent_loading: bool = False
        self._prepaint_dark_script_id: str | None = None
        self._waking_behind_snapshot: bool = False
        self._snapshot_gen: int = 0

    @staticmethod
    def _default_title_for(url: str) -> str:
        if url.startswith("lumen://"):
            key = url[len("lumen://"):].split("?", 1)[0].strip("/") or "newtab"
            return INTERNAL_TITLES.get(key, "Lumen")
        return shorten_display_url(url)

    def _resolve_target_url(self, logical_url: str) -> str:
        if logical_url.startswith("lumen://"):
            rest = logical_url[len("lumen://"):]
            page, _, qs = rest.partition("?")
            page = page.strip("/") or "newtab"
            rel = INTERNAL_PAGES.get(page, INTERNAL_PAGES["newtab"])
            suffix = f"?{qs}" if qs else ""
            return f"{self.app.server.base_url}/{rel}{suffix}"
        return logical_url

    def _map_physical_to_logical(self, physical_url: str) -> str:
        base = self.app.server.base_url + "/"
        if physical_url.startswith(base):
            rel = physical_url[len(base):].split("?", 1)[0].split("#", 1)[0]
            for key, mapped in INTERNAL_PAGES.items():
                if rel == mapped:
                    return f"lumen://{key}"
        return physical_url

    def is_internal(self) -> bool:
        return self.url.startswith("lumen://")

    def reattach_to_app(self, new_app: "BrowserApp") -> None:
        """Re-parent this tab (including its live WebView2 control) into another BrowserApp window."""
        self.app = new_app
        if self.webview is not None and not self._disposed:
            try:
                if self.webview.Parent is not None:
                    self.webview.Parent.Controls.Remove(self.webview)
                self.webview.Dock = WinForms.DockStyle.Fill
                new_app.content_panel.Controls.Add(self.webview)
                self.webview.BringToFront()
                self.webview.Visible = True
                self.apply_color_scheme()
            except Exception:
                logger.exception("reattach_to_app failed; will recreate WebView2 on activate")
                self.webview = None
                self.core = None
                self._ready = False

    def to_state_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "url": self.url,
            "displayUrl": shorten_display_url(self.url),
            "title": self.title or self._default_title_for(self.url),
            "favicon": self.favicon,
            "pinned": self.pinned,
            "private": self.private,
            "loading": self.is_loading and not self._silent_loading,
            "canGoBack": self.can_go_back,
            "canGoForward": self.can_go_forward,
            "playingAudio": self.is_playing_audio,
            "hasVideo": self.has_loaded_video or self.is_video_playing,
            "muted": self.is_muted,
            "sleeping": self.is_sleeping or self.is_discarded,
            "discarded": self.is_discarded,
            "zoom": round(self.zoom_factor * 100),
            "bookmarked": self.app.storage.is_bookmarked(self.url),
            "secure": self.url.startswith("https://"),
            "internal": self.is_internal(),
        }

    # ---- WebView2 Lifecycle ----

    def ensure_created(
        self,
        visible: bool = True,
        newwin_args: Any = None,
        newwin_deferral: Any = None,
        wake_behind_snapshot: bool = False,
    ) -> None:
        if self._disposed:
            return
        if self.webview is not None:
            if visible:
                self.show()
            return
        if self._creating or self.app.webview_env is None:
            if newwin_args is not None:
                self._pending_newwin_args = newwin_args
                self._pending_deferral = newwin_deferral
            return

        self._creating = True
        self.is_discarded = False
        self.is_sleeping = False
        self._waking_behind_snapshot = bool(wake_behind_snapshot)
        self._pending_newwin_args = newwin_args
        self._pending_deferral = newwin_deferral

        wv = WebView2()
        wv.Dock = WinForms.DockStyle.Fill
        wv.Visible = visible
        bg = self.app.get_surface_color()
        wv.BackColor = bg
        wv.DefaultBackgroundColor = bg
        wv.CoreWebView2InitializationCompleted += self._on_init_completed
        wv.KeyDown += self._on_key_down
        wv.GotFocus += self._on_got_focus
        wv.ZoomFactorChanged += self._on_zoom_changed

        self.webview = wv
        self.app.content_panel.Controls.Add(wv)
        if visible:
            wv.BringToFront()
        else:
            # Force HWND creation while hidden behind freeze-snapshot so WebView2 initializes & navigates
            try:
                wv.CreateControl()
            except Exception:
                pass

        try:
            opts = self.app.webview_env.CreateCoreWebView2ControllerOptions()
            opts.IsInPrivateModeEnabled = bool(self.private)
            opts.DefaultBackgroundColor = bg
            wv.EnsureCoreWebView2Async(self.app.webview_env, opts)
        except Exception:
            logger.exception("ControllerOptions init failed; falling back to default environment")
            wv.EnsureCoreWebView2Async(self.app.webview_env)

    def _on_init_completed(self, sender: Any, args: Any) -> None:
        self._creating = False
        if self._disposed or self.webview is None:
            self._complete_newwin_deferral()
            return
        if not args.IsSuccess:
            logger.error("WebView2 init failed for tab %s: %s", self.id, args.InitializationException)
            self._complete_newwin_deferral()
            return

        core = self.webview.CoreWebView2
        self.core = core
        self._ready = True

        # Configure clean modern browser settings
        try:
            st = core.Settings
            st.IsStatusBarEnabled = False
            st.AreDefaultContextMenusEnabled = True
            st.AreDevToolsEnabled = True
            st.IsZoomControlEnabled = True
            st.IsPinchZoomEnabled = True
            st.IsSwipeNavigationEnabled = True
            st.IsGeneralAutofillEnabled = not self.private
            st.IsPasswordAutosaveEnabled = not self.private
        except Exception:
            logger.exception("Error applying CoreWebView2 settings")

        self.apply_color_scheme()
        self.sync_adblock_filter()

        # Re-apply persisted zoom: a fresh CoreWebView2 (after discard/wake)
        # defaults to 1.0, but the tab strip still shows the old zoom_factor.
        try:
            core.ZoomFactor = self.zoom_factor
        except Exception:
            pass

        # Wire all native Chromium browser events
        core.NavigationStarting += self._on_nav_starting
        core.NavigationCompleted += self._on_nav_completed
        core.SourceChanged += self._on_source_changed
        core.DocumentTitleChanged += self._on_title_changed
        core.HistoryChanged += self._on_history_changed
        core.FaviconChanged += self._on_favicon_changed
        core.IsDocumentPlayingAudioChanged += self._on_audio_changed
        core.IsMutedChanged += self._on_muted_changed
        core.ContainsFullScreenElementChanged += self._on_fullscreen_changed
        core.StatusBarTextChanged += self._on_status_text_changed
        core.NewWindowRequested += self._on_new_window_requested
        core.DownloadStarting += self._on_download_starting
        core.ProcessFailed += self._on_process_failed
        core.WebMessageReceived += self._on_web_message
        try:
            core.PermissionRequested += self._on_permission_requested
        except Exception:
            pass
        attach_context_menu(self)
        self._install_early_dom_hook()
        self.app.flush_pending_cookies(core)

        # Register browser process PID for real RAM monitoring
        try:
            self.app.register_webview_pid(int(core.BrowserProcessId))
        except Exception:
            pass
        # If this tab was created for a deferred window.open() popup, hand over CoreWebView2
        if self._pending_newwin_args is not None:
            try:
                self._pending_newwin_args.NewWindow = core
                self._pending_newwin_args.Handled = True
            except Exception:
                logger.exception("Failed assigning NewWindow")
            self._complete_newwin_deferral()
            return

        target = self._pending_url or self.url
        self._pending_url = None
        self.navigate(target)

    def _complete_newwin_deferral(self) -> None:
        if self._pending_deferral is not None:
            try:
                self._pending_deferral.Complete()
            except Exception:
                pass
        self._pending_deferral = None
        self._pending_newwin_args = None

    # ---- Theme & Adblock ----

    def apply_color_scheme(self) -> None:
        if self._disposed:
            return
        bg = self.app.get_surface_color()
        if self.webview is not None:
            try:
                self.webview.BackColor = bg
                self.webview.DefaultBackgroundColor = bg
            except Exception:
                pass
        if self.core is not None:
            try:
                dark = self.app.settings.get("color_mode", "dark") == "dark"
                scheme = (
                    WVCore.CoreWebView2PreferredColorScheme.Dark
                    if dark
                    else WVCore.CoreWebView2PreferredColorScheme.Light
                )
                self.core.Profile.PreferredColorScheme = scheme
            except Exception:
                pass
            if self.is_internal():
                self.notify_internal_theme()
            else:
                self.apply_external_scrollbar()
                self.apply_auto_dark()
    def notify_internal_theme(self) -> None:
        if self.core is None or not self.is_internal():
            return
        try:
            payload = {
                "type": "theme",
                "theme": self.app.settings.get("theme", "fluent"),
                "color_mode": self.app.settings.get("color_mode", "dark"),
                "ui_lang": self.app.settings.get("ui_lang", "ru"),
                "modsCss": self.app.mod_manager.get_active_chrome_css(),
            }
            self.core.PostWebMessageAsJson(json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass

    def _install_early_dom_hook(self) -> None:
        """Fire early DOMContentLoaded signal so auto-dark, site tint & YouTube diet apply before full load."""
        if self.core is None or self._disposed:
            return
        early_js = r"""
        (() => {
          try {
            if (!location.protocol.startsWith('http')) return;
            const notify = () => {
              try {
                if (window.chrome && window.chrome.webview) {
                  window.chrome.webview.postMessage({ __lumen: 'dom_ready', url: location.href });
                }
              } catch (_) {}
            };
            if (document.readyState === 'interactive' || document.readyState === 'complete') {
              notify();
            } else {
              document.addEventListener('DOMContentLoaded', notify, { once: true });
            }
          } catch (_) {}
        })();
        """
        try:
            self.core.AddScriptToExecuteOnDocumentCreatedAsync(early_js)
        except Exception:
            pass

    def _set_prepaint_dark_hint(self, enabled: bool) -> None:
        """Install/remove a document-start dark-surface guard so cached light sites (Gmail) never flash white."""
        if self.core is None or self._disposed:
            return
        if self._prepaint_dark_script_id:
            try:
                self.core.RemoveScriptToExecuteOnDocumentCreated(self._prepaint_dark_script_id)
            except Exception:
                pass
            self._prepaint_dark_script_id = None
        if not enabled:
            return
        prepaint_js = r"""
        (() => {
          try {
            if (!location.protocol.startsWith('http')) return;
            const STYLE_ID = 'lumen-autodark-style';
            if (!document.getElementById(STYLE_ID)) {
              const st = document.createElement('style');
              st.id = STYLE_ID;
              st.textContent = `
                html[data-lumen-autodark="1"] { filter: invert(0.91) hue-rotate(180deg) contrast(0.96) !important; background-color: #161618 !important; }
                html[data-lumen-autodark="1"] img, html[data-lumen-autodark="1"] video, html[data-lumen-autodark="1"] picture,
                html[data-lumen-autodark="1"] canvas, html[data-lumen-autodark="1"] iframe, html[data-lumen-autodark="1"] [style*="background-image"] { filter: invert(1) hue-rotate(180deg) !important; }
                html[data-lumen-autodark="1"] [style*="background-image"] img, html[data-lumen-autodark="1"] picture img { filter: none !important; }
              `;
              (document.head || document.documentElement).appendChild(st);
            }
            document.documentElement.setAttribute('data-lumen-autodark', '1');
          } catch (_) {}
        })();
        """
        try:
            task = self.core.AddScriptToExecuteOnDocumentCreatedAsync(prepaint_js)

            def _saved(t: Any) -> None:
                try:
                    if not self._disposed and not t.IsFaulted:
                        self._prepaint_dark_script_id = str(t.Result or "")
                except Exception:
                    pass

            task.ContinueWith(
                Action[Task[String]](_saved),
                TaskScheduler.FromCurrentSynchronizationContext(),
            )
        except Exception:
            pass

    def apply_youtube_ram_diet(self) -> None:
        if self.core is None or self._disposed or self.is_internal():
            return
        if not self.app.settings.get("youtube_ram_diet", True):
            return
        host = extract_host(self.url)
        if not (host == "youtube.com" or host.endswith(".youtube.com")):
            return
        try:
            self.core.ExecuteScriptAsync(YOUTUBE_RAM_DIET_JS)
        except Exception:
            pass

    def apply_page_mods(self) -> None:
        if self.core is None or self._disposed or self.is_internal():
            return
        matched = self.app.mod_manager.get_matching_page_mods(self.url)
        css_parts = [str(m.get("page_css") or "").strip() for m in matched if m.get("page_css")]
        combined_css = "\n".join(css_parts)
        js_inject = (
            "(() => { try {"
            " let el = document.getElementById('lumen-page-mods-style');"
            f" const css = {json.dumps(combined_css)};"
            " if (!css) { if (el) el.remove(); return; }"
            " if (!el) { el = document.createElement('style'); el.id = 'lumen-page-mods-style'; (document.head || document.documentElement).appendChild(el); }"
            " el.textContent = css;"
            "} catch(e) {} })();"
        )
        try:
            self.core.ExecuteScriptAsync(js_inject)
            for m in matched:
                pjs = str(m.get("page_js") or "").strip()
                if pjs:
                    self.core.ExecuteScriptAsync(f"(() => {{ try {{ {pjs} }} catch(e) {{}} }})();")
        except Exception:
            pass
    def apply_external_scrollbar(self) -> None:
        if self.core is None or self._disposed or self.is_internal():
            return
        theme = self.app.settings.get("theme", "fluent")
        dark = self.app.settings.get("color_mode", "dark") == "dark"
        if theme == "oneui":
            sz, track, thumb, hover, active = (
                "10px",
                "rgba(255,255,255,0.04)" if dark else "rgba(0,0,0,0.04)",
                "rgba(62,130,247,0.42)" if dark else "rgba(18,89,195,0.34)",
                "rgba(62,130,247,0.72)" if dark else "rgba(18,89,195,0.62)",
                "#3e82f7" if dark else "#1259c3",
            )
        elif theme == "macos":
            sz, track, thumb, hover, active = (
                "8px",
                "transparent",
                "rgba(140,140,150,0.34)",
                "rgba(140,140,150,0.56)",
                "rgba(140,140,150,0.72)",
            )
        else:
            sz, track, thumb, hover, active = (
                "9px",
                "rgba(128,128,128,0.04)",
                "rgba(140,140,145,0.36)" if dark else "rgba(90,90,95,0.32)",
                "rgba(170,170,175,0.56)" if dark else "rgba(70,70,75,0.52)",
                "#60cdff" if dark else "#0067c0",
            )
        css = (
            f"::-webkit-scrollbar{{width:{sz}!important;height:{sz}!important;}}"
            f"::-webkit-scrollbar-track{{background:{track}!important;border-radius:999px!important;}}"
            f"::-webkit-scrollbar-thumb{{background:{thumb}!important;border-radius:999px!important;border:2px solid transparent!important;background-clip:content-box!important;}}"
            f"::-webkit-scrollbar-thumb:hover{{background:{hover}!important;border:2px solid transparent!important;background-clip:content-box!important;}}"
            f"::-webkit-scrollbar-thumb:active{{background:{active}!important;border:2px solid transparent!important;background-clip:content-box!important;}}"
            f"::-webkit-scrollbar-corner{{background:transparent!important;}}"
        )
        js = (
            f"(() => {{ try {{ if (!location.protocol.startsWith('http')) return;"
            f"let el = document.getElementById('lumen-custom-scrollbar');"
            f"if (!el) {{ el = document.createElement('style'); el.id = 'lumen-custom-scrollbar'; (document.head || document.documentElement).appendChild(el); }}"
            f"el.textContent = {json.dumps(css)}; }} catch(e) {{}} }})();"
        )
        try:
            self.core.ExecuteScriptAsync(js)
        except Exception:
            pass

    def apply_auto_dark(self, resample_after: bool = True) -> None:
        if self.core is None or self._disposed or self.is_internal():
            return
        enabled = bool(self.app.settings.get("auto_dark_sites", True)) and self.app.settings.get("color_mode", "dark") == "dark"
        script = AUTO_DARK_JS.replace("__ENABLE__", "true" if enabled else "false")
        cur_url = self.url
        try:
            task = self.core.ExecuteScriptAsync(script)

            def _done(t: Any) -> None:
                if self._disposed or self.is_internal():
                    return
                try:
                    raw = json.loads(t.Result)
                    res = json.loads(raw) if isinstance(raw, str) else raw
                    if isinstance(res, dict) and self.app.settings.get("instant_cache_enabled", True) and not self.private:
                        self.app.page_cache.save_cached_theme(
                            cur_url,
                            needs_auto_dark=bool(res.get("darkened", False)),
                            base_theme=self.app.settings.get("theme", "fluent"),
                            color_mode=self.app.settings.get("color_mode", "dark"),
                        )
                except Exception:
                    pass
                if resample_after and self.app.active_tab is self:
                    self.sample_site_theme(schedule_spa_retry=False)

            task.ContinueWith(
                Action[Task[String]](_done),
                TaskScheduler.FromCurrentSynchronizationContext(),
            )
        except Exception:
            pass

    def sample_site_theme(self, schedule_spa_retry: bool = False) -> None:
        if self._disposed:
            return
        want_tint = bool(self.app.settings.get("adaptive_theme", True))
        want_font = bool(self.app.settings.get("adaptive_font", False))
        if self.is_internal() or (not want_tint and not want_font):
            if self.site_theme is not None:
                self.site_theme = None
                self.app.apply_active_site_theme()
            return
        if self.core is None:
            return

        base_theme = self.app.settings.get("theme", "fluent")
        color_mode = self.app.settings.get("color_mode", "dark")
        cur_url = self.url
        try:
            task = self.core.ExecuteScriptAsync(SITE_THEME_SAMPLER_JS)

            def _done(t: Any) -> None:
                if self._disposed or self.is_internal():
                    return
                try:
                    raw = json.loads(t.Result)
                    data = json.loads(raw) if isinstance(raw, str) else raw
                    if isinstance(data, dict) and isinstance(data.get("bg"), list) and len(data["bg"]) == 3:
                        if want_tint:
                            bg = tuple(int(x) for x in data["bg"])
                            acc_raw = data.get("accent")
                            acc = tuple(int(x) for x in acc_raw) if (isinstance(acc_raw, list) and len(acc_raw) == 3) else None
                            palette = compute_adaptive_palette(bg, acc, base_theme=base_theme)
                        else:
                            palette = {"isDark": color_mode == "dark", "chromeRgb": None, "vars": {}}

                        if want_font:
                            palette["fontFamily"] = str(data.get("fontFamily") or "").strip()
                            palette["fontLinks"] = list(data.get("fontLinks") or [])[:2]
                            palette["fontFaces"] = list(data.get("fontFaces") or [])[:4]
                        self.site_theme = palette
                        if self.app.settings.get("instant_cache_enabled", True) and not self.private:
                            self.app.page_cache.save_cached_theme(
                                cur_url,
                                site_theme=palette,
                                base_theme=base_theme,
                                color_mode=color_mode,
                            )
                        if self.app.active_tab is self:
                            self.app.apply_active_site_theme()
                except Exception:
                    pass

            task.ContinueWith(
                Action[Task[String]](_done),
                TaskScheduler.FromCurrentSynchronizationContext(),
            )
        except Exception:
            pass
        if schedule_spa_retry:
            self._spa_sample_gen += 1
            gen = self._spa_sample_gen
            import threading

            def _delayed() -> None:
                if not self._disposed and self._spa_sample_gen == gen and self.app.active_tab is self:
                    self.app.ui_invoke(lambda: self.sample_site_theme(schedule_spa_retry=False))

            threading.Timer(0.95, _delayed).start()

    def apply_sponsorblock(self) -> None:
        if self.core is None or self._disposed or self.is_internal():
            return
        if not self.app.settings.get("sponsorblock_enabled", True):
            try:
                self.core.ExecuteScriptAsync(build_sponsorblock_disable_js())
            except Exception:
                pass
            return
        vid = extract_youtube_video_id(self.url)
        if not vid:
            return
        proxy_url = None
        if (
            self.app.settings.get("proxy_enabled")
            and self.app.settings.get("proxy_host")
            and self.app.proxy_router.port > 0
            and not self.app.proxy_router.is_host_bypassed("sponsor.ajay.app")
        ):
            proxy_url = self.app.proxy_router.local_proxy_url

        cats = normalize_categories(self.app.settings.get("sponsorblock_categories"))
        show_bar = bool(self.app.settings.get("sponsorblock_show_bar", True))
        show_notice = bool(self.app.settings.get("sponsorblock_show_notice", True))
        mute_segs = bool(self.app.settings.get("sponsorblock_mute_segments", True))
        lang = str(self.app.settings.get("ui_lang", "ru") or "ru")

        import threading

        def _worker() -> None:
            segs = fetch_sponsorblock_segments(vid, local_proxy_url=proxy_url, categories=cats)

            def _inject() -> None:
                if self._disposed or self.core is None:
                    return
                if not self.app.settings.get("sponsorblock_enabled", True):
                    return
                if extract_youtube_video_id(self.url) != vid:
                    return
                try:
                    self.core.ExecuteScriptAsync(
                        build_sponsorblock_js(
                            vid,
                            segs,
                            show_bar=show_bar,
                            show_notice=show_notice,
                            mute_segments=mute_segs,
                            lang=lang,
                        )
                    )
                except Exception:
                    pass

            self.app.ui_invoke(_inject)

        threading.Thread(target=_worker, name="LumenSponsorBlock", daemon=True).start()

    def sync_adblock_filter(self) -> None:
        if self.core is None or self._disposed:
            return
        enabled = bool(self.app.settings.get("adblock_enabled", False)) or bool(self.app.settings.get("youtube_ram_diet", True))
        if enabled and not self._adblock_hooked:
            try:
                self.core.AddWebResourceRequestedFilter(
                    "*", WVCore.CoreWebView2WebResourceContext.All
                )
                self.core.WebResourceRequested += self._on_web_resource_requested
                self._adblock_hooked = True
            except Exception:
                logger.exception("Failed enabling resource filter")
        elif not enabled and self._adblock_hooked:
            try:
                self.core.WebResourceRequested -= self._on_web_resource_requested
                self.core.RemoveWebResourceRequestedFilter(
                    "*", WVCore.CoreWebView2WebResourceContext.All
                )
                self._adblock_hooked = False
            except Exception:
                pass

    def _on_web_resource_requested(self, sender: Any, args: Any) -> None:
        try:
            uri = str(args.Request.Uri)
            # Never block top-level document navigation
            if args.ResourceContext == WVCore.CoreWebView2WebResourceContext.Document:
                return
            block = False
            if self.app.settings.get("adblock_enabled", False) and is_blocked_tracker_url(uri):
                block = True
            elif self.app.settings.get("youtube_ram_diet", True) and is_youtube_bloat_url(uri):
                block = True
            if block:
                args.Response = self.app.webview_env.CreateWebResourceResponse(
                    None, 204, "No Content", ""
                )
        except Exception:
            pass
    # ---- Navigation & Controls ----

    def navigate(self, url: str) -> None:
        if self._disposed:
            return
        self.url = url or "lumen://newtab"
        if self.is_internal():
            self.title = self._default_title_for(self.url)
            self.favicon = ""
        if self.core is None:
            self._pending_url = self.url
            if self.webview is None and self.app.active_tab is self:
                self.ensure_created(visible=True)
            self.app.emit_state()
            return
        if self.is_sleeping:
            self.resume()
        phys = self._resolve_target_url(self.url)
        try:
            self.core.Navigate(phys)
        except Exception:
            logger.exception("Navigate failed for %s", phys)
        self.app.emit_state()

    def go_back(self) -> None:
        if self.core is not None and self.core.CanGoBack:
            self.core.GoBack()

    def go_forward(self) -> None:
        if self.core is not None and self.core.CanGoForward:
            self.core.GoForward()

    def reload(self, hard: bool = False) -> None:
        if self.is_discarded or self.webview is None:
            self.ensure_created(visible=(self.app.active_tab is self))
            return
        if self.core is None:
            return
        if self.is_sleeping:
            self.resume()
        if hard:
            try:
                self.core.ExecuteScriptAsync("location.reload(true);")
            except Exception:
                self.core.Reload()
        else:
            self.core.Reload()

    def stop(self) -> None:
        if self.core is not None:
            try:
                self.core.Stop()
            except Exception:
                pass

    def toggle_mute(self) -> None:
        if self.core is not None:
            try:
                self.core.IsMuted = not self.core.IsMuted
                self.is_muted = bool(self.core.IsMuted)
                self.app.emit_state()
            except Exception:
                pass

    def set_zoom(self, factor: float) -> None:
        factor = max(0.3, min(3.0, round(factor, 2)))
        self.zoom_factor = factor
        if self.webview is not None:
            try:
                self.webview.ZoomFactor = factor
            except Exception:
                pass
        self.app.emit_state()

    def zoom_in(self) -> None:
        self.set_zoom(self.zoom_factor + 0.1)

    def zoom_out(self) -> None:
        self.set_zoom(self.zoom_factor - 0.1)

    def zoom_reset(self) -> None:
        self.set_zoom(1.0)

    def open_devtools(self) -> None:
        if self.core is not None:
            try:
                self.core.OpenDevToolsWindow()
            except Exception:
                pass

    def print_page(self) -> None:
        if self.core is not None:
            try:
                self.core.ShowPrintUI()
            except Exception:
                try:
                    self.core.ExecuteScriptAsync("window.print();")
                except Exception:
                    pass

    def find_in_page(self, query: str, backwards: bool = False, callback: Any = None) -> None:
        if self.core is None:
            if callback:
                callback({"count": 0})
            return
        if not query:
            try:
                self.core.ExecuteScriptAsync("window.getSelection && window.getSelection().removeAllRanges();")
            except Exception:
                pass
            if callback:
                callback({"count": 0})
            return

        q_json = json.dumps(query)
        back_js = "true" if backwards else "false"
        script = f"""
        (() => {{
            const q = {q_json};
            const found = window.find(q, false, {back_js}, true, false, false, false);
            let count = 0;
            try {{
                const ql = q.toLowerCase();
                const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
                let node;
                while ((node = walker.nextNode())) {{
                    const parent = node.parentElement;
                    if (!parent) continue;
                    const tag = parent.tagName;
                    if (tag === 'SCRIPT' || tag === 'STYLE' || tag === 'NOSCRIPT') continue;
                    const t = (node.nodeValue || '').toLowerCase();
                    let pos = 0;
                    while ((pos = t.indexOf(ql, pos)) !== -1) {{
                        count++;
                        pos += ql.length;
                        if (count >= 999) break;
                    }}
                    if (count >= 999) break;
                }}
            }} catch(e) {{}}
            return JSON.stringify({{ found, count }});
        }})()
        """
        try:
            task = self.core.ExecuteScriptAsync(script)
            if callback:
                def _done(t: Any) -> None:
                    res = {"found": False, "count": 0}
                    try:
                        raw = json.loads(t.Result)
                        res = json.loads(raw) if isinstance(raw, str) else raw
                    except Exception:
                        pass
                    callback(res)
                task.ContinueWith(
                    Action[Task[String]](_done),
                    TaskScheduler.FromCurrentSynchronizationContext(),
                )
        except Exception:
            if callback:
                callback({"found": False, "count": 0})

    # ---- Visibility & Low-RAM Memory Management ----

    def show(self) -> None:
        self.last_active_at = time.time()
        self._waking_behind_snapshot = False
        if self.webview is None:
            self.ensure_created(visible=True)
            return
        self.webview.Visible = True
        self.webview.BringToFront()
        if self.core is not None:
            try:
                if self.is_sleeping or self.core.IsSuspended:
                    self.resume()
                else:
                    self.core.MemoryUsageTargetLevel = WVCore.CoreWebView2MemoryUsageTargetLevel.Normal
            except Exception:
                pass
            if self.is_internal():
                self.notify_internal_theme()

    def hide(self) -> None:
        self._waking_behind_snapshot = False
        if self.webview is not None:
            self.webview.Visible = False
        if self.core is not None and not self.is_playing_audio and not self.has_loaded_video:
            try:
                self.core.MemoryUsageTargetLevel = WVCore.CoreWebView2MemoryUsageTargetLevel.Low
            except Exception:
                pass

    def suspend(self) -> bool:
        """Freeze inactive Chromium renderer via TrySuspendAsync to slash RAM usage."""
        if self._disposed or self.core is None or self.webview is None:
            return False
        if self.app.active_tab is self or self.webview.Visible:
            return False
        if self.is_playing_audio or self.is_sleeping:
            return False
        protected, _ = evaluate_tab_protection(
            self,
            self.app.settings,
            is_active=(self.app.active_tab is self),
            allow_pinned=True,
            allow_video_discard=False,
        )
        if protected:
            return False
        try:
            self.core.MemoryUsageTargetLevel = WVCore.CoreWebView2MemoryUsageTargetLevel.Low
            task = self.core.TrySuspendAsync()

            def _after(t: Any) -> None:
                try:
                    if not self._disposed and bool(t.Result):
                        self.is_sleeping = True
                        self.app.emit_state()
                except Exception:
                    pass

            task.ContinueWith(
                Action[Task[Boolean]](_after),
                TaskScheduler.FromCurrentSynchronizationContext(),
            )
            return True
        except Exception:
            logger.debug("TrySuspendAsync failed for tab %s", self.id)
            return False

    def resume(self) -> None:
        if self.core is None or self._disposed:
            return
        try:
            self.core.Resume()
            self.core.MemoryUsageTargetLevel = WVCore.CoreWebView2MemoryUsageTargetLevel.Normal
            self.is_sleeping = False
        except Exception:
            pass

    def discard(self, allow_pinned: bool = False, allow_video: bool = False) -> bool:
        """Completely dispose the WebView2 instance of an idle background tab (0 MB renderer RAM)."""
        if self._disposed:
            return False
        protected, _ = evaluate_tab_protection(
            self,
            self.app.settings,
            is_active=(self.app.active_tab is self),
            allow_pinned=allow_pinned,
            allow_video_discard=allow_video,
        )
        if protected:
            return False
        if self.webview is None:
            self.is_discarded = True
            return False
        try:
            wv = self.webview
            self.webview = None
            self.core = None
            self._ready = False
            self._adblock_hooked = False
            self._waking_behind_snapshot = False
            self.is_sleeping = False
            self.has_loaded_video = False
            self.is_video_playing = False
            self.is_discarded = True
            self.app.content_panel.Controls.Remove(wv)
            wv.Dispose()
            self.app.emit_state()
            return True
        except Exception:
            logger.exception("Failed discarding tab %s", self.id)
            return False

    def dispose(self) -> None:
        self._disposed = True
        self._complete_newwin_deferral()
        if self.webview is not None:
            try:
                wv = self.webview
                self.webview = None
                self.core = None
                if wv.Parent is not None:
                    wv.Parent.Controls.Remove(wv)
                wv.Dispose()
            except Exception:
                pass

    # ---- WebView2 Event Handlers ----

    def _on_key_down(self, sender: Any, e: Any) -> None:
        if self.app.handle_winforms_keydown(e):
            e.Handled = True
            e.SuppressKeyPress = True

    def _on_got_focus(self, sender: Any, e: Any) -> None:
        self.app.dismiss_overlay(keep_find=True)

    def _on_zoom_changed(self, sender: Any, e: Any) -> None:
        if self.webview is not None:
            try:
                self.zoom_factor = round(float(self.webview.ZoomFactor), 2)
                self.app.emit_state()
            except Exception:
                pass

    def _on_nav_starting(self, sender: Any, args: Any) -> None:
        self.is_loading = True
        self._silent_loading = False
        self.has_loaded_video = False
        self.is_video_playing = False
        uri = str(args.Uri or "")
        if uri:
            self.url = self._map_physical_to_logical(uri)
        if self.is_internal():
            self.site_theme = None
            self._set_prepaint_dark_hint(False)
            if self.app.active_tab is self:
                self.app.apply_active_site_theme()
        elif self.app.settings.get("instant_cache_enabled", True):
            # 0ms instant theme & pre-paint auto-dark from compressed disk cache!
            base_theme = self.app.settings.get("theme", "fluent")
            color_mode = self.app.settings.get("color_mode", "dark")
            cached = self.app.page_cache.get_cached_theme(self.url, base_theme=base_theme, color_mode=color_mode)
            if cached:
                if self.app.settings.get("adaptive_theme", True) and isinstance(cached.get("site_theme"), dict):
                    self.site_theme = cached["site_theme"]
                    if self.app.active_tab is self:
                        self.app.apply_active_site_theme()
                want_dark = bool(self.app.settings.get("auto_dark_sites", True)) and color_mode == "dark"
                self._set_prepaint_dark_hint(want_dark and bool(cached.get("needs_auto_dark", False)))
            else:
                self._set_prepaint_dark_hint(False)
            # Seamless zero-spinner navigation if URL has a fresh compressed snapshot on disk
            if not self.private and self.app.page_cache.has_fresh_snapshot(self.url):
                self._silent_loading = True
        self.app.emit_state()

    def _on_nav_completed(self, sender: Any, args: Any) -> None:
        self.is_loading = False
        self._silent_loading = False
        if self.core is not None:
            try:
                self.can_go_back = bool(self.core.CanGoBack)
                self.can_go_forward = bool(self.core.CanGoForward)
                src = str(self.core.Source or "")
                if src:
                    self.url = self._map_physical_to_logical(src)
                if not self.private and not self.is_internal() and args.IsSuccess:
                    self.app.storage.add_history(self.url, self.title, self.favicon)
                    if self.app.settings.get("instant_cache_enabled", True):
                        self.app.page_cache.save_snapshot(self.url, self.title)
                if self.is_internal():
                    self.site_theme = None
                    self.notify_internal_theme()
                    if self.app.active_tab is self:
                        self.app.apply_active_site_theme()
                else:
                    self.apply_external_scrollbar()
                    self.apply_auto_dark(resample_after=True)
                    self.sample_site_theme(schedule_spa_retry=True)
                    self.apply_youtube_ram_diet()
                    self.apply_page_mods()
                    self.apply_sponsorblock()
                    maybe_auto_translate_tab(self)
                    self._install_page_assistants()
                    self._maybe_restore_crash_state()
                    self._schedule_post_load_snapshot()
            except Exception:
                pass
        if self._waking_behind_snapshot:
            self._waking_behind_snapshot = False
            self.app.snapshot_presenter.reveal_live_tab(self.id)
        self.app.emit_state()

    def _schedule_post_load_snapshot(self) -> None:
        if self._disposed or self.private or self.is_internal():
            return
        if not bool(self.app.settings.get("tab_freeze_snapshot", True)):
            return
        import threading

        self._snapshot_gen += 1
        gen = self._snapshot_gen

        def _fire() -> None:
            if self._disposed or gen != self._snapshot_gen:
                return
            self.app.ui_invoke(
                lambda: (
                    self.app.memory_control.schedule_tab_snapshot(self)
                    if (not self._disposed and self.app.active_tab is self)
                    else None
                )
            )

        threading.Timer(1.05, _fire).start()

    def _install_page_assistants(self) -> None:
        if self.core is None or self._disposed or self.is_internal():
            return
        try:
            self.core.ExecuteScriptAsync(CRASH_STATE_TRACKER_JS)
        except Exception:
            pass
        try:
            self.core.ExecuteScriptAsync(MEDIA_GUARD_JS)
        except Exception:
            pass
        if not self.private and self.app.settings.get("passwords_enabled", True):
            try:
                self.core.ExecuteScriptAsync(PASSWORD_AUTOFILL_JS)
                self.push_saved_passwords()
            except Exception:
                pass

    def push_saved_passwords(self) -> None:
        if self.core is None or self._disposed or self.is_internal() or self.private:
            return
        try:
            creds = self.app.password_manager.get_for_url(self.url)
            self.core.ExecuteScriptAsync(build_autofill_push_js(creds))
        except Exception:
            pass

    def _maybe_restore_crash_state(self) -> None:
        if self.core is None or self._disposed:
            return
        snap = self.app.crash_recovery.consume_pending_restore(self.id, self.url)
        if not snap:
            return
        try:
            self.core.ExecuteScriptAsync(build_restore_state_js(snap))
            self.app.show_page_toast("Вкладка восстановлена после сбоя (позиция и формы сохранены)", duration_ms=4200)
        except Exception:
            pass
    def _on_source_changed(self, sender: Any, args: Any) -> None:
        if self.core is not None:
            try:
                src = str(self.core.Source or "")
                if src:
                    self.url = self._map_physical_to_logical(src)
                if not self.is_internal():
                    self.sample_site_theme(schedule_spa_retry=True)
                    self.apply_sponsorblock()
                else:
                    self.site_theme = None
                    if self.app.active_tab is self:
                        self.app.apply_active_site_theme()
            except Exception:
                pass
        self.app.emit_state()
    def _on_title_changed(self, sender: Any, args: Any) -> None:
        if self.core is not None:
            try:
                t = str(self.core.DocumentTitle or "").strip()
                if t:
                    self.title = t
                    if not self.private and not self.is_internal():
                        self.app.storage.add_history(self.url, self.title, self.favicon)
            except Exception:
                pass
        self.app.emit_state()

    def _on_history_changed(self, sender: Any, args: Any) -> None:
        if self.core is not None:
            try:
                self.can_go_back = bool(self.core.CanGoBack)
                self.can_go_forward = bool(self.core.CanGoForward)
            except Exception:
                pass
        self.app.emit_state()

    def _on_favicon_changed(self, sender: Any, args: Any) -> None:
        if self.core is not None and not self.is_internal():
            try:
                fav = str(self.core.FaviconUri or "")
                if fav:
                    self.favicon = fav
                    if not self.private:
                        self.app.storage.add_history(self.url, self.title, self.favicon)
            except Exception:
                pass
        self.app.emit_state()

    def _on_audio_changed(self, sender: Any, args: Any) -> None:
        if self.core is not None:
            try:
                self.is_playing_audio = bool(self.core.IsDocumentPlayingAudio)
            except Exception:
                pass
        self.app.emit_state()

    def _on_muted_changed(self, sender: Any, args: Any) -> None:
        if self.core is not None:
            try:
                self.is_muted = bool(self.core.IsMuted)
            except Exception:
                pass
        self.app.emit_state()

    def _on_fullscreen_changed(self, sender: Any, args: Any) -> None:
        if self.core is not None and self.app.active_tab is self:
            try:
                fs = bool(self.core.ContainsFullScreenElement)
                self.app.set_html_fullscreen(fs)
            except Exception:
                pass

    def _on_status_text_changed(self, sender: Any, args: Any) -> None:
        if self.core is not None and self.app.active_tab is self:
            try:
                text = str(self.core.StatusBarText or "")
                self.app.update_status_bar_text(text)
            except Exception:
                pass

    def _on_new_window_requested(self, sender: Any, args: Any) -> None:
        try:
            uri = str(args.Uri or "")
            # If script opened a popup / OAuth flow with window.opener, keep opener via deferral
            if not uri or uri == "about:blank" or (hasattr(args, "Name") and str(args.Name or "")):
                deferral = args.GetDeferral()
                self.app.create_tab(
                    url=uri or "about:blank",
                    activate=True,
                    private=self.private,
                    newwin_args=args,
                    newwin_deferral=deferral,
                )
            else:
                args.Handled = True
                self.app.create_tab(url=uri, activate=True, private=self.private)
        except Exception:
            logger.exception("NewWindowRequested error")

    def _on_download_starting(self, sender: Any, args: Any) -> None:
        try:
            op = args.DownloadOperation
            orig_path = str(args.ResultFilePath or "")
            filename = os.path.basename(orig_path) or "download"
            dl_dir = self.app.settings.get("download_dir") or ""
            if dl_dir and os.path.isdir(dl_dir):
                target = os.path.join(dl_dir, filename)
                # Avoid silent overwrite
                base, ext = os.path.splitext(filename)
                idx = 1
                while os.path.exists(target):
                    target = os.path.join(dl_dir, f"{base} ({idx}){ext}")
                    idx += 1
                args.ResultFilePath = target
                filename = os.path.basename(target)
                orig_path = target

            # Suppress Edge's built-in popup so our custom UI handles it cleanly
            args.Handled = True
            self.app.register_download(op, filename, orig_path)
        except Exception:
            logger.exception("DownloadStarting error")

    def _on_web_message(self, sender: Any, args: Any) -> None:
        if self._disposed:
            return
        try:
            msg = json.loads(args.WebMessageAsJson)
        except Exception:
            return
        if not isinstance(msg, dict):
            return
        if msg.get("__lumen") == "dom_ready":
            if not self.is_internal():
                self.apply_external_scrollbar()
                self.apply_auto_dark(resample_after=True)
                self.sample_site_theme(schedule_spa_retry=False)
                self.apply_youtube_ram_diet()
                self.apply_page_mods()
                try:
                    if self.core is not None:
                        self.core.ExecuteScriptAsync(MEDIA_GUARD_JS)
                except Exception:
                    pass
            if self._waking_behind_snapshot:
                import threading

                def _swap() -> None:
                    if not self._disposed and self._waking_behind_snapshot:
                        self._waking_behind_snapshot = False
                        self.app.snapshot_presenter.reveal_live_tab(self.id)

                threading.Timer(0.12, lambda: self.app.ui_invoke(_swap)).start()
            return
        if msg.get("__lumen") == "media_state":
            has_vid = bool(msg.get("hasLoadedVideo", False))
            playing = bool(msg.get("isVideoPlaying", False))
            if has_vid != self.has_loaded_video or playing != self.is_video_playing:
                self.has_loaded_video = has_vid
                self.is_video_playing = playing
                self.app.emit_state()
            return
        if msg.get("__lumen") == "snapshot_hint":
            if self.app.active_tab is self and not self.private and not self.is_internal():
                self.app.memory_control.schedule_tab_snapshot(self)
            return
        if msg.get("__lumen") == "sponsorblock_skip":
            try:
                saved_s = max(0.0, float(msg.get("savedSec") or 0.0))
                cur_skips = int(self.app.settings.get("sponsorblock_skips_count", 0) or 0) + 1
                cur_secs = round(float(self.app.settings.get("sponsorblock_seconds_saved", 0) or 0.0) + saved_s, 1)
                self.app.settings = self.app.storage.update_settings(
                    {
                        "sponsorblock_skips_count": cur_skips,
                        "sponsorblock_seconds_saved": cur_secs,
                    }
                )
            except Exception:
                pass
            return
        if msg.get("__lumen") == "translate":
            cmd = str(msg.get("cmd") or "")
            if cmd == "restore":
                restore_tab_original(self)
            elif cmd == "blacklist_and_restore":
                host = extract_host(self.url)
                if host:
                    cur_bl = str(self.app.settings.get("translate_blacklist") or "")
                    new_bl = add_host_to_translate_blacklist(cur_bl, host)
                    self.app.apply_updated_settings(self.app.storage.update_settings({"translate_blacklist": new_bl}))
                    self.app.show_page_toast(f"{host} добавлен в исключения переводчика")
                restore_tab_original(self)
            return
        if msg.get("__lumen") == "page_state":
            if not self.private and not self.is_internal():
                self.app.crash_recovery.update_state(
                    self.id,
                    str(msg.get("url") or self.url),
                    int(msg.get("scrollX") or 0),
                    int(msg.get("scrollY") or 0),
                    msg.get("forms") if isinstance(msg.get("forms"), list) else [],
                )
            return
        if msg.get("__lumen") == "password_generate":
            if self.core is not None:
                pw = generate_password(18)
                try:
                    self.core.ExecuteScriptAsync(
                        f"if (window.__lumenFillGeneratedPassword) window.__lumenFillGeneratedPassword({json.dumps(pw)});"
                    )
                    self.app.show_page_toast("Сгенерирован надёжный пароль")
                except Exception:
                    pass
            return
        if msg.get("__lumen") == "password_capture":
            if self.private or not self.app.settings.get("passwords_enabled", True):
                return
            # Attribute the credential to the frame that ACTUALLY sent the message
            # (args.Uri), never to a page-supplied origin/url field: a cross-origin
            # iframe must not be able to save/offer credentials under another origin.
            origin = str(args.Uri or self.url or "")
            username = str(msg.get("username") or "").strip()
            password = str(msg.get("password") or "")
            title = str(msg.get("title") or self.title or "")
            if not password or len(password) < 2:
                return
            if self.app.password_manager.is_never_saved(origin):
                return
            if self.app.password_manager.has_exact_credential(origin, username, password):
                return
            self.app.show_overlay(
                "password_save",
                data={
                    "origin": origin,
                    "host": extract_host(origin),
                    "username": username,
                    "password": password,
                    "title": title,
                },
            )
            return

    def _on_permission_requested(self, sender: Any, args: Any) -> None:
        try:
            uri = str(args.Uri or self.url or "")
            kind = normalize_permission_kind(args.PermissionKind)
            decision = self.app.permissions_manager.get_decision(uri, kind)
            if decision == "allow":
                args.State = WVCore.CoreWebView2PermissionState.Allow
            elif decision == "deny":
                args.State = WVCore.CoreWebView2PermissionState.Deny
        except Exception:
            logger.debug("PermissionRequested handler failed", exc_info=True)

    def _on_process_failed(self, sender: Any, args: Any) -> None:
        kind_str = str(getattr(args, "ProcessFailedKind", "RenderProcessExited"))
        logger.warning("WebView2 process failed (%s) on tab %s; recovering", kind_str, self.id)
        plan = self.app.crash_recovery.record_crash_and_prepare_restore(self.id, self.url)
        target_url = str(plan.get("url") or self.url or "lumen://newtab")

        if not plan.get("can_auto_recover", True):
            try:
                if self.core is not None:
                    self.core.NavigateToString(build_crash_fallback_html(target_url, kind_str))
            except Exception:
                pass
            return

        # For full browser-process crash, recreate the WebView2 control cleanly
        if "browserprocessexited" in kind_str.lower():
            try:
                if self.webview is not None:
                    self.app.content_panel.Controls.Remove(self.webview)
                    self.webview.Dispose()
            except Exception:
                pass
            self.webview = None
            self.core = None
            self._ready = False
            self.url = target_url
            self.ensure_created(visible=(self.app.active_tab is self))
            return

        try:
            if self.core is not None:
                self.core.Reload()
        except Exception:
            try:
                self.navigate(target_url)
            except Exception:
                pass