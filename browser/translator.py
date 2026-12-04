"""Built-in free web page & selection translator with per-site blacklist."""

from __future__ import annotations

import json
import logging
import re
import threading
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING, Any

from .proxy import ProxyRuleSet, add_host_to_blacklist, extract_host, remove_host_from_blacklist

if TYPE_CHECKING:
    from .tab import BrowserTab

logger = logging.getLogger("lumen.translator")

SUPPORTED_LANGS: list[tuple[str, str]] = [
    ("ru", "Русский"),
    ("en", "English"),
    ("uk", "Українська"),
    ("de", "Deutsch"),
    ("fr", "Français"),
    ("es", "Español"),
    ("zh-CN", "中文"),
    ("ja", "日本語"),
]

_SEP = "\n⟪LM9⟫\n"
_SEP_RE = re.compile(r"\s*⟪\s*LM9\s*⟫\s*")


def is_translate_blocked(url_or_host: str, blacklist_text: str) -> bool:
    host = extract_host(url_or_host)
    if not host:
        return False
    rules = ProxyRuleSet(blacklist_text or "", bypass_local=False)
    return rules.is_bypassed(host)


def add_host_to_translate_blacklist(blacklist_text: str, host: str) -> str:
    return add_host_to_blacklist(blacklist_text, host)


def remove_host_from_translate_blacklist(blacklist_text: str, host: str) -> str:
    return remove_host_from_blacklist(blacklist_text, host)


def _open_url(req: urllib.request.Request, local_proxy_url: str | None = None, timeout: float = 6.0) -> bytes:
    if local_proxy_url:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": local_proxy_url, "https": local_proxy_url})
        )
        ctx = opener.open(req, timeout=timeout)
    else:
        ctx = urllib.request.urlopen(req, timeout=timeout)
    with ctx as resp:
        # Bound the response so a hostile/huge endpoint cannot exhaust memory.
        return resp.read(4 * 1024 * 1024)


def _google_translate_single(
    text: str,
    target_lang: str,
    source_lang: str = "auto",
    local_proxy_url: str | None = None,
) -> str | None:
    if not text.strip():
        return text
    params = urllib.parse.urlencode(
        {
            "client": "gtx",
            "sl": source_lang or "auto",
            "tl": target_lang or "ru",
            "dt": "t",
            "q": text,
        }
    )
    url = f"https://translate.googleapis.com/translate_a/single?{params}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
        },
    )
    try:
        raw = _open_url(req, local_proxy_url=local_proxy_url, timeout=6.0)
        data = json.loads(raw.decode("utf-8", errors="ignore"))
        if isinstance(data, list) and data and isinstance(data[0], list):
            parts = [str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0] is not None]
            if parts:
                return "".join(parts)
    except Exception:
        logger.debug("Google translate endpoint failed", exc_info=True)
    return None


def _mymemory_translate_single(
    text: str,
    target_lang: str,
    source_lang: str = "en",
    local_proxy_url: str | None = None,
) -> str | None:
    if not text.strip():
        return text
    src = source_lang if source_lang and source_lang != "auto" else ("en" if target_lang != "en" else "ru")
    params = urllib.parse.urlencode({"q": text[:490], "langpair": f"{src}|{target_lang}"})
    url = f"https://api.mymemory.translated.net/get?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "LumenBrowser/1.0"})
    try:
        raw = _open_url(req, local_proxy_url=local_proxy_url, timeout=6.0)
        data = json.loads(raw.decode("utf-8", errors="ignore"))
        tr = (data.get("responseData") or {}).get("translatedText")
        if isinstance(tr, str) and tr.strip():
            return tr
    except Exception:
        pass
    return None


