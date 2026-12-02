(() => {
  const BRIDGE_PORTS = [47891, 47892, 47893, 47894, 47895];

  const els = {
    connStatus: document.getElementById('connStatus'),
    btnRetry: document.getElementById('btnRetry'),
    optCookies: document.getElementById('optCookies'),
    optTabs: document.getElementById('optTabs'),
    optBookmarks: document.getElementById('optBookmarks'),
    optShortcuts: document.getElementById('optShortcuts'),
    optHistory: document.getElementById('optHistory'),
    cntCookies: document.getElementById('cntCookies'),
    cntTabs: document.getElementById('cntTabs'),
    cntBookmarks: document.getElementById('cntBookmarks'),
    cntShortcuts: document.getElementById('cntShortcuts'),
    cntHistory: document.getElementById('cntHistory'),
    btnTransfer: document.getElementById('btnTransfer'),
    btnExportFile: document.getElementById('btnExportFile'),
    resultBox: document.getElementById('resultBox'),
  };

  let bridgePort = 0;
  let busy = false;

  function showResult(text, kind = '') {
    els.resultBox.hidden = false;
    els.resultBox.className = 'result' + (kind ? ' ' + kind : '');
    els.resultBox.textContent = text;
  }

  function setBusy(v) {
    busy = v;
    els.btnTransfer.disabled = v || !bridgePort;
    els.btnExportFile.disabled = v;
    els.btnRetry.disabled = v;
  }

  async function pingPort(port) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 700);
    try {
      const r = await fetch(`http://127.0.0.1:${port}/lumen-bridge/ping`, {
        method: 'GET',
        signal: ctrl.signal,
      });
      if (!r.ok) return false;
      const d = await r.json();
      return !!(d && d.ok && d.app === 'Lumen Browser');
    } catch (_) {
      return false;
    } finally {
      clearTimeout(timer);
    }
  }

  async function detectBridge() {
    els.connStatus.className = 'conn';
    els.connStatus.textContent = 'Поиск запущенного Lumen Browser...';
    bridgePort = 0;
    els.btnTransfer.disabled = true;

    for (const port of BRIDGE_PORTS) {
      if (await pingPort(port)) {
        bridgePort = port;
        break;
      }
    }

    if (bridgePort) {
      els.connStatus.className = 'conn ok';
      els.connStatus.textContent = `Lumen Browser подключён (127.0.0.1:${bridgePort})`;
      els.btnTransfer.disabled = busy;
    } else {
      els.connStatus.className = 'conn warn';
      els.connStatus.textContent = 'Откройте Lumen Browser для переноса в 1 клик или сохраните файл';
      els.btnTransfer.disabled = true;
    }
  }

  async function collectAllCookies() {
    const out = [];
    const seen = new Set();
    const pushList = (list) => {
      if (!Array.isArray(list)) return;
      for (const c of list) {
        if (!c || !c.name || !c.domain) continue;
        const path = c.path || '/';
        const key = `${c.name}\0${String(c.domain).toLowerCase()}\0${path}`;
        if (seen.has(key)) continue;
        seen.add(key);
        out.push({
          name: c.name,
          value: c.value || '',
          domain: c.domain,
          path,
          expires: c.expirationDate ? Math.floor(c.expirationDate) : 0,
          expirationDate: c.expirationDate || 0,
          secure: !!c.secure,
          httpOnly: !!c.httpOnly,
          hostOnly: !!c.hostOnly,
          sameSite: c.sameSite || '',
          session: !!c.session,
        });
      }
    };

    try {
      const stores = await chrome.cookies.getAllCookieStores();
      const storeIds = stores && stores.length ? stores.map((s) => s.id) : [undefined];
      for (const storeId of storeIds) {
        const baseFilter = storeId !== undefined ? { storeId } : {};
        try {
          pushList(await chrome.cookies.getAll(baseFilter));
        } catch (_) {}
        // Chrome 118+ CHIPS partitioned cookies
        try {
          pushList(await chrome.cookies.getAll({ ...baseFilter, partitionKey: {} }));
        } catch (_) {}
      }
    } catch (_) {
      try {
        pushList(await chrome.cookies.getAll({}));
      } catch (_) {}
    }
    return out;
  }

  function flattenBookmarks(nodes, folder, out) {
    if (!Array.isArray(nodes)) return;
    for (const n of nodes) {
      if (!n) continue;
      if (n.url && /^https?:\/\//i.test(n.url)) {
        out.push({
          url: n.url,
          title: (n.title || '').trim() || n.url,
          folder: folder || 'Chrome',
        });
      }
      if (Array.isArray(n.children) && n.children.length) {
        const nextFolder = (n.title || '').trim() || folder;
        flattenBookmarks(n.children, nextFolder, out);
      }
    }
  }

  async function collectBookmarks() {
    try {
      const tree = await chrome.bookmarks.getTree();
      const out = [];
      flattenBookmarks(tree, 'Chrome', out);
      return out;
    } catch (_) {
      return [];
    }
  }

  async function collectTabs() {
    try {
      const tabs = await chrome.tabs.query({});
      return (tabs || [])
        .filter((t) => t && t.url && /^https?:\/\//i.test(t.url))
        .map((t) => ({
          url: t.url,
          title: t.title || '',
          favicon: t.favIconUrl || '',
          pinned: !!t.pinned,
          active: !!t.active,
        }));
    } catch (_) {
      return [];
    }
  }

  async function collectShortcuts() {
    try {
      const sites = await chrome.topSites.get();
      return (sites || [])
        .filter((s) => s && s.url && /^https?:\/\//i.test(s.url))
        .slice(0, 12)
        .map((s) => ({
          url: s.url,
          title: (s.title || '').trim() || s.url,
        }));
    } catch (_) {
      return [];
    }
  }

  async function collectHistory() {
    try {
      const items = await chrome.history.search({
        text: '',
        startTime: 0,
        maxResults: 1000,
      });
      return (items || [])
        .filter((h) => h && h.url && /^https?:\/\//i.test(h.url))
        .map((h) => ({
          url: h.url,
          title: h.title || '',
        }));
    } catch (_) {
      return [];
    }
  }

  async function refreshPreviewCounts() {
    const [cookies, tabs, bookmarks, shortcuts] = await Promise.all([
      collectAllCookies(),
      collectTabs(),
      collectBookmarks(),
      collectShortcuts(),
    ]);
    els.cntCookies.textContent = String(cookies.length);
    els.cntTabs.textContent = String(tabs.length);
    els.cntBookmarks.textContent = String(bookmarks.length);
    els.cntShortcuts.textContent = String(shortcuts.length);
  }

  async function buildBundle() {
    const [cookies, tabs, bookmarks, shortcuts, history] = await Promise.all([
      els.optCookies.checked ? collectAllCookies() : Promise.resolve([]),
      els.optTabs.checked ? collectTabs() : Promise.resolve([]),
      els.optBookmarks.checked ? collectBookmarks() : Promise.resolve([]),
      els.optShortcuts.checked ? collectShortcuts() : Promise.resolve([]),
      els.optHistory.checked ? collectHistory() : Promise.resolve([]),
    ]);
    return {
      format: 'lumen-chrome-transfer',
      version: 1,
      exported_at: Date.now(),
      open_tabs: els.optTabs.checked,
      cookies,
      tabs,
      bookmarks,
      shortcuts,
      history,
    };
  }

  async function transferDirect() {
    if (!bridgePort || busy) return;
    setBusy(true);
    showResult('Сбор данных и перенос в Lumen Browser...');
    try {
      const bundle = await buildBundle();
      const r = await fetch(`http://127.0.0.1:${bridgePort}/lumen-bridge/import`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(bundle),
      });
      const d = await r.json();
      if (!r.ok || !d.ok) {
        showResult(d.error || 'Ошибка переноса в Lumen Browser', 'err');
        return;
      }
      const parts = [];
      if (d.cookies_applied || d.cookies_total) {
        parts.push(`куки: ${d.cookies_applied ?? d.cookies_total}`);
      }
      if (d.tabs_opened) parts.push(`вкладок: ${d.tabs_opened}`);
      if (d.bookmarks_imported) parts.push(`закладок: ${d.bookmarks_imported}`);
      if (d.shortcuts_imported) parts.push(`быстрых кнопок: ${d.shortcuts_imported}`);
      if (d.history_imported) parts.push(`история: ${d.history_imported}`);
      showResult(
        parts.length
          ? `Готово! Перенесено — ${parts.join(', ')}. Можно сразу открывать сайты в Lumen без повторного входа.`
          : 'Перенос завершён (все данные уже были в Lumen).',
        'ok'
      );
    } catch (err) {
      showResult('Не удалось отправить данные в Lumen Browser. Проверьте, что браузер открыт.', 'err');
      detectBridge();
    } finally {
      setBusy(false);
    }
  }

  async function exportToFile() {
    if (busy) return;
    setBusy(true);
    showResult('Подготовка файла переноса...');
    try {
      const bundle = await buildBundle();
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'lumen-chrome-transfer.json';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
      showResult(
        `Файл сохранён (${bundle.cookies.length} куки, ${bundle.bookmarks.length} закладок, ${bundle.tabs.length} вкладок). Загрузите его в Lumen Browser (Настройки → Мастер переноса).`,
        'ok'
      );
    } catch (_) {
      showResult('Не удалось сохранить файл переноса.', 'err');
    } finally {
      setBusy(false);
    }
  }

  els.btnRetry.addEventListener('click', detectBridge);
  els.btnTransfer.addEventListener('click', transferDirect);
  els.btnExportFile.addEventListener('click', exportToFile);

  detectBridge();
  refreshPreviewCounts();
})();
