"""Instant JPEG capture and download for images, paused/playing videos, canvases, and CSS backgrounds."""

from __future__ import annotations

import base64
from datetime import datetime
import json
import logging
import os
import re
import threading
import time
import urllib.request
from typing import TYPE_CHECKING, Any
import uuid

from System import Action
from System.Drawing import Bitmap, Graphics, Imaging, Rectangle
from System.IO import MemoryStream
from System.Threading.Tasks import Task, TaskScheduler
import Microsoft.Web.WebView2.Core as WVCore

if TYPE_CHECKING:
    from .tab import BrowserTab

logger = logging.getLogger("lumen.media_save")

_JPEG_QUALITY = 94


def _unique_jpg_path(download_dir: str, prefix: str) -> tuple[str, str]:
    os.makedirs(download_dir, exist_ok=True)
    safe_prefix = re.sub(r"[^a-zA-Z0-9_-]+", "_", prefix).strip("_") or "image"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = f"{safe_prefix}_{stamp}"
    filename = f"{base}.jpg"
    target = os.path.join(download_dir, filename)
    idx = 1
    while os.path.exists(target):
        filename = f"{base}_{idx}.jpg"
        target = os.path.join(download_dir, filename)
        idx += 1
    return filename, target


def _save_jpeg_bitmap(bmp: Any, target_path: str) -> None:
    codecs = Imaging.ImageCodecInfo.GetImageEncoders()
    jpeg_codec = next((c for c in codecs if str(c.MimeType).lower() == "image/jpeg"), None)
    if jpeg_codec is not None:
        ep = Imaging.EncoderParameters(1)
        ep.Param[0] = Imaging.EncoderParameter(Imaging.Encoder.Quality, int(_JPEG_QUALITY))
        bmp.Save(target_path, jpeg_codec, ep)
    else:
        bmp.Save(target_path, Imaging.ImageFormat.Jpeg)


def _bytes_to_jpg_file(raw_bytes: bytes, target_path: str) -> bool:
    ms = MemoryStream(raw_bytes)
    try:
        img = Bitmap(ms)
        try:
            _save_jpeg_bitmap(img, target_path)
            return True
        finally:
            img.Dispose()
    except Exception:
        return False
    finally:
        ms.Dispose()


def _crop_png_bytes_to_jpg(
    png_bytes: bytes,
    rect: dict[str, Any],
    vw: float,
    vh: float,
    target_path: str,
) -> bool:
    ms = MemoryStream(png_bytes)
    try:
        full_bmp = Bitmap(ms)
        try:
            bw = float(full_bmp.Width)
            bh = float(full_bmp.Height)
            if bw <= 1 or bh <= 1 or vw <= 1 or vh <= 1:
                return False
            sx = bw / vw
            sy = bh / vh
            x = max(0, int(round(float(rect.get("left", 0)) * sx)))
            y = max(0, int(round(float(rect.get("top", 0)) * sy)))
            w = int(round(float(rect.get("width", 0)) * sx))
            h = int(round(float(rect.get("height", 0)) * sy))
            if w <= 2 or h <= 2:
                return False
            if x + w > int(bw):
                w = int(bw) - x
            if y + h > int(bh):
                h = int(bh) - y
            if w <= 2 or h <= 2:
                return False

            crop = Bitmap(w, h)
            try:
                g = Graphics.FromImage(crop)
                try:
                    src_rect = Rectangle(x, y, w, h)
                    dst_rect = Rectangle(0, 0, w, h)
                    g.DrawImage(full_bmp, dst_rect, src_rect, GraphicsUnit_Pixel())
                finally:
                    g.Dispose()
                _save_jpeg_bitmap(crop, target_path)
                return True
            finally:
                crop.Dispose()
        finally:
            full_bmp.Dispose()
    except Exception:
        logger.exception("Failed cropping capture preview to JPEG")
        return False
    finally:
        ms.Dispose()


def GraphicsUnit_Pixel() -> Any:
    from System.Drawing import GraphicsUnit
    return GraphicsUnit.Pixel