def _split_text_pieces(text: str, limit: int) -> list[str]:
    """Split text into <=limit-char pieces, preferring sentence then word boundaries."""
    if len(text) <= limit:
        return [text] if text.strip() else []
    pieces: list[str] = []
    rest = text
    while len(rest) > limit:
        window = rest[:limit]
        cut = -1
        for sep in (". ", "! ", "? ", "\n", "; ", ", ", " "):
            pos = window.rfind(sep)
            if pos > limit // 2:
                cut = pos + len(sep)
                break
        if cut <= 0:
            cut = limit
        head = rest[:cut].strip()
        if head:
            pieces.append(head)
        rest = rest[cut:]
    tail = rest.strip()
    if tail:
        pieces.append(tail)
    return pieces


def _mymemory_translate_chunked(
    text: str,
    target_lang: str,
    source_lang: str = "en",
    local_proxy_url: str | None = None,
) -> str | None:
    """MyMemory caps queries near 490 chars; split longer text so nothing is lost."""
    if len(text) <= 480:
        return _mymemory_translate_single(text, target_lang, source_lang, local_proxy_url)
    parts: list[str] = []
    for piece in _split_text_pieces(text, 480):
        tr = _mymemory_translate_single(piece, target_lang, source_lang, local_proxy_url)
        parts.append(tr if tr is not None else piece)
    return " ".join(parts) if parts else None


def translate_texts(
    texts: list[str],
    target_lang: str = "ru",
    source_lang: str = "auto",
    local_proxy_url: str | None = None,
) -> list[str]:
    """Translate a list of strings using free APIs, batching into compact chunks."""
    if not texts:
        return []

    results = list(texts)
    # Build batches of <= 1600 chars
    batches: list[list[tuple[int, str]]] = []
    cur: list[tuple[int, str]] = []
    cur_len = 0
    for idx, txt in enumerate(texts):
        clean = txt.strip()
        if not clean:
            continue
        if len(clean) > 1500:
            if cur:
                batches.append(cur)
                cur = []
                cur_len = 0
            # Translate long nodes piecewise instead of dropping everything past
            # 1500 chars (the tail used to be permanently lost from the page).
            out_pieces: list[str] = []
            for piece in _split_text_pieces(clean, 1400):
                tr = _google_translate_single(piece, target_lang, source_lang, local_proxy_url)
                if tr is None:
                    tr = _mymemory_translate_chunked(piece, target_lang, source_lang, local_proxy_url)
                out_pieces.append(tr if tr is not None else piece)
            results[idx] = _preserve_edge_ws(texts[idx], " ".join(out_pieces))
            continue
        add_len = len(clean) + len(_SEP)
        if cur and cur_len + add_len > 1600:
            batches.append(cur)
            cur = [(idx, clean)]
            cur_len = len(clean)
        else:
            cur.append((idx, clean))
            cur_len += add_len
    if cur:
        batches.append(cur)

    for batch in batches:
        if len(batch) == 1:
            idx, txt = batch[0]
            tr = _google_translate_single(txt, target_lang, source_lang, local_proxy_url)
            if tr is None:
                tr = _mymemory_translate_chunked(txt, target_lang, source_lang, local_proxy_url)
            if tr is not None:
                results[idx] = _preserve_edge_ws(texts[idx], tr)
            continue

        joined = _SEP.join(t for _, t in batch)
        tr_joined = _google_translate_single(joined, target_lang, source_lang, local_proxy_url)
        if tr_joined is not None:
            parts = _SEP_RE.split(tr_joined)
            if len(parts) == len(batch):
                for (idx, _orig), tr_part in zip(batch, parts):
                    results[idx] = _preserve_edge_ws(texts[idx], tr_part)
                continue

        # Separator altered or Google unavailable -> translate items individually
        for idx, txt in batch:
            tr = _google_translate_single(txt, target_lang, source_lang, local_proxy_url)
            if tr is None:
                tr = _mymemory_translate_chunked(txt, target_lang, source_lang, local_proxy_url)
            if tr is not None:
                results[idx] = _preserve_edge_ws(texts[idx], tr)

    return results


def _preserve_edge_ws(orig: str, translated: str) -> str:
    lead = orig[: len(orig) - len(orig.lstrip())]
    trail = orig[len(orig.rstrip()) :]
    return f"{lead}{translated.strip()}{trail}"


