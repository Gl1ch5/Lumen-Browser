"""Renderer crash-recovery manager: tracks scroll position & non-password form inputs and restores tabs after ProcessFailed."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import threading
import time
from typing import Any

from ..paths import get_data_dir

logger = logging.getLogger("lumen.crash")


CRASH_STATE_TRACKER_JS = r"""
(() => {
  if (window.__lumenCrashTracker) return;
  window.__lumenCrashTracker = true;
  if (!/^https?:$/i.test(location.protocol)) return;

  let timer = null;

  function collectForms() {
    const out = [];
    const fields = document.querySelectorAll('input, textarea, select');
    let count = 0;
    for (let i = 0; i < fields.length && count < 60; i++) {
      const el = fields[i];
      const tag = el.tagName.toLowerCase();
      const type = (el.type || 'text').toLowerCase();
      if (tag === 'input' && (type === 'password' || type === 'hidden' || type === 'file' || type === 'submit' || type === 'button')) {
        continue;
      }
      const isCheck = tag === 'input' && (type === 'checkbox' || type === 'radio');
      const val = isCheck ? Boolean(el.checked) : String(el.value || '');
      if (!isCheck && (!val || val.length > 4000)) continue;
      if (isCheck && !val) continue;
      out.push({
        idx: i,
        tag,
        type,
        id: el.id || '',
        name: el.name || '',
        value: val
      });
      count++;
    }
    return out;
  }

  function pushState() {
    try {
      window.chrome.webview.postMessage({
        __lumen: 'page_state',
        url: location.href,
        scrollX: Math.round(window.scrollX || document.documentElement.scrollLeft || 0),
        scrollY: Math.round(window.scrollY || document.documentElement.scrollTop || 0),
        forms: collectForms()
      });
    } catch (_) {}
  }

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(pushState, 650);
  }

  window.addEventListener('scroll', schedule, { passive: true });
  document.addEventListener('input', schedule, true);
  document.addEventListener('change', schedule, true);
  window.addEventListener('pagehide', pushState);
})();
"""


def build_restore_state_js(snapshot: dict[str, Any]) -> str:
    """Build safe JS that restores scroll offset and non-password form inputs after a renderer crash."""
    sx = int(snapshot.get("scrollX") or 0)
    sy = int(snapshot.get("scrollY") or 0)
    raw_forms = snapshot.get("forms")
    forms = raw_forms if isinstance(raw_forms, list) else []
    from urllib.parse import urlparse
    snap_url = str(snapshot.get("url") or snapshot.get("origin") or "")
    try:
        p = urlparse(snap_url if "://" in snap_url else "https://" + snap_url)
        snap_origin = f"{p.scheme}://{p.netloc}" if p.netloc else ""
    except Exception:
        snap_origin = ""
    payload = json.dumps({"scrollX": sx, "scrollY": sy, "forms": forms[:60], "origin": snap_origin}, ensure_ascii=False)
    return f"""
(() => {{
  const snap = {payload};
  // Never inject saved form values into a different origin (e.g. the crash
  // URL redirected elsewhere): that would leak the previous page's inputs.
  if (snap.origin && location.origin !== snap.origin) return;
  function setVal(el, val, isCheck) {{
    try {{
      if (isCheck) {{
        el.checked = !!val;
      }} else {{
        const proto = Object.getPrototypeOf(el);
        const desc = Object.getOwnPropertyDescriptor(proto, 'value');
        if (desc && desc.set) desc.set.call(el, String(val));
        else el.value = String(val);
      }}
      el.dispatchEvent(new Event('input', {{ bubbles: true }}));
      el.dispatchEvent(new Event('change', {{ bubbles: true }}));
    }} catch (_) {{}}
  }}
  function apply() {{
    const allFields = document.querySelectorAll('input, textarea, select');
    for (const f of snap.forms || []) {{
      let el = null;
      if (f.id) el = document.getElementById(f.id);
      if (!el && f.name) {{
        const list = document.getElementsByName(f.name);
        if (list && list.length) el = list[0];
      }}
      if (!el && typeof f.idx === 'number' && allFields[f.idx]) {{
        const cand = allFields[f.idx];
        if (cand.tagName.toLowerCase() === f.tag) el = cand;
      }}
      if (!el) continue;
      const t = (el.type || '').toLowerCase();
      if (t === 'password' || t === 'file' || t === 'hidden') continue;
      setVal(el, f.value, t === 'checkbox' || t === 'radio');
    }}
    if (snap.scrollX || snap.scrollY) {{
      window.scrollTo(snap.scrollX || 0, snap.scrollY || 0);
    }}
  }}
  apply();
  setTimeout(apply, 350);
  setTimeout(() => {{
    if (snap.scrollX || snap.scrollY) window.scrollTo(snap.scrollX || 0, snap.scrollY || 0);
  }}, 900);
}})();
"""


def build_crash_fallback_html(url: str, reason: str = "") -> str:
    """Clean recovery HTML shown only if a tab crashes repeatedly (crash-loop protection)."""
    safe_url = json.dumps(url).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
    esc_url = url.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    esc_reason = reason.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>Вкладка остановлена</title>
<style>
  body {{ margin:0; min-height:100vh; display:grid; place-items:center; background:#141416; color:#f4f4f5; font:500 14px/1.5 "Segoe UI",Inter,sans-serif; }}
  .box {{ width:min(460px, 90vw); padding:24px; border-radius:12px; background:#1c1c20; border:1px solid rgba(255,255,255,0.1); }}
  h1 {{ margin:0 0 8px; font-size:18px; font-weight:600; }}
  p {{ margin:0 0 12px; color:#a1a1aa; font-size:13px; word-break:break-all; }}
  button {{ padding:8px 14px; border-radius:8px; border:1px solid rgba(255,255,255,0.14); background:#2563eb; color:#fff; font:600 13px/1 inherit; cursor:pointer; }}
  button:hover {{ background:#1d4ed8; }}
</style></head>
<body><div class="box">
  <h1>Рендерер вкладки аварийно завершился</h1>
  <p>{esc_url}</p>
  {f'<p>Причина: {esc_reason}</p>' if esc_reason else ''}
  <button onclick="location.href={safe_url}">Восстановить вкладку</button>
</div></body></html>"""


