(() => {
  const send = (payload) => {
    if (window.chrome && window.chrome.webview) {
      window.chrome.webview.postMessage(payload);
    }
  };

  const els = {
    bar: document.getElementById('chromeBar'),
    btnBack: document.getElementById('btnBack'),
    btnForward: document.getElementById('btnForward'),
    btnReload: document.getElementById('btnReload'),
    btnNewTab: document.getElementById('btnNewTab'),
    tabsWrap: document.getElementById('tabsWrap'),
    tabsStrip: document.getElementById('tabsStrip'),
    urlPill: document.getElementById('urlPill'),
    urlIcon: document.getElementById('urlIcon'),
    urlShort: document.getElementById('urlShort'),
    urlInput: document.getElementById('urlInput'),
    btnZoom: document.getElementById('btnZoom'),
    btnBookmark: document.getElementById('btnBookmark'),
    btnProxy: document.getElementById('btnProxy'),
    proxyDot: document.getElementById('proxyDot'),
    btnTools: document.getElementById('btnTools'),
    btnMenu: document.getElementById('btnMenu'),
    menuIcon: document.getElementById('menuIcon'),
    dlRing: document.getElementById('dlRing'),
    dlRingFg: document.getElementById('dlRingFg'),
    dlCount: document.getElementById('dlCount'),
    winMin: document.getElementById('winMin'),
    winMax: document.getElementById('winMax'),
    winClose: document.getElementById('winClose'),
  };

  let state = {
    theme: 'fluent',
    colorMode: 'dark',
    windowActive: true,
    maximized: false,
    activeTabId: null,
    tabs: [],
    activeDownloads: 0,
    downloadState: { activeCount: 0, progress: 0, hasRecent: false },
    proxy: { enabled: false, type: 'socks5', host: '', port: 1080, configured: false, activeHost: '', activeBypassed: false },
  };

  let urlExpanded = false;
  let queryTimer = null;

  // ---- Icon Rendering ----
  function refreshStaticIcons() {
    const t = state.theme;
    const I = window.LumenIcons.get;
    els.btnBack.innerHTML = I('back', t);
    els.btnForward.innerHTML = I('forward', t);
    const active = getActiveTab();
    els.btnReload.innerHTML = I(active && active.loading ? 'stop' : 'reload', t);
    els.btnNewTab.innerHTML = I('plus', t);
    els.btnTools.innerHTML = I('tools', t);
    const dl = state.downloadState || {};
    const dlActive = (dl.activeCount || 0) > 0 || !!dl.hasRecent;
    els.menuIcon.innerHTML = I(dlActive ? 'download' : 'menu', t);
    els.winMin.innerHTML = I('winMin', t);
    els.winMax.innerHTML = I(state.maximized ? 'winRestore' : 'winMax', t);
    els.winMax.title = state.maximized ? 'Restore' : 'Maximize';
    els.winClose.innerHTML = I('winClose', t);
  }

  function getActiveTab() {
    return state.tabs.find((x) => x.id === state.activeTabId) || state.tabs[0] || null;
  }

  // ---- Adaptive Tab Density Calculation ----
  function updateTabDensity() {
    const unpinned = state.tabs.filter((t) => !t.pinned);
    const pinnedCount = state.tabs.length - unpinned.length;

    // Shrink URL pill automatically when many tabs are open so tabs stay wide & legible
    els.bar.classList.remove('url-compact', 'url-mini');
    if (unpinned.length >= 11) {
      els.bar.classList.add('url-mini');
    } else if (unpinned.length >= 6) {
      els.bar.classList.add('url-compact');
    }

    const wrapW = els.tabsWrap.clientWidth || 400;
    const reserved = 32 + pinnedCount * 29;
    const avail = Math.max(40, wrapW - reserved);
    const count = Math.max(1, unpinned.length);
    const perTab = avail / count;

    if (perTab < 75 && !els.bar.classList.contains('url-mini')) {
      els.bar.classList.add('url-mini');
    } else if (perTab < 115 && !els.bar.classList.contains('url-mini')) {
      els.bar.classList.add('url-compact');
    }

    els.tabsStrip.classList.remove('density-compact', 'density-icon');
    if (perTab < 54) {
      els.tabsStrip.classList.add('density-icon');
    } else if (perTab < 96) {
      els.tabsStrip.classList.add('density-compact');
    }
  }

  const ro = new ResizeObserver(() => updateTabDensity());
  ro.observe(els.tabsWrap);

  // ---- Render Tabs ----
  function renderTabs() {
    const tTheme = state.theme;
    const I = window.LumenIcons.get;
    const frag = document.createDocumentFragment();

    state.tabs.forEach((tab, idx) => {
      const el = document.createElement('div');
      el.className = 'tab';
      el.setAttribute('role', 'tab');
      el.dataset.id = tab.id;
      el.dataset.index = String(idx);
      if (tab.id === state.activeTabId) el.classList.add('active');
      if (tab.pinned) el.classList.add('pinned');
      if (tab.sleeping) el.classList.add('sleeping');
      if (tab.private) el.classList.add('private');

      const tooltipParts = [tab.title || tab.displayUrl];
      if (tab.sleeping) tooltipParts.push('(Sleeping)');
      if (tab.private) tooltipParts.push('(Private)');
      el.title = tooltipParts.join(' ');

      // Icon / Favicon / Spinner
      const iconWrap = document.createElement('span');
      iconWrap.className = 'tab-icon';
      if (tab.loading) {
        const sp = document.createElement('span');
        sp.className = 'tab-spinner';
        iconWrap.appendChild(sp);
      } else if (tab.private && tab.internal) {
        iconWrap.innerHTML = I('private', tTheme);
      } else if (tab.favicon && !tab.internal) {
        const img = document.createElement('img');
        img.src = tab.favicon;
        img.alt = '';
        img.onerror = () => {
          iconWrap.innerHTML = I(tab.private ? 'private' : 'globe', tTheme);
        };
        iconWrap.appendChild(img);
      } else {
        let fallbackIcon = 'globe';
        if (tab.internal) {
          if (tab.url.startsWith('lumen://settings')) fallbackIcon = 'settings';
          else if (tab.url.startsWith('lumen://history')) fallbackIcon = 'history';
          else if (tab.url.startsWith('lumen://bookmarks')) fallbackIcon = 'star';
          else if (tab.url.startsWith('lumen://downloads')) fallbackIcon = 'download';
          else fallbackIcon = 'search';
        }
        iconWrap.innerHTML = I(fallbackIcon, tTheme);
      }
      el.appendChild(iconWrap);

      // Title
      const titleEl = document.createElement('span');
      titleEl.className = 'tab-title';
      titleEl.textContent = tab.title || tab.displayUrl || 'New Tab';
      el.appendChild(titleEl);

      // Audio / Mute badge
      if (tab.playingAudio || tab.muted) {
        const audioBtn = document.createElement('button');
        audioBtn.className = 'tab-audio';
        audioBtn.title = tab.muted ? 'Unmute tab' : 'Mute tab';
        audioBtn.innerHTML = I(tab.muted ? 'muted' : 'audio', tTheme);
        audioBtn.addEventListener('mousedown', (e) => e.stopPropagation());
        audioBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          send({ action: 'toggle_mute', tabId: tab.id });
        });
        el.appendChild(audioBtn);
      }

      // Close button
      const closeBtn = document.createElement('button');
      closeBtn.className = 'tab-close';
      closeBtn.title = 'Close Tab (Ctrl+W)';
      closeBtn.innerHTML = I('close', tTheme);
      closeBtn.addEventListener('mousedown', (e) => e.stopPropagation());
      closeBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        send({ action: 'close_tab', tabId: tab.id });
      });
      el.appendChild(closeBtn);

      // Tab pointer interactions: activate, middle-click close, drag-to-reorder
      el.addEventListener('mousedown', (e) => {
        if (e.button === 1) {
          e.preventDefault();
          send({ action: 'close_tab', tabId: tab.id });
          return;
        }
        if (e.button !== 0) return;
        e.stopPropagation();
        if (tab.id !== state.activeTabId) {
          send({ action: 'activate_tab', tabId: tab.id });
        }
        startTabDrag(e, el, tab, idx);
      });

      el.addEventListener('contextmenu', (e) => {
        e.preventDefault();
        e.stopPropagation();
        const rect = el.getBoundingClientRect();
        send({ action: 'open_tab_context', tabId: tab.id, x: Math.round(rect.left) });
      });

      frag.appendChild(el);
    });

    els.tabsStrip.innerHTML = '';
    els.tabsStrip.appendChild(frag);
    updateTabDensity();

    // Ensure active tab stays scrolled into view when >35 tabs exist
    const activeEl = els.tabsStrip.querySelector('.tab.active');
    if (activeEl) {
      activeEl.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
  }

  // ---- Smooth Pointer Drag-to-Reorder ----
  function startTabDrag(startEvt, tabEl, tab, origIndex) {
    const startX = startEvt.clientX;
    let dragging = false;
    let targetIndex = origIndex;

    const siblings = Array.from(els.tabsStrip.querySelectorAll('.tab'));
    const rects = siblings.map((s) => s.getBoundingClientRect());
    const pinCount = state.tabs.filter((t) => t.pinned).length;
    const minIdx = tab.pinned ? 0 : pinCount;
    const maxIdx = tab.pinned ? Math.max(0, pinCount - 1) : state.tabs.length - 1;

    function onMove(ev) {
      const dx = ev.clientX - startX;
      if (!dragging && Math.abs(dx) > 5) {
        dragging = true;
        tabEl.classList.add('dragging');
      }
      if (!dragging) return;
      tabEl.style.transform = `translateX(${dx}px)`;

      // Determine new index from pointer X
      let candidate = origIndex;
      for (let i = minIdx; i <= maxIdx; i++) {
        const r = rects[i];
        if (!r) continue;
        const mid = r.left + r.width / 2;
        if (ev.clientX < mid) {
          candidate = i;
          break;
        }
        candidate = i;
      }
      targetIndex = Math.max(minIdx, Math.min(maxIdx, candidate));
    }

    function onUp() {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      if (dragging) {
        tabEl.classList.remove('dragging');
        tabEl.style.transform = '';
        if (targetIndex !== origIndex) {
          send({ action: 'reorder_tab', tabId: tab.id, toIndex: targetIndex });
        }
      }
    }

    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }

  // ---- URL Pill Expand / Collapse ----
  function expandUrlBar() {
    const active = getActiveTab();
    urlExpanded = true;
    els.bar.classList.add('url-expanded');
    els.urlInput.value = active && !active.internal ? active.url : '';
    requestAnimationFrame(() => {
      els.urlInput.focus();
      els.urlInput.select();
      updateTabDensity();
    });
  }

  function collapseUrlBar(notifyOverlay = true) {
    if (!urlExpanded) return;
    urlExpanded = false;
    els.bar.classList.remove('url-expanded');
    els.urlInput.blur();
    if (notifyOverlay) send({ action: 'omnibox_close' });
    setTimeout(updateTabDensity, 190);
  }

  function getUrlAnchor() {
    const r = els.urlPill.getBoundingClientRect();
    return { x: Math.round(r.left), w: Math.round(r.width) };
  }

  els.urlPill.addEventListener('mousedown', (e) => {
    if (e.target.closest('button')) return;
    e.stopPropagation();
    if (!urlExpanded) {
      expandUrlBar();
    }
  });

  els.urlInput.addEventListener('input', () => {
    const q = els.urlInput.value;
    clearTimeout(queryTimer);
    queryTimer = setTimeout(() => {
      send({ action: 'omnibox_query', query: q, anchor: getUrlAnchor() });
    }, 45);
  });

  els.urlInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      const val = els.urlInput.value.trim();
      collapseUrlBar(true);
      if (val) send({ action: 'navigate', input: val });
    } else if (e.key === 'Escape') {
      e.preventDefault();
      collapseUrlBar(true);
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      send({ action: 'omnibox_key', key: e.key });
    }
  });

  els.urlInput.addEventListener('blur', () => {
    // Allow click on omnibox suggestion before collapsing
    setTimeout(() => {
      if (document.activeElement !== els.urlInput) {
        collapseUrlBar(false);
      }
    }, 160);
  });

  // ---- Horizontal Wheel Scroll for Overflowing Tabs ----
  els.tabsStrip.addEventListener('wheel', (e) => {
    if (Math.abs(e.deltaY) > 0) {
      e.preventDefault();
      els.tabsStrip.scrollLeft += e.deltaY;
    }
  }, { passive: false });

  // ---- Window Drag & Double-Click Maximize ----
  els.bar.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    if (e.target.closest('button, input, .tab, .url-pill')) return;
    if (e.detail === 2) {
      send({ action: 'toggle_maximize' });
    } else {
      send({ action: 'drag_window' });
    }
  });

  // Double-click empty tab strip space opens new tab? Keep drag-spacer for maximize (standard native behavior)
  // ---- Button Bindings ----
  document.querySelectorAll('[data-win]').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const cmd = btn.dataset.win;
      if (cmd === 'close') send({ action: 'close_window' });
      else if (cmd === 'min') send({ action: 'minimize' });
      else if (cmd === 'max') send({ action: 'toggle_maximize' });
    });
  });

  els.btnBack.addEventListener('click', () => send({ action: 'back' }));
  els.btnForward.addEventListener('click', () => send({ action: 'forward' }));
  els.btnReload.addEventListener('click', (e) => send({ action: 'reload', hard: e.shiftKey }));
  els.btnNewTab.addEventListener('click', () => send({ action: 'new_tab' }));
  els.btnBookmark.addEventListener('click', (e) => {
    e.stopPropagation();
    send({ action: 'toggle_bookmark' });
  });
  els.btnZoom.addEventListener('click', (e) => {
    e.stopPropagation();
    send({ action: 'zoom_reset' });
  });
  els.btnProxy.addEventListener('click', () => {
    const r = els.btnProxy.getBoundingClientRect();
    send({ action: 'open_proxy', anchor: { x: Math.round(r.left), w: Math.round(r.width) } });
  });
  els.btnTools.addEventListener('click', () => {
    const r = els.btnTools.getBoundingClientRect();
    send({ action: 'open_tools', anchor: { x: Math.round(r.left), w: Math.round(r.width) } });
  });
  els.btnMenu.addEventListener('click', () => {
    const dl = state.downloadState || {};
    if ((dl.activeCount || 0) > 0 || dl.hasRecent) {
      send({ action: 'open_downloads' });
    } else {
      send({ action: 'open_menu' });
    }
  });
  els.btnMenu.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    send({ action: 'open_menu' });
  });

  let _appliedAdaptiveKeys = [];
  function applyAdaptiveVars(adaptive) {
    const rootStyle = document.documentElement.style;
    for (const k of _appliedAdaptiveKeys) {
      rootStyle.removeProperty(k);
    }
    _appliedAdaptiveKeys = [];
    const oldFontStyle = document.getElementById('lumen-adaptive-font-style');
    if (oldFontStyle) oldFontStyle.remove();

    if (adaptive && adaptive.vars) {
      const hasVars = Object.keys(adaptive.vars).length > 0;
      document.documentElement.classList.toggle('adaptive-active', hasVars);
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
    } else {
      document.documentElement.classList.remove('adaptive-active');
    }
  }

  // ---- Render Full State ----
  function renderState() {
    document.documentElement.dataset.theme = state.theme;
    document.documentElement.dataset.mode = state.colorMode;
    applyAdaptiveVars(state.adaptiveTheme);
    els.bar.classList.toggle('window-inactive', !state.windowActive);
    refreshStaticIcons();
    renderTabs();

    const active = getActiveTab();
    els.btnBack.disabled = !(active && active.canGoBack);
    els.btnForward.disabled = !(active && active.canGoForward);

    const t = state.theme;
    const I = window.LumenIcons.get;

    if (active) {
      els.urlShort.textContent = active.displayUrl || 'google.com';
      els.urlPill.title = active.internal ? 'Search Google or enter URL (Ctrl+L)' : `${active.url} (Ctrl+L)`;
      els.urlPill.classList.toggle('is-loading', !!active.loading);
      els.urlPill.classList.toggle('is-secure', !!active.secure);
      els.urlPill.classList.toggle('is-private', !!active.private);

      if (active.private) {
        els.urlIcon.innerHTML = I('private', t);
      } else if (active.internal) {
        els.urlIcon.innerHTML = I('search', t);
      } else if (active.secure) {
        els.urlIcon.innerHTML = I('lock', t);
      } else {
        els.urlIcon.innerHTML = I('globe', t);
      }

      els.btnBookmark.style.display = active.internal ? 'none' : '';
      els.btnBookmark.classList.toggle('bookmarked', !!active.bookmarked);
      els.btnBookmark.innerHTML = I(active.bookmarked ? 'starFilled' : 'star', t);

      if (active.zoom && active.zoom !== 100) {
        els.btnZoom.hidden = false;
        els.btnZoom.textContent = `${active.zoom}%`;
      } else {
        els.btnZoom.hidden = true;
      }
    }

    const px = state.proxy || {};
    const pxActive = !!px.enabled && !!px.configured;
    const pxBypassed = pxActive && !!px.activeHost && !!px.activeBypassed;
    els.btnProxy.classList.toggle('is-active', pxActive && !pxBypassed);
    els.btnProxy.classList.toggle('is-bypassed', pxBypassed);
    els.proxyDot.hidden = !pxActive;
    els.btnProxy.querySelector('.proxy-icon').innerHTML = I(pxBypassed ? 'proxyBypass' : 'proxy', t);
    if (!px.configured) {
      els.btnProxy.title = 'Proxy (Not configured)';
    } else if (!pxActive) {
      els.btnProxy.title = `Proxy: Off (${String(px.type || 'socks5').toUpperCase()} ${px.host}:${px.port})`;
    } else if (pxBypassed) {
      els.btnProxy.title = `Proxy: Bypassed for ${px.activeHost}`;
    } else {
      els.btnProxy.title = `Proxy: Active (${String(px.type || 'socks5').toUpperCase()} ${px.host}:${px.port})`;
    }

    const dl = state.downloadState || {};
    const dlCount = dl.activeCount || 0;
    const dlMode = dlCount > 0 || !!dl.hasRecent;
    els.btnMenu.classList.toggle('is-downloading', dlMode);
    if (dlMode) {
      els.dlRing.hidden = false;
      const pct = Math.max(0, Math.min(100, Number(dl.progress ?? 100)));
      const circ = 59.69;
      els.dlRingFg.style.strokeDashoffset = String(circ - (circ * pct) / 100);
      if (dlCount > 0) {
        els.dlCount.hidden = false;
        els.dlCount.textContent = String(dlCount);
        els.btnMenu.title = `Downloads (${dlCount} active, ${pct}%) · Right-click for Menu`;
      } else {
        els.dlCount.hidden = true;
        els.btnMenu.title = 'Downloads (Click again or right-click for Menu)';
      }
    } else {
      els.dlRing.hidden = true;
      els.dlCount.hidden = true;
      els.btnMenu.title = 'Menu';
    }
  }

  // ---- Incoming Python Messages ----
  if (window.chrome && window.chrome.webview) {
    window.chrome.webview.addEventListener('message', (ev) => {
      const msg = ev.data;
      if (!msg || typeof msg !== 'object') return;
      if (msg.type === 'state') {
        state = { ...state, ...msg };
        renderState();
      } else if (msg.type === 'focus_url') {
        expandUrlBar();
      } else if (msg.type === 'collapse_url') {
        collapseUrlBar(false);
      }
    });
  }

  renderState();
})();
