"""Custom themed WebView2 page context menu with instant media JPEG save & built-in translation."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

import System.Windows.Forms as WinForms
from System import Action, String
from System.Drawing import Point
from System.Threading.Tasks import Task, TaskScheduler
import Microsoft.Web.WebView2.Core as WVCore

from .media_save import save_media_at_point
from .proxy import extract_host
from .storage import normalize_input_to_url
from .translator import (
    add_host_to_translate_blacklist,
    is_translate_blocked,
    remove_host_from_translate_blacklist,
    restore_tab_original,
    translate_selection_and_toast,
    translate_tab_page,
)

if TYPE_CHECKING:
    from .app import BrowserApp
    from .tab import BrowserTab

logger = logging.getLogger("lumen.context_menu")

CONTEXT_MENU_PROBE_JS = r"""
(() => {
  if (window.__lumenCtxInstalled) return;
  window.__lumenCtxInstalled = true;

  const extractBgUrl = (el) => {
    let cur = el;
    for (let i = 0; i < 4 && cur && cur.nodeType === 1; i++) {
      const bg = getComputedStyle(cur).backgroundImage || '';
      const m = bg.match(/url\(["']?(.*?)["']?\)/i);
      if (m && m[1] && !m[1].startsWith('none')) return m[1];
      cur = cur.parentElement;
    }
    return '';
  };

  const hitBox = (el, x, y) => {
    const r = el.getBoundingClientRect();
    return r.width > 8 && r.height > 8 && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
  };

  window.addEventListener('contextmenu', (e) => {
    try {
      const x = e.clientX;
      const y = e.clientY;
      const stack = document.elementsFromPoint ? document.elementsFromPoint(x, y) : [];
      let mediaKind = '';
      let mediaSrc = '';
      let isPaused = false;

      for (const el of stack) {
        if (!el) continue;
        const tag = (el.tagName || '').toUpperCase();
        if (tag === 'VIDEO') {
          mediaKind = 'video';
          mediaSrc = el.currentSrc || el.src || '';
          isPaused = !!el.paused;
          break;
        }
        if (tag === 'CANVAS') {
          mediaKind = 'canvas';
          break;
        }
        if (tag === 'IMG') {
          mediaKind = 'image';
          mediaSrc = el.currentSrc || el.src || '';
          break;
        }
        if (tag === 'SVG') {
          mediaKind = 'svg';
          break;
        }
      }

      if (!mediaKind) {
        for (const v of document.querySelectorAll('video')) {
          if (hitBox(v, x, y)) {
            mediaKind = 'video';
            mediaSrc = v.currentSrc || v.src || '';
            isPaused = !!v.paused;
            break;
          }
        }
      }
      if (!mediaKind) {
        for (const im of document.querySelectorAll('img')) {
          if (hitBox(im, x, y)) {
            mediaKind = 'image';
            mediaSrc = im.currentSrc || im.src || '';
            break;
          }
        }
      }
      if (!mediaKind) {
        for (const el of stack) {
          const bg = extractBgUrl(el);
          if (bg) {
            mediaKind = 'image';
            mediaSrc = bg;
            break;
          }
        }
      }

      window.__lumenLastCtx = {
        x,
        y,
        ts: Date.now(),
        mediaKind,
        mediaSrc,
        isPaused,
        translated: !!(window.__lumenTrans && window.__lumenTrans.translated),
        docLang: (document.documentElement.getAttribute('lang') || '').toLowerCase(),
      };
    } catch (err) {}
  }, true);
})();
"""


def attach_context_menu(tab: "BrowserTab") -> None:
    """Attach custom ContextMenuRequested + DOM media probe to a tab's CoreWebView2."""
    if tab.core is None or tab._disposed:
        return
    try:
        tab.core.AddScriptToExecuteOnDocumentCreatedAsync(CONTEXT_MENU_PROBE_JS)
    except Exception:
        logger.debug("AddScriptToExecuteOnDocumentCreatedAsync failed", exc_info=True)
    try:
        tab.core.ContextMenuRequested += lambda sender, args: handle_context_menu_requested(tab, args)
    except Exception:
        logger.exception("Failed attaching ContextMenuRequested")


def _target_kind_name(kind_val: Any) -> str:
    s = str(kind_val or "").lower()
    if "video" in s:
        return "video"
    if "image" in s:
        return "image"
    if "audio" in s:
        return "audio"
    if "selectedtext" in s or "selected" in s:
        return "selected_text"
    return "page"


def handle_context_menu_requested(tab: "BrowserTab", args: Any) -> None:
    """Suppress native WebView2 context menu and show Lumen's custom themed overlay menu."""
    if tab._disposed or tab.webview is None or tab.core is None:
        return
    try:
        args.Handled = True
    except Exception:
        return

    app = tab.app
    target = args.ContextMenuTarget
    kind = _target_kind_name(getattr(target, "Kind", "Page"))
    has_link = bool(getattr(target, "HasLinkUri", False))
    link_uri = str(getattr(target, "LinkUri", "") or "") if has_link else ""
    has_src = bool(getattr(target, "HasSourceUri", False))
    source_uri = str(getattr(target, "SourceUri", "") or "") if has_src else ""
    has_sel = bool(getattr(target, "HasSelection", False))
    sel_text = str(getattr(target, "SelectionText", "") or "") if has_sel else ""
    is_editable = bool(getattr(target, "IsEditable", False))
    page_uri = str(getattr(target, "PageUri", "") or tab.url or "")

    loc = args.Location
    loc_x = int(getattr(loc, "X", 0) or 0)
    loc_y = int(getattr(loc, "Y", 0) or 0)
    try:
        screen_pt = tab.webview.PointToScreen(Point(loc_x, loc_y))
        sx, sy = int(screen_pt.X), int(screen_pt.Y)
    except Exception:
        sx, sy = loc_x, loc_y

    host = "" if tab.is_internal() else extract_host(tab.url or page_uri)
    tr_blacklist = str(app.settings.get("translate_blacklist") or "")
    tr_blocked = is_translate_blocked(tab.url or page_uri, tr_blacklist) if host else False
    target_lang = str(app.settings.get("translate_target_lang") or "ru")

    def _open_menu(probe: dict[str, Any] | None) -> None:
        if tab._disposed:
            return
        p = probe if isinstance(probe, dict) else {}
        media_kind = str(p.get("mediaKind") or "")
        if not media_kind and kind in ("image", "video"):
            media_kind = kind
        media_src = str(p.get("mediaSrc") or source_uri or "")
        if not source_uri and media_src:
            pass
        client_x = p.get("x")
        client_y = p.get("y")
        if client_x is None:
            scale = max(1.0, app._dpi_scale() * float(tab.zoom_factor or 1.0))
            client_x = round(loc_x / scale, 1)
            client_y = round(loc_y / scale, 1)

        data = {
            "tabId": tab.id,
            "internal": tab.is_internal(),
            "canGoBack": bool(tab.can_go_back),
            "canGoForward": bool(tab.can_go_forward),
            "url": tab.url,
            "host": host,
            "kind": kind,
            "hasLink": has_link and bool(link_uri),
            "linkUri": link_uri,
            "hasSelection": has_sel and bool(sel_text.strip()),
            "selectionText": sel_text.strip()[:280],
            "isEditable": is_editable,
            "hasMedia": media_kind in ("image", "video", "canvas", "svg") or kind in ("image", "video"),
            "mediaKind": media_kind or ("video" if kind == "video" else "image" if kind == "image" else ""),
            "mediaSrc": media_src,
            "isPaused": bool(p.get("isPaused", False)),
            "clientX": client_x,
            "clientY": client_y,
            "translated": bool(p.get("translated", False)),
            "translateBlocked": tr_blocked,
            "targetLang": target_lang,
        }
        app.show_overlay("page_context", data=data, anchor={"screen_x": sx, "screen_y": sy})

    try:
        deferral = args.GetDeferral()
    except Exception:
        deferral = None

    try:
        probe_js = (
            "JSON.stringify((() => {"
            "const c = window.__lumenLastCtx;"
            "const tr = !!(window.__lumenTrans && window.__lumenTrans.translated);"
            "if (c && (Date.now() - c.ts) < 2000) return { ...c, translated: tr };"
            "return { translated: tr };"
            "})())"
        )
        task = tab.core.ExecuteScriptAsync(probe_js)

        def _done(t: Any) -> None:
            probe = None
            try:
                raw = json.loads(t.Result)
                probe = json.loads(raw) if isinstance(raw, str) else raw
            except Exception:
                probe = None
            finally:
                if deferral is not None:
                    try:
                        deferral.Complete()
                    except Exception:
                        pass
            _open_menu(probe)

        task.ContinueWith(
            Action[Task[String]](_done),
            TaskScheduler.FromCurrentSynchronizationContext(),
        )
    except Exception:
        if deferral is not None:
            try:
                deferral.Complete()
            except Exception:
                pass
        _open_menu(None)


def execute_page_context_cmd(app: "BrowserApp", cmd: str, msg: dict[str, Any]) -> None:
    """Execute an action triggered from the custom page context menu."""
    app.dismiss_overlay()
    t = app.active_tab
    if t is None:
        return

    if cmd == "back":
        t.go_back()
    elif cmd == "forward":
        t.go_forward()
    elif cmd == "reload":
        t.reload(hard=bool(msg.get("hard")))
    elif cmd == "open_link_tab":
        uri = str(msg.get("linkUri") or "").strip()
        if uri:
            app.create_tab(uri, activate=True, private=t.private)
    elif cmd == "copy_link":
        uri = str(msg.get("linkUri") or "").strip()
        if uri:
            _set_clipboard(uri)
            app.show_page_toast("Ссылка скопирована")
    elif cmd == "copy_text":
        txt = str(msg.get("selectionText") or "")
        if txt:
            _set_clipboard(txt)
        elif t.core is not None:
            t.core.ExecuteScriptAsync("document.execCommand('copy');")
    elif cmd == "cut":
        if t.core is not None:
            t.core.ExecuteScriptAsync("document.execCommand('cut');")
    elif cmd == "paste":
        try:
            clip = WinForms.Clipboard.GetText() if WinForms.Clipboard.ContainsText() else ""
        except Exception:
            clip = ""
        if clip and t.core is not None:
            js = f"""
            (() => {{
              const el = document.activeElement;
              const text = {json.dumps(clip)};
              if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA')) {{
                const s = el.selectionStart ?? el.value.length;
                const e = el.selectionEnd ?? el.value.length;
                el.setRangeText(text, s, e, 'end');
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
              }} else {{
                document.execCommand('insertText', false, text);
              }}
            }})()
            """
            t.core.ExecuteScriptAsync(js)
    elif cmd == "select_all":
        if t.core is not None:
            t.core.ExecuteScriptAsync("document.execCommand('selectAll');")
    elif cmd == "search_selection":
        txt = str(msg.get("selectionText") or "").strip()
        if txt:
            url = normalize_input_to_url(txt, app.settings.get("search_engine", "google"))
            app.create_tab(url, activate=True, private=t.private)
    elif cmd == "translate_selection":
        txt = str(msg.get("selectionText") or "").strip()
        if txt:
            translate_selection_and_toast(t, txt)
    elif cmd == "save_media_jpg":
        cx = msg.get("clientX")
        cy = msg.get("clientY")
        src = str(msg.get("mediaSrc") or "")
        mkind = str(msg.get("mediaKind") or "image")
        save_media_at_point(
            t,
            client_x=float(cx) if cx is not None else None,
            client_y=float(cy) if cy is not None else None,
            source_uri=src,
            media_kind=mkind,
        )
    elif cmd == "open_media_tab":
        src = str(msg.get("mediaSrc") or "").strip()
        if src and src.startswith(("http://", "https://", "data:")):
            app.create_tab(src, activate=True, private=t.private)
    elif cmd == "copy_media_url":
        src = str(msg.get("mediaSrc") or "").strip()
        if src:
            _set_clipboard(src)
            app.show_page_toast("Адрес скопирован")
    elif cmd == "pip_video":
        if t.core is not None:
            from .tools_features import PIP_TOGGLE_JS
            t.core.ExecuteScriptAsync(PIP_TOGGLE_JS)
    elif cmd == "translate_page":
        translate_tab_page(t)
    elif cmd == "translate_restore":
        restore_tab_original(t)
    elif cmd == "translate_toggle_blacklist":
        host = extract_host(t.url)
        if host:
            cur_bl = str(app.settings.get("translate_blacklist") or "")
            if is_translate_blocked(host, cur_bl):
                new_bl = remove_host_from_translate_blacklist(cur_bl, host)
                app.apply_updated_settings(app.storage.update_settings({"translate_blacklist": new_bl}))
                app.show_page_toast(f"Перевод для {host} снова разрешён")
            else:
                new_bl = add_host_to_translate_blacklist(cur_bl, host)
                app.apply_updated_settings(app.storage.update_settings({"translate_blacklist": new_bl}))
                restore_tab_original(t)
                app.show_page_toast(f"{host} добавлен в исключения переводчика")
    elif cmd == "unlock_copy":
        if t.core is not None:
            from .tools_features import UNLOCK_COPY_JS
            t.core.ExecuteScriptAsync(UNLOCK_COPY_JS)
            app.show_page_toast("Выделение и ПКМ разблокированы")
    elif cmd == "print":
        t.print_page()
    elif cmd == "devtools":
        t.open_devtools()


def _set_clipboard(text: str) -> None:
    try:
        WinForms.Clipboard.SetText(text)
    except Exception:
        pass
