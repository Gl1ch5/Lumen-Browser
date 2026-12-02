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
  let isDraggingTab = false;
  let lastStaticIconKey = '';
  let lastUrlMode = '';
  let lastTabDensity = '';
  const tabNodes = new Map();

  // ---- Icon Rendering (cached to prevent SVG thrashing) ----
  function refreshStaticIcons() {
    const t = state.theme;
    const active = getActiveTab();
    const loading = !!(active && active.loading);
    const dl = state.downloadState || {};
    const dlActive = (dl.activeCount || 0) > 0 || !!dl.hasRecent;
    const key = `${t}|${loading ? 1 : 0}|${dlActive ? 1 : 0}|${state.maximized ? 1 : 0}`;
    if (key === lastStaticIconKey) return;
    lastStaticIconKey = key;

    const I = window.LumenIcons.get;
    els.btnBack.innerHTML = I('back', t);
    els.btnForward.innerHTML = I('forward', t);
    els.btnReload.innerHTML = I(loading ? 'stop' : 'reload', t);
    els.btnNewTab.innerHTML = I('plus', t);
    els.btnTools.innerHTML = I('tools', t);
    els.menuIcon.innerHTML = I(dlActive ? 'download' : 'menu', t);
    els.winMin.innerHTML = I('winMin', t);
    els.winMax.innerHTML = I(state.maximized ? 'winRestore' : 'winMax', t);
    els.winMax.title = state.maximized ? 'Restore' : 'Maximize';
    els.winClose.innerHTML = I('winClose', t);
  }

  function getActiveTab() {
    return state.tabs.find((x) => x.id === state.activeTabId) || state.tabs[0] || null;
  }

  // ---- Adaptive Tab Density Calculation (purely analytical from bar width -> zero oscillation) ----
  function updateTabDensity() {
    const unpinned = state.tabs.filter((t) => !t.pinned);
    const pinnedCount = state.tabs.length - unpinned.length;
    const count = Math.max(1, unpinned.length);

    const barW = els.bar.clientWidth || window.innerWidth || 960;
    const winCtrlW = state.theme === 'macos' ? 50 : state.theme === 'oneui' ? 82 : 110;
    const fixedOverhead = 76 + 52 + winCtrlW + 32;
    const reservedTabs = 30 + pinnedCount * 29;
    const basePillW = urlExpanded
      ? Math.min(480, Math.max(280, barW * 0.42))
      : Math.min(220, Math.max(140, barW * 0.19));

    const baseAvail = Math.max(40, barW - fixedOverhead - basePillW - reservedTabs);
    const basePerTab = baseAvail / count;

    let urlMode = 'normal';
    if (unpinned.length >= 12 || basePerTab < 68) {
      urlMode = 'mini';
    } else if (unpinned.length >= 7 || basePerTab < 108) {
      urlMode = 'compact';
    }

    if (urlMode !== lastUrlMode) {
      lastUrlMode = urlMode;
      els.bar.classList.toggle('url-compact', urlMode === 'compact');
      els.bar.classList.toggle('url-mini', urlMode === 'mini');
    }

    const effPillW = urlExpanded
      ? Math.min(480, Math.max(280, barW * 0.42))
      : urlMode === 'mini'
        ? Math.min(106, Math.max(76, barW * 0.09))
        : urlMode === 'compact'
          ? Math.min(138, Math.max(96, barW * 0.115))
          : basePillW;

    const effAvail = Math.max(40, barW - fixedOverhead - effPillW - reservedTabs);
    const effPerTab = effAvail / count;

    let density = 'normal';
    if (effPerTab < 38) {
      density = 'icon';
    } else if (effPerTab < 82) {
      density = 'compact';
    }

    if (density !== lastTabDensity) {
      lastTabDensity = density;
      els.tabsStrip.classList.toggle('density-compact', density === 'compact');
      els.tabsStrip.classList.toggle('density-icon', density === 'icon');
    }
  }

  // Observe total bar width (NOT tabsWrap) so .url-pill width transitions never cause feedback jitter
  const ro = new ResizeObserver(() => updateTabDensity());
  ro.observe(els.bar);

  // ---- Keyed In-Place Tab Rendering (zero DOM wipe / zero favicon flicker) ----
  function createTabNode(tabId) {
    const el = document.createElement('div');
    el.className = 'tab';
    el.setAttribute('role', 'tab');
    el.dataset.id = tabId;

    const iconWrap = document.createElement('span');
    iconWrap.className = 'tab-icon';
    el.appendChild(iconWrap);

    const titleEl = document.createElement('span');
    titleEl.className = 'tab-title';
    el.appendChild(titleEl);

    const closeBtn = document.createElement('button');
    closeBtn.className = 'tab-close';
    closeBtn.title = 'Close Tab (Ctrl+W)';
    closeBtn.addEventListener('mousedown', (e) => e.stopPropagation());
    closeBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      send({ action: 'close_tab', tabId });
    });
    el.appendChild(closeBtn);

    el.addEventListener('mousedown', (e) => {
      if (e.button === 1) {
        e.preventDefault();
        send({ action: 'close_tab', tabId });
        return;
      }
      if (e.button !== 0) return;
      e.stopPropagation();
      const idx = state.tabs.findIndex((t) => t.id === tabId);
      const tab = idx >= 0 ? state.tabs[idx] : null;
      if (!tab) return;
      if (tab.id !== state.activeTabId) {
        send({ action: 'activate_tab', tabId: tab.id });
      }
      startTabDrag(e, el, tab, idx);
    });

    el.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      e.stopPropagation();
      const rect = el.getBoundingClientRect();
      send({ action: 'open_tab_context', tabId, x: Math.round(rect.left) });
    });

    const rec = {
      el,
      iconWrap,
      titleEl,
      closeBtn,
      audioBtn: null,
      iconSig: '',
      closeTheme: '',
      audioSig: '',
    };
    tabNodes.set(tabId, rec);
    return rec;
  }

  function updateTabNode(rec, tab, idx, tTheme, I) {
    const { el, iconWrap, titleEl, closeBtn } = rec;
    el.dataset.index = String(idx);
    el.classList.toggle('active', tab.id === state.activeTabId);
    el.classList.toggle('pinned', !!tab.pinned);
    el.classList.toggle('sleeping', !!tab.sleeping);
    el.classList.toggle('private', !!tab.private);

    const tooltipParts = [tab.title || tab.displayUrl];
    if (tab.sleeping) tooltipParts.push('(Sleeping)');
    if (tab.private) tooltipParts.push('(Private)');
    const nextTooltip = tooltipParts.join(' ');
    if (el.title !== nextTooltip) el.title = nextTooltip;

    const nextTitle = tab.title || tab.displayUrl || 'New Tab';
    if (titleEl.textContent !== nextTitle) titleEl.textContent = nextTitle;

    // Update icon only if state changed
    let fallbackIcon = 'globe';
    if (tab.internal) {
      if (tab.url.startsWith('lumen://settings')) fallbackIcon = 'settings';
      else if (tab.url.startsWith('lumen://history')) fallbackIcon = 'history';
      else if (tab.url.startsWith('lumen://bookmarks')) fallbackIcon = 'star';
      else if (tab.url.startsWith('lumen://downloads')) fallbackIcon = 'download';
      else fallbackIcon = 'search';
    }
    const iconSig = tab.loading
      ? 'spin'
      : (tab.private && tab.internal)
        ? `priv:${tTheme}`
        : (tab.favicon && !tab.internal)
          ? `img:${tab.favicon}:${tab.private ? 1 : 0}:${tTheme}`
          : `svg:${fallbackIcon}:${tTheme}`;

    if (rec.iconSig !== iconSig) {
      rec.iconSig = iconSig;
      iconWrap.innerHTML = '';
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
        iconWrap.innerHTML = I(fallbackIcon, tTheme);
      }
    }

    // Audio / Mute badge
    const wantAudio = !!(tab.playingAudio || tab.muted);
    const audioSig = wantAudio ? `${tab.muted ? 'm' : 'a'}:${tTheme}` : '';
    if (rec.audioSig !== audioSig) {
      rec.audioSig = audioSig;
      if (wantAudio) {
        if (!rec.audioBtn) {
          const audioBtn = document.createElement('button');
          audioBtn.className = 'tab-audio';
          audioBtn.addEventListener('mousedown', (e) => e.stopPropagation());
          audioBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            send({ action: 'toggle_mute', tabId: tab.id });
          });
          rec.audioBtn = audioBtn;
          el.insertBefore(audioBtn, closeBtn);
        }
        rec.audioBtn.title = tab.muted ? 'Unmute tab' : 'Mute tab';
        rec.audioBtn.innerHTML = I(tab.muted ? 'muted' : 'audio', tTheme);
      } else if (rec.audioBtn) {
        rec.audioBtn.remove();
        rec.audioBtn = null;
      }
    }

    if (rec.closeTheme !== tTheme) {
      rec.closeTheme = tTheme;
      closeBtn.innerHTML = I('close', tTheme);
    }
  }

  function renderTabs() {
    const tTheme = state.theme;
    const I = window.LumenIcons.get;
    const nextIds = new Set(state.tabs.map((t) => t.id));

    for (const [id, rec] of tabNodes.entries()) {
      if (!nextIds.has(id)) {
        rec.el.remove();
        tabNodes.delete(id);
      }
    }

    state.tabs.forEach((tab, idx) => {
      const rec = tabNodes.get(tab.id) || createTabNode(tab.id);
      updateTabNode(rec, tab, idx, tTheme, I);
      if (!isDraggingTab) {
        const curAtIdx = els.tabsStrip.children[idx];
        if (curAtIdx !== rec.el) {
          els.tabsStrip.insertBefore(rec.el, curAtIdx || null);
        }
      }
    });

    updateTabDensity();

    // Ensure active tab stays scrolled into view when >35 tabs exist
    if (!isDraggingTab) {
      const activeRec = state.activeTabId ? tabNodes.get(state.activeTabId) : null;
      if (activeRec) {
        activeRec.el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      }
    }
  }

  // ---- Smooth Pointer Drag-to-Reorder & Tab Tear-Off ----
  function startTabDrag(startEvt, tabEl, tab, origIndex) {
    const startX = startEvt.clientX;
    const startY = startEvt.clientY;
    let dragging = false;
    let detaching = false;
    let targetIndex = origIndex;
    let lastScreenX = startEvt.screenX || 0;
    let lastScreenY = startEvt.screenY || 0;

    const siblings = Array.from(els.tabsStrip.querySelectorAll('.tab'));
    const rects = siblings.map((s) => s.getBoundingClientRect());
    const pinCount = state.tabs.filter((t) => t.pinned).length;
    const minIdx = tab.pinned ? 0 : pinCount;
    const maxIdx = tab.pinned ? Math.max(0, pinCount - 1) : state.tabs.length - 1;

    function onMove(ev) {
      const dx = ev.clientX - startX;
      const dy = ev.clientY - startY;
      lastScreenX = ev.screenX || lastScreenX;
      lastScreenY = ev.screenY || lastScreenY;

      if (!dragging && (Math.abs(dx) > 5 || Math.abs(dy) > 10)) {
        dragging = true;
        isDraggingTab = true;
        tabEl.classList.add('dragging');
      }
      if (!dragging) return;

      const wantDetach = state.tabs.length > 1 && Math.abs(dy) > 42;
      detaching = wantDetach;
      if (detaching) {
        tabEl.style.opacity = '0.52';
        tabEl.style.transform = `translate(${dx}px, ${Math.max(-12, Math.min(18, dy * 0.35))}px)`;
        return;
      }

      tabEl.style.opacity = '';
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

    function finishDrag(commit) {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      window.removeEventListener('blur', onCancel);
      if (dragging) {
        const wasDetach = detaching;
        dragging = false;
        detaching = false;
        isDraggingTab = false;
        tabEl.classList.remove('dragging');
        tabEl.style.transform = '';
        tabEl.style.opacity = '';
        if (commit && wasDetach) {
          send({ action: 'detach_tab', tabId: tab.id, screenX: Math.round(lastScreenX), screenY: Math.round(lastScreenY) });
        } else if (commit && targetIndex !== origIndex) {
          send({ action: 'reorder_tab', tabId: tab.id, toIndex: targetIndex });
        } else {
          renderTabs();
        }
      }
    }

    function onUp() {
      finishDrag(true);
    }

    function onCancel() {
      finishDrag(detaching);
    }

    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    window.addEventListener('blur', onCancel);
  }

  // ---- URL Pill Expand / Collapse ----
  function expandUrlBar() {
    const active = getActiveTab();
    urlExpanded = true;
    els.bar.classList.add('url-expanded');
    els.urlInput.value = active && !active.internal ? active.url : '';
    updateTabDensity();
    requestAnimationFrame(() => {
      els.urlInput.focus();
      els.urlInput.select();
    });
  }

  function collapseUrlBar(notifyOverlay = true) {
    if (!urlExpanded) return;
    urlExpanded = false;
    els.bar.classList.remove('url-expanded');
    els.urlInput.blur();
    if (notifyOverlay) send({ action: 'omnibox_close' });
    updateTabDensity();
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
  let _lastAdaptiveSig = '';
  function applyAdaptiveVars(adaptive) {
    const sig = adaptive ? JSON.stringify(adaptive) : '';
    if (sig === _lastAdaptiveSig) return;
    _lastAdaptiveSig = sig;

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

  // ---- Render Full State ----
  function renderState() {
    document.documentElement.dataset.theme = state.theme;
    document.documentElement.dataset.mode = state.colorMode;
    if (state.barHeight && Number(state.barHeight) >= 28) {
      document.documentElement.style.setProperty('--bar-height', `${Number(state.barHeight)}px`);
    }
    applyAdaptiveVars(state.adaptiveTheme);
    applyModsCss(state.modsCss);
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
    els.btnTools.classList.toggle('proxy-active', pxActive && !pxBypassed);
    els.btnTools.classList.toggle('proxy-bypassed', pxBypassed);
    els.btnTools.title = !pxActive
      ? 'Tools & Extensions'
      : pxBypassed
        ? `Tools & Extensions · Proxy bypassed for ${px.activeHost}`
        : `Tools & Extensions · Proxy active (${String(px.type || 'socks5').toUpperCase()})`;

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
      } else if (msg.type === 'omnibox_preview') {
        if (urlExpanded && typeof msg.text === 'string') {
          els.urlInput.value = msg.text;
        }
      }
    });
  }

  renderState();
})();