_COLLECT_NODES_JS = r"""
(() => {
  try {
    if (!window.__lumenTrans) {
      window.__lumenTrans = {
        nodes: [],
        origs: [],
        translated: false,
        targetLang: ''
      };
    }
    const st = window.__lumenTrans;
    if (st.nodes.length === 0) {
      const skipTags = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'CODE', 'PRE', 'TEXTAREA', 'INPUT', 'SELECT', 'SVG']);
      const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
      let node;
      while ((node = walker.nextNode())) {
        const val = node.nodeValue || '';
        if (!val.trim() || val.trim().length < 2) continue;
        if (/^[\d\s.,:%+\-*/()[\]{}|\\/<>=#@!?&]+$/.test(val.trim())) continue;
        const p = node.parentElement;
        if (!p || skipTags.has(p.tagName)) continue;
        if (p.closest('#lumen-translate-bar, [translate="no"], .notranslate, code, pre, script, style')) continue;
        st.nodes.push(node);
        st.origs.push(val);
        if (st.nodes.length >= 900) break;
      }
    }
    const items = st.origs.map((t, idx) => ({ idx, text: t }));
    return JSON.stringify({
      count: items.length,
      items,
      docLang: (document.documentElement.getAttribute('lang') || '').toLowerCase()
    });
  } catch (e) {
    return JSON.stringify({ count: 0, items: [], error: String(e) });
  }
})()
"""

_APPLY_BATCH_JS = r"""
((pairs, targetLang, showBar) => {
  try {
    const st = window.__lumenTrans;
    if (!st) return;
    for (const [idx, txt] of pairs) {
      const n = st.nodes[idx];
      if (n && n.nodeType === 3) n.nodeValue = txt;
    }
    st.translated = true;
    st.targetLang = targetLang;
    if (showBar) {
      let bar = document.getElementById('lumen-translate-bar');
      if (!bar) {
        bar = document.createElement('div');
        bar.id = 'lumen-translate-bar';
        bar.style.cssText = [
          'position:fixed',
          'right:14px',
          'bottom:14px',
          'z-index:2147483646',
          'display:flex',
          'align-items:center',
          'gap:8px',
          'padding:7px 11px',
          'border-radius:10px',
          'background:rgba(24,24,27,0.94)',
          'color:#f4f4f5',
          'border:1px solid rgba(255,255,255,0.14)',
          'font:500 12.5px/1.2 "Segoe UI",Inter,sans-serif',
          'box-shadow:0 6px 22px rgba(0,0,0,0.45)',
        ].join(';');
        bar.innerHTML = `
          <span id="lumenTrLabel">Переведено → ${String(targetLang).toUpperCase()}</span>
          <button id="lumenTrOrig" style="height:24px;padding:0 9px;border-radius:6px;border:1px solid rgba(255,255,255,0.18);background:rgba(255,255,255,0.08);color:#fff;font:500 12px/1 sans-serif;cursor:pointer;">Оригинал</button>
          <button id="lumenTrNever" style="height:24px;padding:0 9px;border-radius:6px;border:1px solid rgba(255,255,255,0.14);background:transparent;color:#d4d4d8;font:500 12px/1 sans-serif;cursor:pointer;">Не переводить сайт</button>
          <button id="lumenTrClose" title="Скрыть" style="width:22px;height:22px;border:none;background:transparent;color:#a1a1aa;font:600 14px/1 sans-serif;cursor:pointer;">&times;</button>
        `;
        document.documentElement.appendChild(bar);
        bar.querySelector('#lumenTrOrig').addEventListener('click', () => {
          window.chrome && window.chrome.webview && window.chrome.webview.postMessage({ __lumen: 'translate', cmd: 'restore' });
        });
        bar.querySelector('#lumenTrNever').addEventListener('click', () => {
          window.chrome && window.chrome.webview && window.chrome.webview.postMessage({ __lumen: 'translate', cmd: 'blacklist_and_restore' });
        });
        bar.querySelector('#lumenTrClose').addEventListener('click', () => bar.remove());
      } else {
        const lbl = bar.querySelector('#lumenTrLabel');
        if (lbl) lbl.textContent = `Переведено → ${String(targetLang).toUpperCase()}`;
      }
    }
  } catch (e) {}
})(__PAIRS__, __LANG__, __BAR__)
"""

