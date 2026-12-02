/* Shared internal page helper: live theme sync + API wrappers */
window.LumenPage = (() => {
  function applyTheme(theme, colorMode) {
    document.documentElement.dataset.theme = theme || 'fluent';
    document.documentElement.dataset.mode = colorMode || 'dark';
    window.dispatchEvent(new CustomEvent('lumen-theme', { detail: { theme, colorMode } }));
  }

  async function initTheme() {
    try {
      const r = await fetch('/api/settings');
      const s = await r.json();
      applyTheme(s.theme, s.color_mode);
      return s;
    } catch (e) {
      applyTheme('fluent', 'dark');
      return { theme: 'fluent', color_mode: 'dark' };
    }
  }

  if (window.chrome && window.chrome.webview) {
    window.chrome.webview.addEventListener('message', (ev) => {
      const msg = ev.data;
      if (msg && msg.type === 'theme') {
        applyTheme(msg.theme, msg.color_mode);
      }
    });
  }

  async function action(name, payload = {}) {
    const r = await fetch('/api/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: name, payload }),
    });
    return r.json();
  }

  function esc(s) {
    return String(s || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function domainOf(url) {
    try {
      return new URL(url).hostname.replace(/^www\./, '');
    } catch (e) {
      return '';
    }
  }

  function faviconFor(url, explicitFav) {
    if (explicitFav) return explicitFav;
    const host = domainOf(url);
    return host ? `https://www.google.com/s2/favicons?sz=64&domain=${encodeURIComponent(host)}` : '';
  }

  function fmtBytes(b) {
    if (!b || b <= 0) return '0 B';
    const u = ['B', 'KB', 'MB', 'GB'];
    let i = 0;
    let v = b;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
    return `${v.toFixed(i === 0 ? 0 : 1)} ${u[i]}`;
  }

  return { initTheme, applyTheme, action, esc, domainOf, faviconFor, fmtBytes };
})();