def _fetch_url_bytes(url: str, referer: str = "", proxy_url: str | None = None) -> bytes | None:
    if not url:
        return None
    if url.startswith("data:"):
        try:
            _, b64 = url.split(",", 1)
            return base64.b64decode(b64)
        except Exception:
            return None
    if not url.startswith(("http://", "https://")):
        return None

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    }
    if referer and referer.startswith(("http://", "https://")):
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    try:
        if proxy_url:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
            )
            ctx = opener.open(req, timeout=8.0)
        else:
            ctx = urllib.request.urlopen(req, timeout=8.0)
        with ctx as resp:
            data = resp.read(32 * 1024 * 1024)
            return data if data else None
    except Exception:
        return None


_EXTRACT_MEDIA_JS = r"""
((clientX, clientY, fallbackUrl, fallbackKind) => {
  try {
    const pickBgUrl = (el) => {
      let cur = el;
      for (let i = 0; i < 4 && cur && cur.nodeType === 1; i++) {
        const bg = getComputedStyle(cur).backgroundImage || '';
        const m = bg.match(/url\(["']?(.*?)["']?\)/i);
        if (m && m[1] && !m[1].startsWith('none')) return { el: cur, url: m[1] };
        cur = cur.parentElement;
      }
      return null;
    };

    const containsPoint = (el, x, y) => {
      const r = el.getBoundingClientRect();
      return r.width > 8 && r.height > 8 && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
    };

    let target = null;
    let kind = '';
    let srcUrl = fallbackUrl || '';

    const stack = (typeof clientX === 'number' && typeof clientY === 'number' && document.elementsFromPoint)
      ? document.elementsFromPoint(clientX, clientY)
      : [];

    for (const el of stack) {
      if (!el) continue;
      if (el.tagName === 'VIDEO') { target = el; kind = 'video'; break; }
      if (el.tagName === 'CANVAS') { target = el; kind = 'canvas'; break; }
      if (el.tagName === 'IMG') { target = el; kind = 'image'; srcUrl = el.currentSrc || el.src || srcUrl; break; }
    }

    // YouTube / custom players often place transparent overlays over <video>
    if (!target && typeof clientX === 'number' && typeof clientY === 'number') {
      const videos = Array.from(document.querySelectorAll('video'));
      for (const v of videos) {
        if (containsPoint(v, clientX, clientY)) {
          target = v;
          kind = 'video';
          break;
        }
      }
    }

    if (!target && typeof clientX === 'number' && typeof clientY === 'number') {
      const imgs = Array.from(document.querySelectorAll('img'));
      for (const im of imgs) {
        if (containsPoint(im, clientX, clientY)) {
          target = im;
          kind = 'image';
          srcUrl = im.currentSrc || im.src || srcUrl;
          break;
        }
      }
    }

    if (!target && stack.length) {
      for (const el of stack) {
        const bg = pickBgUrl(el);
        if (bg) {
          target = bg.el;
          kind = 'image';
          srcUrl = bg.url;
          break;
        }
      }
    }

    if (!target && fallbackKind === 'video') {
      const v = document.querySelector('video');
      if (v) { target = v; kind = 'video'; }
    }

    const vw = Math.max(1, window.innerWidth || document.documentElement.clientWidth || 1);
    const vh = Math.max(1, window.innerHeight || document.documentElement.clientHeight || 1);

    let rect = null;
    if (target) {
      const r = target.getBoundingClientRect();
      rect = {
        left: Math.max(0, r.left),
        top: Math.max(0, r.top),
        width: Math.min(vw - Math.max(0, r.left), r.width),
        height: Math.min(vh - Math.max(0, r.top), r.height),
      };
    }

    // Attempt full-resolution direct canvas export first
    if (target) {
      try {
        const cw = kind === 'video' ? (target.videoWidth || rect.width)
          : kind === 'canvas' ? (target.width || rect.width)
          : (target.naturalWidth || rect.width);
        const ch = kind === 'video' ? (target.videoHeight || rect.height)
          : kind === 'canvas' ? (target.height || rect.height)
          : (target.naturalHeight || rect.height);
        if (cw > 2 && ch > 2) {
          const c = document.createElement('canvas');
          c.width = Math.min(4096, Math.round(cw));
          c.height = Math.min(4096, Math.round(ch));
          const ctx = c.getContext('2d');
          ctx.fillStyle = '#000000';
          ctx.fillRect(0, 0, c.width, c.height);
          ctx.drawImage(target, 0, 0, c.width, c.height);
          const dataUrl = c.toDataURL('image/jpeg', 0.94);
          if (dataUrl && dataUrl.startsWith('data:image/jpeg;base64,')) {
            return JSON.stringify({
              ok: true,
              mode: 'dataurl',
              kind: kind || fallbackKind || 'image',
              dataUrl,
              srcUrl
            });
          }
        }
      } catch (taintErr) {
        // CORS-tainted canvas: fall back to Python download or WebView2 CapturePreviewAsync crop
      }
    }

    return JSON.stringify({
      ok: true,
      mode: 'fallback',
      kind: kind || fallbackKind || 'image',
      srcUrl,
      rect,
      vw,
      vh,
      isYouTube: /(^|\.)youtube\.com$/i.test(location.hostname)
    });
  } catch (e) {
    return JSON.stringify({ ok: false, error: String(e) });
  }
})(__CX__, __CY__, __SRC__, __KIND__)
"""