_RESTORE_JS = r"""
(() => {
  try {
    const st = window.__lumenTrans;
    if (st && Array.isArray(st.nodes)) {
      for (let i = 0; i < st.nodes.length; i++) {
        const n = st.nodes[i];
        if (n && n.nodeType === 3 && st.origs[i] !== undefined) {
          n.nodeValue = st.origs[i];
        }
      }
      st.translated = false;
    }
    const bar = document.getElementById('lumen-translate-bar');
    if (bar) bar.remove();
    return true;
  } catch (e) {
    return false;
  }
})()
"""


def _proxy_for_translate(tab: "BrowserTab") -> str | None:
    app = tab.app
    # Always route through the local router when a proxy is configured; the router
    # applies per-host bypass rules itself. A single-host pre-check here wrongly
    # forced the MyMemory fallback (and googleapis) direct based on one host.
    if (
        app.settings.get("proxy_enabled")
        and app.settings.get("proxy_host")
        and app.proxy_router.port > 0
    ):
        return app.proxy_router.local_proxy_url
    return None


def translate_tab_page(tab: "BrowserTab", target_lang: str | None = None, ignore_blacklist: bool = False) -> None:
    """Translate visible text nodes on the given tab asynchronously."""
    if tab is None or tab.core is None or tab._disposed or tab.is_internal():
        return

    app = tab.app
    lang = target_lang or str(app.settings.get("translate_target_lang") or "ru")
    blacklist = str(app.settings.get("translate_blacklist") or "")

    if not ignore_blacklist and is_translate_blocked(tab.url, blacklist):
        host = extract_host(tab.url)
        app.show_page_toast(f"Перевод отключён для {host} (в исключениях)")
        return

    from System import Action, String
    from System.Threading.Tasks import Task, TaskScheduler

    proxy_url = _proxy_for_translate(tab)
    start_url = tab.url
    # Generation token: a newer translate/restore invalidates any in-flight worker
    # so overlapping runs cannot interleave chunks against the same node list.
    gen = int(getattr(tab, "_translate_gen", 0)) + 1
    tab._translate_gen = gen

    try:
        task = tab.core.ExecuteScriptAsync(_COLLECT_NODES_JS)

        def _collected(t: Any) -> None:
            if tab._disposed or tab.core is None or tab.url != start_url:
                return
            try:
                raw = json.loads(t.Result)
                data = json.loads(raw) if isinstance(raw, str) else raw
            except Exception:
                return
            items = data.get("items") or []
            if not items:
                app.show_page_toast("На странице нет текста для перевода")
                return

            app.show_page_toast("Перевожу страницу...")

            def _worker() -> None:
                chunk_size = 35
                for pos in range(0, len(items), chunk_size):
                    if tab._disposed or tab.url != start_url:
                        return
                    if getattr(tab, "_translate_gen", 0) != gen:
                        return
                    chunk = items[pos : pos + chunk_size]
                    texts = [str(it["text"]) for it in chunk]
                    translated = translate_texts(texts, target_lang=lang, source_lang="auto", local_proxy_url=proxy_url)
                    pairs = [[it["idx"], tr] for it, tr in zip(chunk, translated)]
                    is_first = pos == 0

                    def _apply(p=pairs, first=is_first) -> None:
                        if tab._disposed or tab.core is None or tab.url != start_url:
                            return
                        if getattr(tab, "_translate_gen", 0) != gen:
                            return
                        # Substitute LANG/BAR before PAIRS so a translation that
                        # contains the literal '__LANG__'/'__BAR__' is not corrupted.
                        js = (
                            _APPLY_BATCH_JS.replace("__LANG__", json.dumps(lang))
                            .replace("__BAR__", "true")
                            .replace("__PAIRS__", json.dumps(p, ensure_ascii=False))
                        )
                        try:
                            tab.core.ExecuteScriptAsync(js)
                        except Exception:
                            pass

                    app.ui_invoke(_apply)

            threading.Thread(target=_worker, name="LumenTranslatePage", daemon=True).start()

        task.ContinueWith(
            Action[Task[String]](_collected),
            TaskScheduler.FromCurrentSynchronizationContext(),
        )
    except Exception:
        logger.exception("translate_tab_page failed")


