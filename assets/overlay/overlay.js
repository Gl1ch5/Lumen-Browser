(() => {
  const send = (payload) => {
    if (window.chrome && window.chrome.webview) {
      window.chrome.webview.postMessage(payload);
    }
  };

  const root = document.getElementById('overlayRoot');
  let theme = 'fluent';
  let colorMode = 'dark';
  let currentMode = null;

  // Omnibox state
  let omniItems = [];
  let omniIdx = -1;
  let omniAbort = null;

  let _appliedAdaptiveKeys = [];
  function applyTheme(t, m, adaptive) {
    theme = t || 'fluent';
    colorMode = m || 'dark';
    document.documentElement.dataset.theme = theme;
    document.documentElement.dataset.mode = colorMode;
    const rootStyle = document.documentElement.style;
    for (const k of _appliedAdaptiveKeys) {
      rootStyle.removeProperty(k);
    }
    _appliedAdaptiveKeys = [];
    const oldFontStyle = document.getElementById('lumen-adaptive-font-style');
    if (oldFontStyle) oldFontStyle.remove();

    if (adaptive && adaptive.vars) {
      for (const [k, v] of Object.entries(adaptive.vars)) {
        rootStyle.setProperty(k, String(v));
        _appliedAdaptiveKeys.push(k);
      }
      if (adaptive.fontFamily) {
        const cssParts = [];
        for (const href of (adaptive.fontLinks || [])) {
          if (/^https?:\/\//i.test(href)) cssParts.push(`@import url("${href}");`);
        }
        for (const face of (adaptive.fontFaces || [])) {
          cssParts.push(String(face));
        }
        if (cssParts.length) {
          const st = document.createElement('style');
          st.id = 'lumen-adaptive-font-style';
          st.textContent = cssParts.join('\n');
          document.head.appendChild(st);
        }
        rootStyle.setProperty('--font-family', adaptive.fontFamily);
        _appliedAdaptiveKeys.push('--font-family');
      }
    }
  }

  let _lastModsCss = '';
  function applyModsCss(css) {
    const next = String(css || '');
    if (next === _lastModsCss) return;
    _lastModsCss = next;
    let el = document.getElementById('lumen-ui-mods');
    if (!next) {
      if (el) el.remove();
      return;
    }
    if (!el) {
      el = document.createElement('style');
      el.id = 'lumen-ui-mods';
      document.head.appendChild(el);
    }
    el.textContent = next;
  }

  function syncHeight(extra = 2) {
    requestAnimationFrame(() => {
      let contentH = 0;
      if (root.children.length === 1) {
        contentH = Math.ceil(root.firstElementChild.getBoundingClientRect().height) + 2;
      } else if (root.children.length > 1) {
        let sum = 0;
        for (const ch of root.children) {
          sum += ch.getBoundingClientRect().height;
        }
        contentH = Math.ceil(sum) + 4;
      } else {
        contentH = Math.ceil(root.scrollHeight);
      }
      const h = Math.max(40, contentH + extra);
      send({ action: 'resize', height: h });
    });
  }
  function escHtml(s) {
    return String(s || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function fmtBytes(b) {
    if (!b || b <= 0) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB'];
    let i = 0;
    let v = b;
    while (v >= 1024 && i < units.length - 1) {
      v /= 1024;
      i++;
    }
    return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
  }

  // ---- 1. Browser Menu ----
  function renderMenu(data) {
    const I = (name) => window.LumenIcons.get(name, theme);
    const t = (k, f) => (window.LumenI18n ? window.LumenI18n.t(k, f) : (f || k));
    const zoom = data.zoom || 100;
    const tel = data.telemetry || {};
    const themeLabel = theme === 'fluent' ? 'Fluent UI' : theme === 'oneui' ? 'One UI' : 'macOS';
    const modeLabel = colorMode === 'dark' ? t('menu.dark', 'Тёмная') : t('menu.light', 'Светлая');
    const updBtn = data.updateAvailable
      ? `<button class="menu-item" data-cmd="updates"><span class="menu-icon">${I('download')}</span><span class="menu-label">${escHtml(t('menu.update', 'Доступно обновление'))} (v${escHtml(data.latestVersion || '')})</span><span class="menu-sub">${escHtml(t('menu.install', 'Установить'))}</span></button><div class="menu-sep"></div>`
      : '';
    root.innerHTML = `
      <div class="menu-list">
        ${updBtn}
        <button class="menu-item" data-cmd="new_tab"><span class="menu-icon">${I('plus')}</span><span class="menu-label">${escHtml(t('menu.new_tab', 'Новая вкладка'))}</span><span class="menu-sub">Ctrl+T</span></button>
        <button class="menu-item" data-cmd="new_window"><span class="menu-icon">${I('theme')}</span><span class="menu-label">${escHtml(t('menu.new_window', 'Новое окно'))}</span><span class="menu-sub">Ctrl+N</span></button>
        <button class="menu-item" data-cmd="new_private_tab"><span class="menu-icon">${I('private')}</span><span class="menu-label">${escHtml(t('menu.new_private', 'Приватная вкладка'))}</span><span class="menu-sub">Ctrl+Shift+N</span></button>
        <div class="menu-sep"></div>
        <button class="menu-item" data-cmd="history"><span class="menu-icon">${I('history')}</span><span class="menu-label">${escHtml(t('menu.history', 'История'))}</span><span class="menu-sub">Ctrl+H</span></button>
        <button class="menu-item" data-cmd="bookmarks"><span class="menu-icon">${I('star')}</span><span class="menu-label">${escHtml(t('menu.bookmarks', 'Закладки'))}</span><span class="menu-sub">Ctrl+B</span></button>
        <button class="menu-item" data-cmd="downloads"><span class="menu-icon">${I('download')}</span><span class="menu-label">${escHtml(t('menu.downloads', 'Загрузки'))}</span><span class="menu-sub">Ctrl+J</span></button>
        <button class="menu-item" data-cmd="passwords"><span class="menu-icon">${I('lock')}</span><span class="menu-label">${escHtml(t('menu.passwords', 'Пароли'))}</span><span class="menu-sub">Ctrl+Shift+P</span></button>
        <button class="menu-item" data-cmd="reading_list"><span class="menu-icon">${I('folder')}</span><span class="menu-label">${escHtml(t('menu.reading', 'Список для чтения'))}</span></button>
        <button class="menu-item" data-cmd="tab_search"><span class="menu-icon">${I('search')}</span><span class="menu-label">${escHtml(t('menu.tab_search', 'Поиск вкладок'))}</span><span class="menu-sub">Ctrl+Shift+A</span></button>
        <div class="menu-sep"></div>
        <div class="zoom-row">
          <span>${escHtml(t('menu.zoom', 'Масштаб'))}</span>
          <div class="zoom-controls">
            <button class="mini-btn" data-cmd="zoom_out">-</button>
            <button class="mini-btn" data-cmd="zoom_reset" id="menuZoomVal">${zoom}%</button>
            <button class="mini-btn" data-cmd="zoom_in">+</button>
          </div>
        </div>
        <button class="menu-item" data-cmd="find"><span class="menu-icon">${I('search')}</span><span class="menu-label">${escHtml(t('menu.find', 'Найти на странице'))}</span><span class="menu-sub">Ctrl+F</span></button>
        <button class="menu-item" data-cmd="print"><span class="menu-icon">${I('folder')}</span><span class="menu-label">${escHtml(t('menu.print', 'Печать / PDF'))}</span><span class="menu-sub">Ctrl+P</span></button>
        <button class="menu-item" data-cmd="taskmanager"><span class="menu-icon">${I('shield')}</span><span class="menu-label">${escHtml(t('menu.taskmanager', 'Диспетчер задач'))}</span><span class="menu-sub">Shift+Esc</span></button>
        <div class="menu-sep"></div>
        <button class="menu-item" data-cmd="switch_theme"><span class="menu-icon">${I('theme')}</span><span class="menu-label">${escHtml(t('menu.style', 'Стиль'))}: ${themeLabel}</span><span class="menu-sub">${escHtml(t('menu.switch', 'Сменить'))}</span></button>
        <button class="menu-item" data-cmd="switch_color_mode"><span class="menu-icon">${I('sun')}</span><span class="menu-label">${escHtml(t('menu.theme', 'Тема'))}: ${modeLabel}</span><span class="menu-sub">${escHtml(t('menu.toggle', 'Перекл.'))}</span></button>
        <div class="menu-sep"></div>
        <div class="ram-footer">
          <span>RAM ${tel.total_mb || 0} MB</span>
          <button class="mini-btn" data-cmd="free_memory">${escHtml(t('menu.ram_free', 'Сбросить'))}</button>
        </div>
        <button class="menu-item" data-cmd="settings"><span class="menu-icon">${I('settings')}</span><span class="menu-label">${escHtml(t('menu.settings', 'Настройки'))}</span><span class="menu-sub">Ctrl+,</span></button>
      </div>
    `;

    root.querySelectorAll('[data-cmd]').forEach((btn) => {
      btn.addEventListener('click', () => {
        send({ action: 'menu_cmd', cmd: btn.dataset.cmd });
      });
    });
    syncHeight();
  }

  // ---- 2. Tab Context Menu ----
  function renderTabContext(data) {
    const I = (name) => window.LumenIcons.get(name, theme);
    const tab = data.tab || {};
    const canReopen = !!data.canReopen;
    const canDetach = data.canDetach !== false;

    root.innerHTML = `
      <div class="menu-list">
        <button class="menu-item" data-tcmd="reload"><span class="menu-icon">${I('reload')}</span><span class="menu-label">Reload</span></button>
        <button class="menu-item" data-tcmd="duplicate"><span class="menu-icon">${I('plus')}</span><span class="menu-label">Duplicate Tab</span></button>
        <button class="menu-item" data-tcmd="detach" ${canDetach ? '' : 'disabled'}><span class="menu-icon">${I('theme')}</span><span class="menu-label">Move to New Window</span></button>
        <button class="menu-item" data-tcmd="pin"><span class="menu-icon">${I('pin')}</span><span class="menu-label">${tab.pinned ? 'Unpin Tab' : 'Pin Tab'}</span></button>
        <button class="menu-item" data-tcmd="mute"><span class="menu-icon">${I(tab.muted ? 'audio' : 'muted')}</span><span class="menu-label">${tab.muted ? 'Unmute Tab' : 'Mute Tab'}</span></button>
        <button class="menu-item" data-tcmd="sleep"><span class="menu-icon">${I('sleep')}</span><span class="menu-label">Sleep Tab (Free RAM)</span></button>
        <div class="menu-sep"></div>
        <button class="menu-item" data-tcmd="reopen_closed" ${canReopen ? '' : 'disabled'}><span class="menu-icon">${I('history')}</span><span class="menu-label">Reopen Closed Tab</span></button>
        <button class="menu-item" data-tcmd="close_others"><span class="menu-icon">${I('close')}</span><span class="menu-label">Close Other Tabs</span></button>
        <button class="menu-item" data-tcmd="close_right"><span class="menu-icon">${I('forward')}</span><span class="menu-label">Close Tabs to Right</span></button>
        <div class="menu-sep"></div>
        <button class="menu-item danger" data-tcmd="close"><span class="menu-icon">${I('trash')}</span><span class="menu-label">Close Tab</span></button>
      </div>
    `;
    root.querySelectorAll('[data-tcmd]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (btn.disabled) return;
        send({ action: 'tab_cmd', cmd: btn.dataset.tcmd, tabId: tab.id });
      });
    });
    syncHeight();
  }

  // ---- 3. Omnibox Suggestions ----
  async function loadOmnibox(query) {
    const q = (query || '').trim();
    if (!q) {
      send({ action: 'dismiss' });
      return;
    }
    if (omniAbort) omniAbort.abort();
    omniAbort = new AbortController();

    try {
      const resp = await fetch(`/api/suggest?q=${encodeURIComponent(q)}`, { signal: omniAbort.signal });
      const data = await resp.json();
      const items = [];
      items.push({
        type: 'direct',
        title: q,
        subtitle: data.direct_url || q,
        target: q,
      });
      (data.local || []).forEach((x) => {
        items.push({
          type: x.type,
          title: x.title || x.url,
          subtitle: x.url,
          target: x.url,
        });
      });
      (data.remote || []).forEach((x) => {
        if (x.text.toLowerCase() !== q.toLowerCase()) {
          items.push({
            type: 'search',
            title: x.text,
            subtitle: 'Google Search',
            target: x.text,
          });
        }
      });
      omniItems = items.slice(0, 8);
      omniIdx = 0;
      renderOmniboxList();
    } catch (e) {
      // aborted or offline
    }
  }

  function renderOmniboxList() {
    const I = (name) => window.LumenIcons.get(name, theme);
    const list = document.createElement('div');
    list.className = 'menu-list';

    omniItems.forEach((item, idx) => {
      const btn = document.createElement('button');
      btn.className = 'suggest-item' + (idx === omniIdx ? ' selected' : '');
      const iconName = item.type === 'bookmark' ? 'starFilled' : item.type === 'history' ? 'history' : item.type === 'direct' ? 'globe' : 'search';
      btn.innerHTML = `
        <span class="menu-icon">${I(iconName)}</span>
        <span class="suggest-text">
          <span class="suggest-title">${escHtml(item.title)}</span>
          <span class="suggest-url">${escHtml(item.subtitle)}</span>
        </span>
      `;
      btn.addEventListener('mousedown', (e) => {
        e.preventDefault();
        send({ action: 'navigate', url: item.target });
      });
      list.appendChild(btn);
    });

    root.innerHTML = '';
    root.appendChild(list);
    syncHeight();
  }

  // ---- 4. Downloads Quick Popover ----
  function renderDownloads(items) {
    const t = (k, f) => (window.LumenI18n ? window.LumenI18n.t(k, f) : (f || k));
    const listHtml = !items || !items.length
      ? `<div class="dl-empty">${escHtml(t('dl.empty', 'Загрузок пока нет'))}</div>`
      : items.slice(0, 6).map((d) => {
          const pct = d.total_bytes > 0 ? Math.min(100, Math.round((d.received_bytes / d.total_bytes) * 100)) : (d.state === 'completed' ? 100 : 0);
          const speedTxt = d.state === 'in_progress' && d.speed_bps > 0
            ? ` · ${fmtBytes(d.speed_bps)}/s${d.eta_sec ? ` · ${d.eta_sec}s` : ''}`
            : '';
          const statusText = d.state === 'completed'
            ? fmtBytes(d.total_bytes || d.received_bytes)
            : d.state === 'in_progress'
              ? `${fmtBytes(d.received_bytes)}${d.total_bytes ? ' / ' + fmtBytes(d.total_bytes) : ''}${speedTxt}`
              : d.state === 'paused' ? t('dl.paused', 'Пауза') : t('dl.interrupted', 'Прервано');
          const previewBtn = d.previewable
            ? `<button class="mini-btn" data-dl="preview" data-id="${escHtml(d.id)}" data-path="${escHtml(d.filepath)}">${escHtml(t('dl.preview', 'Просмотр'))}</button>`
            : '';
          const actions = d.state === 'in_progress'
            ? `<button class="mini-btn" data-dl="pause" data-id="${escHtml(d.id)}">${escHtml(t('dl.pause', 'Пауза'))}</button>
               <button class="mini-btn" data-dl="cancel" data-id="${escHtml(d.id)}">${escHtml(t('dl.cancel', 'Отмена'))}</button>`
            : d.state === 'paused'
              ? `<button class="mini-btn" data-dl="resume" data-id="${escHtml(d.id)}">${escHtml(t('dl.resume', 'Продолжить'))}</button>
                 <button class="mini-btn" data-dl="cancel" data-id="${escHtml(d.id)}">${escHtml(t('dl.cancel', 'Отмена'))}</button>`
              : d.state === 'interrupted'
                ? `<button class="mini-btn" data-dl="retry" data-id="${escHtml(d.id)}" data-url="${escHtml(d.url || '')}">${escHtml(t('dl.retry', 'Повторить'))}</button>`
                : `${previewBtn}
                   <button class="mini-btn" data-dl="open" data-id="${escHtml(d.id)}" data-path="${escHtml(d.filepath)}">${escHtml(t('dl.open', 'Открыть'))}</button>
                   <button class="mini-btn" data-dl="reveal" data-id="${escHtml(d.id)}" data-path="${escHtml(d.filepath)}">${escHtml(t('dl.folder', 'Папка'))}</button>`;
          return `
            <div class="dl-item">
              <div class="dl-top">
                <span class="dl-name" title="${escHtml(d.filename)}">${escHtml(d.filename)}</span>
                <span class="dl-meta">${escHtml(statusText)}</span>
              </div>
              ${d.state === 'in_progress' || d.state === 'paused' ? `<div class="dl-progress"><div class="dl-progress-fill" style="width:${pct}%"></div></div>` : ''}
              <div class="dl-actions">${actions}</div>
            </div>
          `;
        }).join('');

    root.innerHTML = `
      <div class="dl-popover">
        <div class="dl-header">
          <span>${escHtml(t('dl.title', 'Загрузки'))}</span>
          <div class="dl-head-actions">
            <button class="dl-link" id="switchMenuFromDl">${escHtml(t('menu.settings', 'Меню') === 'Настройки' ? 'Меню' : 'Menu')}</button>
            <button class="dl-link" id="openAllDownloads">${escHtml(t('dl.filter_all', 'Все'))}</button>
          </div>
        </div>
        <div class="dl-list">${listHtml}</div>
      </div>
    `;

    document.getElementById('switchMenuFromDl').addEventListener('click', () => {
      send({ action: 'switch_to_menu' });
    });
    document.getElementById('openAllDownloads').addEventListener('click', () => {
      send({ action: 'menu_cmd', cmd: 'downloads' });
    });
    root.querySelectorAll('[data-dl]').forEach((btn) => {
      btn.addEventListener('click', () => {
        send({
          action: 'download_cmd',
          cmd: btn.dataset.dl,
          id: btn.dataset.id,
          filepath: btn.dataset.path || '',
          url: btn.dataset.url || '',
        });
      });
    });
    syncHeight();
  }

  // ---- 5. Find in Page ----
  function renderFind() {
    const I = (name) => window.LumenIcons.get(name, theme);
    root.innerHTML = `
      <div class="find-bar">
        <input id="findInput" class="find-input" type="text" placeholder="Find in page..." autocomplete="off" />
        <span id="findCount" class="find-count"></span>
        <button id="findPrev" class="find-btn" title="Previous (Shift+Enter)">${I('up')}</button>
        <button id="findNext" class="find-btn" title="Next (Enter)">${I('down')}</button>
        <button id="findClose" class="find-btn" title="Close (Esc)">${I('close')}</button>
      </div>
    `;
    const input = document.getElementById('findInput');
    const trigger = (backwards = false) => {
      send({ action: 'find', query: input.value, backwards });
    };
    input.addEventListener('input', () => trigger(false));
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        trigger(e.shiftKey);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        send({ action: 'find', query: '' });
        send({ action: 'dismiss' });
      }
    });
    document.getElementById('findPrev').addEventListener('click', () => trigger(true));
    document.getElementById('findNext').addEventListener('click', () => trigger(false));
    document.getElementById('findClose').addEventListener('click', () => {
      send({ action: 'find', query: '' });
      send({ action: 'dismiss' });
    });
    syncHeight(0);
    setTimeout(() => input.focus(), 20);
  }

  // ---- 6. Proxy Quick Popover ----
  function renderProxy(data) {
    const t = (k, f) => (window.LumenI18n ? window.LumenI18n.t(k, f) : (f || k));
    const enabled = !!data.enabled;
    const configured = !!data.configured;
    const activeHost = data.activeHost || '';
    const activeWhitelisted = !!(data.activeWhitelisted ?? data.activeBypassed);
    const serverLabel = configured
      ? `${String(data.type || 'socks5').toUpperCase()} · ${data.host}:${data.port}`
      : (t('tools.proxy', 'Прокси') === 'Прокси' ? 'Прокси-сервер не настроен' : 'No proxy server configured');

    const siteBlock = activeHost ? `
      <div class="proxy-card">
        <span class="proxy-host-label" title="${escHtml(activeHost)}">${escHtml(activeHost)}</span>
        <span class="proxy-state-tag ${activeWhitelisted ? 'bypassed' : ''}">
          ${activeWhitelisted ? escHtml(t('tools.proxy_whitelisted', 'В белом списке')) : (!enabled || !configured ? escHtml(t('tools.proxy_direct', 'Напрямую')) : escHtml(t('tools.proxy_proxied', 'Через прокси')))}
        </span>
      </div>
    ` : '';

    const bypassBtn = activeHost ? `
      <button class="proxy-action-btn" id="btnToggleBypassHost">
        ${escHtml(activeWhitelisted ? t('tools.proxy_wl_remove', 'Удалить из белого списка прокси') : t('tools.proxy_wl_add', 'В белый список прокси'))} (${escHtml(activeHost)})
      </button>
    ` : '';

    root.innerHTML = `
      <div class="proxy-popover">
        <div class="proxy-head">
          <div class="proxy-title-group">
            <div class="proxy-title">${escHtml(t('tools.proxy', 'Прокси'))}</div>
            <div class="proxy-sub">${escHtml(serverLabel)}</div>
          </div>
          <button type="button" id="btnProxySwitch" class="proxy-switch ${enabled ? 'on' : ''}" role="switch" aria-checked="${enabled}" ${configured ? '' : 'title="Настройте прокси в параметрах"'}></button>
        </div>
        ${siteBlock}
        <div class="proxy-actions">
          ${bypassBtn}
          <button class="proxy-action-btn ${!configured ? 'primary' : ''}" id="btnOpenProxySettings">${escHtml(t('tools.proxy_settings', 'Настройки прокси'))}</button>
        </div>
      </div>
    `;

    document.getElementById('btnProxySwitch').addEventListener('click', () => {
      if (!configured) {
        send({ action: 'proxy_cmd', cmd: 'open_settings' });
        return;
      }
      send({ action: 'proxy_cmd', cmd: 'toggle_enabled' });
    });

    const bypassEl = document.getElementById('btnToggleBypassHost');
    if (bypassEl) {
      bypassEl.addEventListener('click', () => {
        send({ action: 'proxy_cmd', cmd: 'toggle_bypass_host', host: activeHost });
      });
    }

    document.getElementById('btnOpenProxySettings').addEventListener('click', () => {
      send({ action: 'proxy_cmd', cmd: 'open_settings' });
    });

    syncHeight(2);
  }

  // ---- 7. Tools & Built-in Extensions ----
  function renderTools(data) {
    const I = (name) => window.LumenIcons.get(name, theme);
    const t = (k, f) => (window.LumenI18n ? window.LumenI18n.t(k, f) : (f || k));
    const px = data.proxy || {};
    const tel = data.telemetry || {};
    const pxOn = !!px.enabled && !!px.configured;
    const pxSub = pxOn ? `${String(px.type || 'socks5').toUpperCase()} ${px.host}` : (px.configured ? 'Off' : 'Setup');
    const isExt = !data.internal;

    const toggleRow = (cmd, icon, label, on, sub = '') => `
      <button class="tool-toggle ${on ? 'on' : ''}" data-tool="${cmd}">
        <span class="tool-toggle-left">
          <span class="menu-icon">${I(icon)}</span>
          <span class="menu-label">${label}</span>
        </span>
        ${sub ? `<span class="menu-sub">${escHtml(sub)}</span>` : '<span class="mini-switch"></span>'}
      </button>
    `;

    const pxActive = !!px.enabled && !!px.configured;
    const pxHost = px.activeHost || '';
    const pxWhitelisted = !!pxHost && !!(px.activeWhitelisted ?? px.activeBypassed);
    const bypassLabel = pxWhitelisted
      ? t('tools.proxy_wl_remove', 'Удалить из белого списка прокси')
      : t('tools.proxy_wl_add', 'В белый список прокси');
    const bypassSub = !pxHost
      ? t('tools.proxy_site_only', 'Только на сайтах')
      : pxWhitelisted
        ? t('tools.proxy_whitelisted', 'В белом списке')
        : pxActive
          ? t('tools.proxy_proxied', 'Через прокси')
          : t('tools.proxy_direct', 'Напрямую');
    const bypassRow = `
        <button class="menu-item ${pxWhitelisted ? 'ctx-accent-item' : ''}" data-tool="toggle_bypass_host" ${pxHost ? '' : 'disabled'} title="${escHtml(pxHost)}">
          <span class="menu-icon">${I(pxWhitelisted ? 'proxyBypass' : 'proxy')}</span>
          <span class="menu-label">${escHtml(bypassLabel)}</span>
          <span class="menu-sub">${escHtml(bypassSub)}</span>
        </button>
    `;

    root.innerHTML = `
      <div class="tools-popover">
        ${toggleRow('toggle_adaptive', 'theme', t('tools.adaptive', 'Адаптивный цвет панели'), data.adaptive !== false)}
        ${toggleRow('toggle_auto_dark', 'sleep', t('tools.auto_dark', 'Авто-тёмная для сайтов'), data.autoDark !== false)}
        ${toggleRow('toggle_adaptive_font', 'settings', t('tools.site_font', 'Шрифт активного сайта'), !!data.adaptiveFont)}
        <div class="menu-sep"></div>
        ${toggleRow('toggle_sponsorblock', 'audio', t('tools.sponsorblock', 'YouTube SponsorBlock'), data.sponsorblock !== false)}
        ${toggleRow('toggle_adblock', 'shield', t('tools.adblock', 'Блокировка трекеров'), !!data.adblock)}
        ${toggleRow(px.configured ? 'toggle_proxy' : 'proxy_settings', 'proxy', t('tools.proxy', 'Прокси'), pxOn, pxSub)}
        ${bypassRow}
        <div class="menu-sep"></div>
        <button class="menu-item" data-tool="extract_cookies" ${isExt ? '' : 'disabled'}>
          <span class="menu-icon">${I('cookie')}</span>
          <span class="menu-label">${escHtml(t('tools.cookies', 'Cookie Extractor'))}</span>
          <span class="menu-sub">${isExt ? 'Inspect' : 'Site only'}</span>
        </button>
        <button class="menu-item" data-tool="unlock_copy" ${isExt ? '' : 'disabled'}>
          <span class="menu-icon">${I('unlock')}</span>
          <span class="menu-label">${escHtml(t('tools.unlock_copy', 'Разблокировать копирование'))}</span>
        </button>
        <button class="menu-item" data-tool="pip" ${isExt ? '' : 'disabled'}>
          <span class="menu-icon">${I('pip')}</span>
          <span class="menu-label">${escHtml(t('tools.pip', 'Картинка в картинке'))}</span>
        </button>
        <button class="menu-item" data-tool="reader_mode" ${isExt ? '' : 'disabled'}>
          <span class="menu-icon">${I('folder')}</span>
          <span class="menu-label">${escHtml(t('tools.reader', 'Режим чтения'))}</span>
        </button>
        <button class="menu-item" data-tool="add_reading_list" ${isExt ? '' : 'disabled'}>
          <span class="menu-icon">${I('star')}</span>
          <span class="menu-label">${escHtml(t('tools.save_reading', 'В список для чтения'))}</span>
        </button>
        <button class="menu-item" data-tool="screenshot">
          <span class="menu-icon">${I('image')}</span>
          <span class="menu-label">${escHtml(t('tools.screenshot', 'Скриншот страницы (PNG)'))}</span>
        </button>
        <div class="menu-sep"></div>
        <button class="menu-item" data-tool="passwords"><span class="menu-icon">${I('lock')}</span><span class="menu-label">${escHtml(t('tools.passwords', 'Менеджер паролей'))}</span></button>
        <button class="menu-item" data-tool="devtools"><span class="menu-icon">${I('settings')}</span><span class="menu-label">${escHtml(t('tools.devtools', 'Инструменты разработчика'))}</span><span class="menu-sub">F12</span></button>
        <button class="menu-item" data-tool="proxy_settings"><span class="menu-icon">${I('proxy')}</span><span class="menu-label">${escHtml(t('tools.proxy_settings', 'Настройки прокси'))}</span></button>
        <div class="ram-footer">
          <span>RAM ${tel.total_mb || 0} MB</span>
          <button class="mini-btn" data-tool="free_memory">${escHtml(t('tools.free_idle', 'Освободить'))}</button>
        </div>
      </div>
    `;

    root.querySelectorAll('[data-tool]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (btn.disabled) return;
        send({ action: 'tools_cmd', cmd: btn.dataset.tool, host: pxHost });
      });
    });
    syncHeight(2);
  }

  // ---- 8. Cookie Extractor ----
  function renderCookies(data) {
    const cookies = data.cookies || [];
    const host = data.host || 'Current site';
    const listHtml = !cookies.length
      ? '<div class="dl-empty">No cookies found for this site.</div>'
      : cookies.map((c, idx) => {
          const flags = [c.httpOnly ? 'HttpOnly' : '', c.secure ? 'Secure' : ''].filter(Boolean).join(' · ');
          return `
            <div class="cookie-row" data-cidx="${idx}" title="Click to copy value">
              <div class="cookie-top">
                <span class="cookie-name">${escHtml(c.name)}</span>
                <span class="cookie-flags">${escHtml(flags || 'Cookie')}</span>
              </div>
              <div class="cookie-val">${escHtml(c.value)}</div>
            </div>
          `;
        }).join('');

    root.innerHTML = `
      <div class="cookies-popover">
        <div class="cookies-header">
          <span class="cookies-title">${escHtml(host)} · ${cookies.length}</span>
          <button class="mini-btn" id="btnCookiesClear">Clear</button>
        </div>
        <div class="cookies-list">${listHtml}</div>
        <div id="cookieStatus" class="proxy-sub">Click a cookie to copy value</div>
        <div class="cookies-actions">
          <button class="proxy-action-btn primary" id="btnCopyJson" ${cookies.length ? '' : 'disabled'}>Copy JSON</button>
          <button class="proxy-action-btn" id="btnCopyNetscape" ${cookies.length ? '' : 'disabled'}>Copy cookies.txt</button>
        </div>
      </div>
    `;

    root.querySelectorAll('.cookie-row').forEach((row) => {
      row.addEventListener('click', () => {
        const c = cookies[Number(row.dataset.cidx)];
        if (c && navigator.clipboard) {
          navigator.clipboard.writeText(c.value || '').catch(() => {});
          const st = document.getElementById('cookieStatus');
          if (st) st.textContent = `Copied "${c.name}"`;
        }
      });
    });

    document.getElementById('btnCopyJson').addEventListener('click', () => {
      send({ action: 'tools_cmd', cmd: 'copy_cookies_json' });
    });
    document.getElementById('btnCopyNetscape').addEventListener('click', () => {
      send({ action: 'tools_cmd', cmd: 'copy_cookies_netscape' });
    });
    document.getElementById('btnCookiesClear').addEventListener('click', () => {
      send({ action: 'tools_cmd', cmd: 'clear_site_cookies' });
    });
    syncHeight(2);
  }

  // ---- 9. Save Password Prompt ----
  function renderPasswordSave(data) {
    const host = data.host || '';
    const origin = data.origin || '';
    const title = data.title || host;
    let shown = false;
    root.innerHTML = `
      <div class="proxy-popover">
        <div class="proxy-head">
          <div class="proxy-title-group">
            <div class="proxy-title">Сохранить пароль?</div>
            <div class="proxy-sub">${escHtml(host)} · DPAPI шифрование</div>
          </div>
        </div>
        <div style="display:flex;flex-direction:column;gap:6px;margin:8px 0">
          <input id="pwSaveUser" class="find-input" type="text" value="${escHtml(data.username || '')}" placeholder="Логин или email" style="width:100%;height:30px;padding:0 8px;border:1px solid var(--border-hairline);border-radius:6px" />
          <div style="display:flex;gap:6px">
            <input id="pwSavePass" class="find-input" type="password" value="${escHtml(data.password || '')}" placeholder="Пароль" style="flex:1;height:30px;padding:0 8px;border:1px solid var(--border-hairline);border-radius:6px" />
            <button type="button" id="pwToggleVis" class="mini-btn">Показать</button>
          </div>
        </div>
        <div class="cookies-actions">
          <button type="button" class="proxy-action-btn primary" id="pwDoSave">Сохранить</button>
          <button type="button" class="proxy-action-btn" id="pwNever">Никогда</button>
          <button type="button" class="proxy-action-btn" id="pwDismiss">Позже</button>
        </div>
      </div>
    `;
    const passIn = document.getElementById('pwSavePass');
    const visBtn = document.getElementById('pwToggleVis');
    visBtn.addEventListener('click', () => {
      shown = !shown;
      passIn.type = shown ? 'text' : 'password';
      visBtn.textContent = shown ? 'Скрыть' : 'Показать';
    });
    document.getElementById('pwDoSave').addEventListener('click', () => {
      send({
        action: 'password_cmd',
        cmd: 'save',
        origin,
        title,
        username: document.getElementById('pwSaveUser').value.trim(),
        password: passIn.value,
      });
    });
    document.getElementById('pwNever').addEventListener('click', () => {
      send({ action: 'password_cmd', cmd: 'never', origin });
    });
    document.getElementById('pwDismiss').addEventListener('click', () => {
      send({ action: 'dismiss' });
    });
    syncHeight(4);
  }

  // ---- 10. Tab Search (Ctrl+Shift+A) ----
  function renderTabSearch(initData) {
    root.innerHTML = `
      <div class="cookies-popover">
        <div class="cookies-header" style="gap:6px">
          <input id="tabSearchInput" class="find-input" type="text" placeholder="Поиск по открытым и закрытым вкладкам..." style="flex:1;height:30px;padding:0 8px;border:1px solid var(--border-hairline);border-radius:6px" />
        </div>
        <div id="tabSearchList" class="cookies-list" style="max-height:320px"></div>
      </div>
    `;
    const input = document.getElementById('tabSearchInput');
    const listEl = document.getElementById('tabSearchList');

    function draw(data) {
      const openTabs = (data && data.open) || [];
      const closedTabs = (data && data.closed) || [];
      const parts = [];
      if (openTabs.length) {
        parts.push('<div class="proxy-sub" style="padding:4px 6px">Открытые вкладки</div>');
        openTabs.forEach((t) => {
          const tag = t.active ? 'Активна' : (t.discarded ? 'Выгружена' : (t.sleeping ? 'Спит' : ''));
          parts.push(`
            <button class="suggest-item" data-ts-tab="${escHtml(t.tabId)}" data-ts-win="${t.windowIndex || 0}">
              <span class="suggest-text">
                <span class="suggest-title">${escHtml(t.title || t.url)}</span>
                <span class="suggest-url">${escHtml(t.url)}${tag ? ' · ' + tag : ''}</span>
              </span>
            </button>
          `);
        });
      }
      if (closedTabs.length) {
        parts.push('<div class="proxy-sub" style="padding:6px 6px 4px">Недавно закрытые</div>');
        closedTabs.forEach((c) => {
          parts.push(`
            <button class="suggest-item" data-ts-url="${escHtml(c.url)}">
              <span class="suggest-text">
                <span class="suggest-title">${escHtml(c.title || c.url)}</span>
                <span class="suggest-url">${escHtml(c.url)}</span>
              </span>
            </button>
          `);
        });
      }
      if (!parts.length) {
        parts.push('<div class="dl-empty">Ничего не найдено</div>');
      }
      listEl.innerHTML = parts.join('');
      listEl.querySelectorAll('[data-ts-tab]').forEach((b) => {
        b.addEventListener('click', () => {
          send({ action: 'tab_search_select', tabId: b.dataset.tsTab, windowIndex: Number(b.dataset.tsWin || 0) });
        });
      });
      listEl.querySelectorAll('[data-ts-url]').forEach((b) => {
        b.addEventListener('click', () => {
          send({ action: 'tab_search_select', url: b.dataset.tsUrl });
        });
      });
      syncHeight(4);
    }

    let tmr = null;
    input.addEventListener('input', () => {
      clearTimeout(tmr);
      tmr = setTimeout(async () => {
        try {
          const r = await fetch(`/api/tabs/search?q=${encodeURIComponent(input.value.trim())}`);
          draw(await r.json());
        } catch (_) {}
      }, 60);
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        send({ action: 'dismiss' });
      } else if (e.key === 'Enter') {
        const first = listEl.querySelector('.suggest-item');
        if (first) first.click();
      }
    });

    draw(initData || { open: [], closed: [] });
    setTimeout(() => input.focus(), 20);
  }

  // ---- Incoming Python Messages ----
  if (window.chrome && window.chrome.webview) {
    window.chrome.webview.addEventListener('message', (ev) => {
      const msg = ev.data;
      if (!msg || typeof msg !== 'object') return;
      if (msg.type === 'open') {
        if (msg.lang && window.LumenI18n) window.LumenI18n.setLang(msg.lang);
        applyTheme(msg.theme, msg.colorMode, msg.adaptiveTheme);
        applyModsCss(msg.modsCss);
        currentMode = msg.mode;
        if (msg.mode === 'menu') renderMenu(msg.data || {});
        else if (msg.mode === 'tab_context') renderTabContext(msg.data || {});
        else if (msg.mode === 'omnibox') loadOmnibox((msg.data || {}).query || '');
        else if (msg.mode === 'downloads') renderDownloads((msg.data || {}).items || []);
        else if (msg.mode === 'find') renderFind();
        else if (msg.mode === 'proxy') renderProxy(msg.data || {});
        else if (msg.mode === 'tools') renderTools(msg.data || {});
        else if (msg.mode === 'cookies') renderCookies(msg.data || {});
        else if (msg.mode === 'password_save') renderPasswordSave(msg.data || {});
        else if (msg.mode === 'tab_search') renderTabSearch(msg.data || {});
        else if (msg.mode === 'page_context' && window.LumenContextMenu) {
          window.LumenContextMenu.render(root, msg.data || {}, theme, send, syncHeight);
        }
      } else if (msg.type === 'tools_update' && currentMode === 'tools') {
        applyTheme(theme, colorMode, msg.adaptiveTheme);
        renderTools(msg);
      } else if (msg.type === 'cookies_copied' && currentMode === 'cookies') {
        const st = document.getElementById('cookieStatus');
        if (st) st.textContent = `Copied ${msg.count || 0} cookies (${msg.fmt === 'netscape' ? 'cookies.txt' : 'JSON'})`;
      } else if (msg.type === 'proxy_update' && currentMode === 'proxy') {
        renderProxy(msg);
      } else if (msg.type === 'omnibox_query') {
        if (currentMode === 'omnibox') loadOmnibox(msg.query || '');
      } else if (msg.type === 'omnibox_key') {
        if (currentMode === 'omnibox' && omniItems.length) {
          if (msg.key === 'ArrowDown') omniIdx = (omniIdx + 1) % omniItems.length;
          else if (msg.key === 'ArrowUp') omniIdx = (omniIdx - 1 + omniItems.length) % omniItems.length;
          renderOmniboxList();
          const cur = omniItems[omniIdx];
          if (cur && cur.target) {
            send({ action: 'omnibox_preview', text: cur.target });
          }
        }
      } else if (msg.type === 'downloads_update' && currentMode === 'downloads') {
        renderDownloads(msg.items || []);
      } else if (msg.type === 'zoom_update') {
        const el = document.getElementById('menuZoomVal');
        if (el) el.textContent = `${msg.zoom}%`;
      } else if (msg.type === 'find_result') {
        const el = document.getElementById('findCount');
        if (el) el.textContent = msg.count > 0 ? `${msg.count}` : '0';
      }
    });
  }
})();