_YT_HIDE_HUD_JS = """
(() => {
  try {
    let st = document.getElementById('lumen-yt-hud-hide');
    if (!st) {
      st = document.createElement('style');
      st.id = 'lumen-yt-hud-hide';
      st.textContent = '.ytp-chrome-bottom,.ytp-chrome-top,.ytp-gradient-bottom,.ytp-gradient-top,.ytp-bezel,.ytp-pause-overlay{opacity:0!important;transition:none!important;}';
      (document.head || document.documentElement).appendChild(st);
    }
  } catch(e) {}
})()
"""

_YT_RESTORE_HUD_JS = """
(() => {
  try {
    const st = document.getElementById('lumen-yt-hud-hide');
    if (st) st.remove();
  } catch(e) {}
})()
"""


def save_media_at_point(
    tab: "BrowserTab",
    client_x: float | None = None,
    client_y: float | None = None,
    source_uri: str = "",
    media_kind: str = "image",
) -> None:
    """Capture image or video frame at point and save directly as .jpg into Downloads."""
    if tab is None or tab.core is None or tab._disposed:
        return

    app = tab.app
    dl_dir = app.settings.get("download_dir") or ""
    if not dl_dir:
        from .paths import get_default_downloads_dir
        dl_dir = get_default_downloads_dir()

    cx_js = "null" if client_x is None else str(float(client_x))
    cy_js = "null" if client_y is None else str(float(client_y))
    script = (
        _EXTRACT_MEDIA_JS.replace("__CX__", cx_js)
        .replace("__CY__", cy_js)
        .replace("__SRC__", json.dumps(source_uri or ""))
        .replace("__KIND__", json.dumps(media_kind or "image"))
    )

    def _record_saved(filename: str, target_path: str, orig_url: str) -> None:
        try:
            size = os.path.getsize(target_path) if os.path.exists(target_path) else 0
            now = time.time()
            dl_id = uuid.uuid4().hex[:10]
            app.storage.upsert_download(
                dl_id=dl_id,
                url=orig_url or tab.url,
                filename=filename,
                filepath=target_path,
                total_bytes=size,
                received_bytes=size,
                state="completed",
                started_at=now,
                finished_at=now,
            )
            app._dl_recent = True
            app.emit_state()
            app.show_page_toast(f"Сохранено: {filename}")
        except Exception:
            logger.exception("Failed recording saved JPEG download")

    def _capture_crop_fallback(info: dict[str, Any], prefix: str) -> None:
        if tab.core is None or tab._disposed:
            return
        rect = info.get("rect")
        vw = float(info.get("vw") or 0)
        vh = float(info.get("vh") or 0)
        is_yt = bool(info.get("isYouTube"))

        def _do_capture() -> None:
            if tab.core is None or tab._disposed:
                return
            ms = MemoryStream()
            try:
                task = tab.core.CapturePreviewAsync(
                    WVCore.CoreWebView2CapturePreviewImageFormat.Png, ms
                )

                def _after_cap(t: Any) -> None:
                    try:
                        if is_yt and tab.core is not None:
                            try:
                                tab.core.ExecuteScriptAsync(_YT_RESTORE_HUD_JS)
                            except Exception:
                                pass
                        raw_png = bytes(ms.ToArray())
                        filename, target_path = _unique_jpg_path(dl_dir, prefix)
                        saved = False
                        if rect and vw > 1 and vh > 1:
                            saved = _crop_png_bytes_to_jpg(raw_png, rect, vw, vh, target_path)
                        if not saved:
                            saved = _bytes_to_jpg_file(raw_png, target_path)
                        if saved:
                            _record_saved(filename, target_path, str(info.get("srcUrl") or tab.url))
                        else:
                            app.show_page_toast("Не удалось сохранить изображение")
                    finally:
                        ms.Dispose()

                task.ContinueWith(
                    Action[Task](_after_cap),
                    TaskScheduler.FromCurrentSynchronizationContext(),
                )
            except Exception:
                ms.Dispose()
                if is_yt and tab.core is not None:
                    try:
                        tab.core.ExecuteScriptAsync(_YT_RESTORE_HUD_JS)
                    except Exception:
                        pass

        if is_yt:
            try:
                tab.core.ExecuteScriptAsync(_YT_HIDE_HUD_JS)
            except Exception:
                pass
            threading.Timer(0.06, lambda: app.ui_invoke(_do_capture)).start()
        else:
            _do_capture()

    try:
        task = tab.core.ExecuteScriptAsync(script)

        def _on_extract(t: Any) -> None:
            if tab._disposed:
                return
            try:
                raw = json.loads(t.Result)
                info = json.loads(raw) if isinstance(raw, str) else raw
            except Exception:
                info = {"ok": False}

            if not isinstance(info, dict) or not info.get("ok"):
                if source_uri:
                    info = {"ok": True, "mode": "fallback", "kind": media_kind, "srcUrl": source_uri}
                else:
                    app.show_page_toast("Картинка не найдена")
                    return

            kind = str(info.get("kind") or media_kind or "image")
            prefix = "frame" if kind == "video" else "image"

            if info.get("mode") == "dataurl":
                data_url = str(info.get("dataUrl") or "")
                try:
                    _, b64 = data_url.split(",", 1)
                    raw_jpg = base64.b64decode(b64)
                    filename, target_path = _unique_jpg_path(dl_dir, prefix)
                    with open(target_path, "wb") as fh:
                        fh.write(raw_jpg)
                    _record_saved(filename, target_path, str(info.get("srcUrl") or tab.url))
                    return
                except Exception:
                    logger.exception("Failed saving dataURL JPEG")

            src_url = str(info.get("srcUrl") or source_uri or "")
            if kind != "video" and src_url:
                proxy_url = None
                if (
                    app.settings.get("proxy_enabled")
                    and app.settings.get("proxy_host")
                    and app.proxy_router.port > 0
                ):
                    from .proxy import extract_host
                    h = extract_host(src_url)
                    if not h or not app.proxy_router.is_host_bypassed(h):
                        proxy_url = app.proxy_router.local_proxy_url

                def _bg_fetch() -> None:
                    raw_bytes = _fetch_url_bytes(src_url, referer=tab.url, proxy_url=proxy_url)
                    if raw_bytes:
                        filename, target_path = _unique_jpg_path(dl_dir, prefix)
                        if _bytes_to_jpg_file(raw_bytes, target_path):
                            app.ui_invoke(lambda: _record_saved(filename, target_path, src_url))
                            return
                    # WebP/AVIF or protected image -> fall back to visible CapturePreview crop
                    app.ui_invoke(lambda: _capture_crop_fallback(info, prefix))

                threading.Thread(target=_bg_fetch, name="LumenSaveMedia", daemon=True).start()
                return

            # Video frame (e.g. CORS-tainted YouTube) or canvas without dataUrl -> WebView2 capture + crop
            _capture_crop_fallback(info, prefix)

        task.ContinueWith(
            Action[Any](_on_extract),
            TaskScheduler.FromCurrentSynchronizationContext(),
        )
    except Exception:
        logger.exception("save_media_at_point failed")