def restore_tab_original(tab: "BrowserTab") -> None:
    if tab is None or tab.core is None or tab._disposed:
        return
    # Invalidate any in-flight translation worker before restoring originals.
    tab._translate_gen = int(getattr(tab, "_translate_gen", 0)) + 1
    try:
        tab.core.ExecuteScriptAsync(_RESTORE_JS)
    except Exception:
        pass


def maybe_auto_translate_tab(tab: "BrowserTab") -> None:
    """Auto-translate page if translate_auto is enabled, site is not blacklisted, and page lang differs."""
    if tab is None or tab.core is None or tab._disposed or tab.is_internal():
        return
    app = tab.app
    if not app.settings.get("translate_auto", False):
        return
    blacklist = str(app.settings.get("translate_blacklist") or "")
    if is_translate_blocked(tab.url, blacklist):
        return
    target = str(app.settings.get("translate_target_lang") or "ru").lower()
    target_base = target.split("-", 1)[0]

    from System import Action, String
    from System.Threading.Tasks import Task, TaskScheduler

    probe = """
    (() => {
      try {
        const lang = (document.documentElement.getAttribute('lang') || '').toLowerCase();
        const sample = (document.body ? (document.body.innerText || '') : '').slice(0, 400);
        const cyr = (sample.match(/[а-яА-ЯёЁ]/g) || []).length;
        return JSON.stringify({ lang, cyr, len: sample.trim().length });
      } catch (e) {
        return JSON.stringify({ lang: '', cyr: 0, len: 0 });
      }
    })()
    """
    try:
        task = tab.core.ExecuteScriptAsync(probe)

        def _done(t: Any) -> None:
            if tab._disposed or tab.core is None:
                return
            try:
                raw = json.loads(t.Result)
                info = json.loads(raw) if isinstance(raw, str) else raw
                lang = str(info.get("lang") or "")
                cyr = int(info.get("cyr") or 0)
                slen = int(info.get("len") or 0)
                if slen < 20:
                    return
                if lang and lang.split("-", 1)[0] == target_base:
                    return
                if target_base in ("ru", "uk") and cyr > 25:
                    return
                translate_tab_page(tab, target_lang=app.settings.get("translate_target_lang") or "ru")
            except Exception:
                pass

        task.ContinueWith(
            Action[Task[String]](_done),
            TaskScheduler.FromCurrentSynchronizationContext(),
        )
    except Exception:
        pass


def translate_selection_and_toast(tab: "BrowserTab", text: str, target_lang: str | None = None) -> None:
    if tab is None or not text.strip():
        return
    app = tab.app
    lang = target_lang or str(app.settings.get("translate_target_lang") or "ru")
    proxy_url = _proxy_for_translate(tab)

    def _worker() -> None:
        out = translate_texts([text.strip()], target_lang=lang, source_lang="auto", local_proxy_url=proxy_url)
        tr = out[0] if out else ""
        if tr:
            def _show() -> None:
                try:
                    import System.Windows.Forms as WinForms
                    WinForms.Clipboard.SetText(tr)
                except Exception:
                    pass
                preview = tr if len(tr) <= 140 else tr[:137] + "..."
                app.show_page_toast(f"Перевод (скопирован): {preview}", duration_ms=5200)

            app.ui_invoke(_show)

    threading.Thread(target=_worker, name="LumenTranslateSelection", daemon=True).start()