class CrashRecoveryManager:
    """Maintains per-tab scroll/form state snapshots and crash-loop protection."""

    def __init__(self, state_file: Path | None = None) -> None:
        self._state_file = state_file or (get_data_dir() / "crash_state.json")
        self._lock = threading.RLock()
        self._snapshots: dict[str, dict[str, Any]] = {}
        self._pending_restore: dict[str, dict[str, Any]] = {}
        self._crash_timestamps: dict[str, list[float]] = {}
        self._last_flush: float = 0.0

    def update_state(self, tab_id: str, url: str, scroll_x: int, scroll_y: int, forms: list[dict[str, Any]]) -> None:
        if not tab_id or not url:
            return
        safe_forms: list[dict[str, Any]] = []
        for f in forms[:60]:
            if not isinstance(f, dict):
                continue
            if str(f.get("type") or "").lower() == "password":
                continue
            safe_forms.append(
                {
                    "idx": int(f.get("idx") or 0),
                    "tag": str(f.get("tag") or "input")[:16],
                    "type": str(f.get("type") or "text")[:16],
                    "id": str(f.get("id") or "")[:120],
                    "name": str(f.get("name") or "")[:120],
                    "value": f.get("value"),
                }
            )
        with self._lock:
            self._snapshots[tab_id] = {
                "url": url,
                "scrollX": int(scroll_x or 0),
                "scrollY": int(scroll_y or 0),
                "forms": safe_forms,
                "updated_at": time.time(),
            }
            now = time.time()
            if now - self._last_flush >= 10.0:
                self._last_flush = now
                self._flush_locked()

    def get_snapshot(self, tab_id: str) -> dict[str, Any] | None:
        with self._lock:
            snap = self._snapshots.get(tab_id)
            return dict(snap) if snap else None

    def clear_tab(self, tab_id: str) -> None:
        with self._lock:
            self._snapshots.pop(tab_id, None)
            self._pending_restore.pop(tab_id, None)
            self._crash_timestamps.pop(tab_id, None)

    def record_crash_and_prepare_restore(self, tab_id: str, current_url: str) -> dict[str, Any]:
        """Register a crash event, check crash-loop guard (max 3 in 60s), and stage state restoration."""
        now = time.time()
        with self._lock:
            history = [t for t in self._crash_timestamps.get(tab_id, []) if now - t < 60.0]
            history.append(now)
            self._crash_timestamps[tab_id] = history
            snap = self._snapshots.get(tab_id)
            can_auto_recover = len(history) <= 3
            if can_auto_recover and snap:
                self._pending_restore[tab_id] = dict(snap)
            return {
                "can_auto_recover": can_auto_recover,
                "crash_count_60s": len(history),
                "snapshot": dict(snap) if snap else None,
                "url": (snap.get("url") if snap else None) or current_url,
            }

    def consume_pending_restore(self, tab_id: str, loaded_url: str) -> dict[str, Any] | None:
        with self._lock:
            snap = self._pending_restore.get(tab_id)
            if not snap:
                return None
            # Consume regardless of minor redirect query changes on same host
            self._pending_restore.pop(tab_id, None)
            return snap

    def flush(self) -> None:
        with self._lock:
            self._flush_locked()

    def _flush_locked(self) -> None:
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            self._state_file.write_text(
                json.dumps(self._snapshots, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            pass
