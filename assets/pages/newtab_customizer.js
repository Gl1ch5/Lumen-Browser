/* Modular Home Screen Customizer (grid styles, layout, clock, search bar, wallpaper controls). */
window.LumenNewTabCustomizer = (() => {
  const DEFAULTS = {
    newtab_tile_style: 'rounded',
    newtab_tile_size: 'md',
    newtab_grid_cols: 0,
    newtab_grid_gap: 10,
    newtab_tile_opacity: 100,
    newtab_show_labels: true,
    newtab_show_shortcuts: true,
    newtab_show_add_btn: true,
    newtab_show_clock: true,
    newtab_clock_seconds: false,
    newtab_clock_size: 64,
    newtab_show_date: true,
    newtab_show_search: true,
    newtab_search_style: 'rounded',
    newtab_show_top_nav: true,
    newtab_align: 'center',
    newtab_max_width: 720,
  };

  function setSwitch(el, on) {
    if (!el) return;
    el.classList.toggle('on', !!on);
    el.setAttribute('aria-checked', String(!!on));
  }

  function applyLayout(settings, els) {
    const s = Object.assign({}, DEFAULTS, settings || {});
    const root = document.documentElement;

    const tileStyle = String(s.newtab_tile_style || 'rounded');
    const tileSize = String(s.newtab_tile_size || 'md');
    const cols = Math.max(0, Math.min(12, Number(s.newtab_grid_cols ?? 0)));
    const gap = Math.max(4, Math.min(28, Number(s.newtab_grid_gap ?? 10)));
    const opacity = Math.max(0, Math.min(100, Number(s.newtab_tile_opacity ?? 100)));
    const showLabels = s.newtab_show_labels !== false;
    const showShortcuts = s.newtab_show_shortcuts !== false;
    const showSearch = s.newtab_show_search !== false;
    const searchStyle = String(s.newtab_search_style || 'rounded');
    const showClock = s.newtab_show_clock !== false;
    const showDate = s.newtab_show_date !== false;
    const clockSize = Math.max(36, Math.min(96, Number(s.newtab_clock_size ?? 64)));
    const showTopNav = s.newtab_show_top_nav !== false;
    const align = String(s.newtab_align || 'center');
    const maxWidth = Math.max(480, Math.min(1280, Number(s.newtab_max_width ?? 720)));

    root.dataset.ntTileStyle = tileStyle;
    root.dataset.ntTileSize = tileSize;
    root.dataset.ntSearchStyle = searchStyle;
    root.dataset.ntAlign = align;
    root.dataset.ntLabels = showLabels ? 'on' : 'off';

    root.style.setProperty('--nt-grid-gap', `${gap}px`);
    root.style.setProperty('--nt-tile-alpha', (opacity / 100).toFixed(2));
    root.style.setProperty('--nt-clock-size', `${clockSize}px`);
    root.style.setProperty('--nt-max-width', `${maxWidth}px`);

    if (els.shortcutsGrid) {
      els.shortcutsGrid.hidden = !showShortcuts;
      if (cols >= 4) {
        els.shortcutsGrid.classList.add('fixed-cols');
        els.shortcutsGrid.style.gridTemplateColumns = `repeat(${cols}, minmax(0, 1fr))`;
      } else {
        els.shortcutsGrid.classList.remove('fixed-cols');
        els.shortcutsGrid.style.gridTemplateColumns = '';
      }
    }
    if (els.searchWrap) els.searchWrap.hidden = !showSearch;
    if (els.clockBlock) els.clockBlock.hidden = !showClock;
    if (els.clockDate) els.clockDate.hidden = !showDate;
    if (els.homeTop) els.homeTop.hidden = !showTopNav;

    // Sync Customizer UI controls
    document.querySelectorAll('[data-tile-style]').forEach((b) => {
      b.classList.toggle('active', b.dataset.tileStyle === tileStyle);
    });
    document.querySelectorAll('[data-tile-size]').forEach((b) => {
      b.classList.toggle('active', b.dataset.tileSize === tileSize);
    });
    document.querySelectorAll('[data-search-style]').forEach((b) => {
      b.classList.toggle('active', b.dataset.searchStyle === searchStyle);
    });
    document.querySelectorAll('[data-nt-align]').forEach((b) => {
      b.classList.toggle('active', b.dataset.ntAlign === align);
    });

    const colsSel = document.getElementById('ntGridColsSelect');
    if (colsSel) colsSel.value = String(cols);

    const gapRange = document.getElementById('ntGridGapRange');
    const gapVal = document.getElementById('ntGridGapVal');
    if (gapRange) gapRange.value = String(gap);
    if (gapVal) gapVal.textContent = `${gap}px`;

    const opRange = document.getElementById('ntTileOpacityRange');
    const opVal = document.getElementById('ntTileOpacityVal');
    if (opRange) opRange.value = String(opacity);
    if (opVal) opVal.textContent = `${opacity}%`;

    const clockRange = document.getElementById('ntClockSizeRange');
    const clockVal = document.getElementById('ntClockSizeVal');
    if (clockRange) clockRange.value = String(clockSize);
    if (clockVal) clockVal.textContent = `${clockSize}px`;

    const widthRange = document.getElementById('ntMaxWidthRange');
    const widthVal = document.getElementById('ntMaxWidthVal');
    if (widthRange) widthRange.value = String(maxWidth);
    if (widthVal) widthVal.textContent = `${maxWidth}px`;

    setSwitch(document.getElementById('ntShowLabelsSwitch'), showLabels);
    setSwitch(document.getElementById('ntShowShortcutsSwitch'), showShortcuts);
    setSwitch(document.getElementById('ntShowAddBtnSwitch'), s.newtab_show_add_btn !== false);
    setSwitch(document.getElementById('clockToggle'), showClock);
    setSwitch(document.getElementById('ntClockSecSwitch'), !!s.newtab_clock_seconds);
    setSwitch(document.getElementById('ntShowDateSwitch'), showDate);
    setSwitch(document.getElementById('ntShowSearchSwitch'), showSearch);
    setSwitch(document.getElementById('ntShowTopNavSwitch'), showTopNav);
  }

  function init({ getSettings, savePatch, onShortcutsChange, onOpenAddForm, onClockRefresh }) {
    // Tab switching inside customizer panel
    const tabBtns = Array.from(document.querySelectorAll('[data-cust-tab]'));
    const tabPanes = Array.from(document.querySelectorAll('[data-cust-pane]'));
    tabBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        const target = btn.dataset.custTab;
        tabBtns.forEach((b) => b.classList.toggle('active', b.dataset.custTab === target));
        tabPanes.forEach((p) => p.classList.toggle('active', p.dataset.custPane === target));
      });
    });

    // Tile style buttons
    document.querySelectorAll('[data-tile-style]').forEach((btn) => {
      btn.addEventListener('click', () => savePatch({ newtab_tile_style: btn.dataset.tileStyle }));
    });
    document.querySelectorAll('[data-tile-size]').forEach((btn) => {
      btn.addEventListener('click', () => savePatch({ newtab_tile_size: btn.dataset.tileSize }));
    });
    document.querySelectorAll('[data-search-style]').forEach((btn) => {
      btn.addEventListener('click', () => savePatch({ newtab_search_style: btn.dataset.searchStyle }));
    });
    document.querySelectorAll('[data-nt-align]').forEach((btn) => {
      btn.addEventListener('click', () => savePatch({ newtab_align: btn.dataset.ntAlign }));
    });

    const colsSel = document.getElementById('ntGridColsSelect');
    if (colsSel) {
      colsSel.addEventListener('change', () => savePatch({ newtab_grid_cols: Number(colsSel.value) }));
    }

    const bindRange = (id, valId, suffix, cssVar, settingKey, toCss) => {
      const el = document.getElementById(id);
      const vEl = document.getElementById(valId);
      if (!el) return;
      el.addEventListener('input', () => {
        const n = Number(el.value);
        if (vEl) vEl.textContent = `${n}${suffix}`;
        if (cssVar) document.documentElement.style.setProperty(cssVar, toCss ? toCss(n) : `${n}${suffix}`);
      });
      el.addEventListener('change', () => savePatch({ [settingKey]: Number(el.value) }));
    };

    bindRange('ntGridGapRange', 'ntGridGapVal', 'px', '--nt-grid-gap', 'newtab_grid_gap');
    bindRange('ntTileOpacityRange', 'ntTileOpacityVal', '%', '--nt-tile-alpha', 'newtab_tile_opacity', (n) => (n / 100).toFixed(2));
    bindRange('ntClockSizeRange', 'ntClockSizeVal', 'px', '--nt-clock-size', 'newtab_clock_size');
    bindRange('ntMaxWidthRange', 'ntMaxWidthVal', 'px', '--nt-max-width', 'newtab_max_width');

    const bindSwitch = (id, key, defVal, afterFn) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.addEventListener('click', async () => {
        const cur = getSettings()[key];
        const next = defVal ? !(cur !== false) : !cur;
        await savePatch({ [key]: next });
        if (afterFn) afterFn();
      });
    };

    bindSwitch('ntShowLabelsSwitch', 'newtab_show_labels', true);
    bindSwitch('ntShowShortcutsSwitch', 'newtab_show_shortcuts', true);
    bindSwitch('ntShowAddBtnSwitch', 'newtab_show_add_btn', true, onShortcutsChange);
    bindSwitch('ntClockSecSwitch', 'newtab_clock_seconds', false, onClockRefresh);
    bindSwitch('ntShowDateSwitch', 'newtab_show_date', true);
    bindSwitch('ntShowSearchSwitch', 'newtab_show_search', true);
    bindSwitch('ntShowTopNavSwitch', 'newtab_show_top_nav', true);

    const quickAddBtn = document.getElementById('ntQuickAddBtn');
    if (quickAddBtn && onOpenAddForm) {
      quickAddBtn.addEventListener('click', onOpenAddForm);
    }

    const resetAllBtn = document.getElementById('ntResetLayoutBtn');
    if (resetAllBtn) {
      resetAllBtn.addEventListener('click', async () => {
        await savePatch(DEFAULTS);
        if (onShortcutsChange) onShortcutsChange();
        if (onClockRefresh) onClockRefresh();
      });
    }
  }

  return { DEFAULTS, applyLayout, init };
})();
