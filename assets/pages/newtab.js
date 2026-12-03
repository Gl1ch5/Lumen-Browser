(async () => {
  let settings = await LumenPage.initTheme();

  const els = {
    bgLayer: document.getElementById('bgLayer'),
    bgCanvas: document.getElementById('bgCanvas'),
    bgVideo: document.getElementById('bgVideo'),
    bgImage: document.getElementById('bgImage'),
    bgScrim: document.getElementById('bgScrim'),
    homeTop: document.getElementById('homeTop'),
    searchWrap: document.getElementById('searchWrap'),
    clockBlock: document.getElementById('clockBlock'),
    clockTime: document.getElementById('clockTime'),
    clockDate: document.getElementById('clockDate'),
    searchForm: document.getElementById('searchForm'),
    searchInput: document.getElementById('searchInput'),
    suggestions: document.getElementById('suggestions'),
    shortcutsGrid: document.getElementById('shortcutsGrid'),
    addForm: document.getElementById('addForm'),
    scTitle: document.getElementById('scTitle'),
    scUrl: document.getElementById('scUrl'),
    scCancel: document.getElementById('scCancel'),
    bgTrigger: document.getElementById('bgTrigger'),
    bgPanel: document.getElementById('bgPanel'),
    bgClose: document.getElementById('bgClose'),
    bgFileInput: document.getElementById('bgFileInput'),
    bgClearBtn: document.getElementById('bgClearBtn'),
    bgDimRange: document.getElementById('bgDimRange'),
    bgBlurRange: document.getElementById('bgBlurRange'),
    clockToggle: document.getElementById('clockToggle'),
    bgStatus: document.getElementById('bgStatus'),
  };

  // ---- Minimal Live Clock ----
  const MONTHS_RU = [
    'января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря',
  ];
  const DAYS_RU = [
    'Воскресенье', 'Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота',
  ];
  const MONTHS_EN = [
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
  ];
  const DAYS_EN = [
    'Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday',
  ];

  let clockTimer = null;

  function updateClock() {
    const d = new Date();
    const hh = String(d.getHours()).padStart(2, '0');
    const mm = String(d.getMinutes()).padStart(2, '0');
    const ss = String(d.getSeconds()).padStart(2, '0');
    const showSec = !!settings.newtab_clock_seconds;
    els.clockTime.textContent = showSec ? `${hh}:${mm}:${ss}` : `${hh}:${mm}`;
    const isEn = (window.LumenI18n && window.LumenI18n.getLang() === 'en');
    els.clockDate.textContent = isEn
      ? `${DAYS_EN[d.getDay()]}, ${MONTHS_EN[d.getMonth()]} ${d.getDate()}`
      : `${DAYS_RU[d.getDay()]}, ${d.getDate()} ${MONTHS_RU[d.getMonth()]}`;
  }

  function resetClockInterval() {
    if (clockTimer) clearInterval(clockTimer);
    updateClock();
    clockTimer = setInterval(updateClock, settings.newtab_clock_seconds ? 1000 : 15000);
  }
  resetClockInterval();

  // ---- Ultra-Lightweight Ambient Canvas (auto-pauses when tab hidden) ----
  let ambientRaf = 0;
  let ambientRunning = false;

  function stopAmbient() {
    ambientRunning = false;
    if (ambientRaf) {
      cancelAnimationFrame(ambientRaf);
      ambientRaf = 0;
    }
  }

  function startAmbient() {
    if (ambientRunning) return;
    ambientRunning = true;
    const canvas = els.bgCanvas;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const resize = () => {
      canvas.width = Math.max(320, Math.floor(window.innerWidth / 3));
      canvas.height = Math.max(180, Math.floor(window.innerHeight / 3));
    };
    resize();
    window.addEventListener('resize', resize);

    let lastFrame = 0;
    const draw = (ts) => {
      if (!ambientRunning) return;
      ambientRaf = requestAnimationFrame(draw);
      if (document.hidden || ts - lastFrame < 42) return; // ~24fps low-power
      lastFrame = ts;

      const w = canvas.width;
      const h = canvas.height;
      const t = ts * 0.00025;
      const isDark = (settings.color_mode || 'dark') === 'dark';

      ctx.fillStyle = isDark ? '#111216' : '#e6ebf2';
      ctx.fillRect(0, 0, w, h);

      const blobs = isDark
        ? [
            { x: 0.25 + Math.sin(t) * 0.16, y: 0.35 + Math.cos(t * 0.8) * 0.14, r: 0.55, c: 'rgba(56, 139, 253, 0.26)' },
            { x: 0.72 + Math.cos(t * 0.9) * 0.15, y: 0.62 + Math.sin(t * 0.7) * 0.16, r: 0.58, c: 'rgba(139, 92, 246, 0.22)' },
            { x: 0.52 + Math.sin(t * 1.2) * 0.18, y: 0.24 + Math.cos(t * 1.1) * 0.12, r: 0.48, c: 'rgba(20, 184, 166, 0.18)' },
          ]
        : [
            { x: 0.28 + Math.sin(t) * 0.16, y: 0.35 + Math.cos(t * 0.8) * 0.14, r: 0.55, c: 'rgba(59, 130, 246, 0.22)' },
            { x: 0.72 + Math.cos(t * 0.9) * 0.15, y: 0.62 + Math.sin(t * 0.7) * 0.16, r: 0.58, c: 'rgba(168, 85, 247, 0.18)' },
            { x: 0.5 + Math.sin(t * 1.2) * 0.18, y: 0.25 + Math.cos(t * 1.1) * 0.12, r: 0.48, c: 'rgba(45, 212, 191, 0.18)' },
          ];

      for (const b of blobs) {
        const cx = b.x * w;
        const cy = b.y * h;
        const rad = b.r * Math.max(w, h);
        const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, rad);
        g.addColorStop(0, b.c);
        g.addColorStop(1, 'rgba(0,0,0,0)');
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, w, h);
      }
    };
    ambientRaf = requestAnimationFrame(draw);
  }

  // ---- Apply Wallpaper State ----
  function applyBackgroundUI() {
    if (window.LumenNewTabCustomizer) {
      window.LumenNewTabCustomizer.applyLayout(settings, els);
    }
    const mode = settings.newtab_bg_mode || 'clean';
    const dim = Math.max(0, Math.min(80, Number(settings.newtab_bg_dim ?? 40)));
    const blur = Math.max(0, Math.min(20, Number(settings.newtab_bg_blur ?? 0)));
    const showClock = settings.newtab_show_clock !== false;

    els.clockBlock.hidden = !showClock;
    els.clockToggle.classList.toggle('on', showClock);
    els.clockToggle.setAttribute('aria-checked', String(showClock));
    els.bgDimRange.value = String(dim);
    els.bgBlurRange.value = String(blur);

    document.querySelectorAll('[data-bg-mode]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.bgMode === mode);
    });

    const hasCustom = mode === 'custom' && !!settings.newtab_bg_file;
    const isWallpaper = mode === 'ambient' || hasCustom;
    document.body.classList.toggle('has-wallpaper', isWallpaper);
    els.bgLayer.hidden = !isWallpaper;
    els.bgScrim.style.background = `rgba(10, 10, 12, ${(dim / 100).toFixed(2)})`;

    const blurCss = blur > 0 ? `blur(${blur}px)` : 'none';
    els.bgCanvas.style.filter = blurCss;
    els.bgVideo.style.filter = blurCss;
    els.bgImage.style.filter = blurCss;

    if (mode === 'ambient') {
      els.bgVideo.pause();
      els.bgVideo.hidden = true;
      els.bgImage.hidden = true;
      els.bgCanvas.hidden = false;
      startAmbient();
    } else if (hasCustom) {
      stopAmbient();
      els.bgCanvas.hidden = true;
      const url = `/api/wallpaper?v=${encodeURIComponent(settings.newtab_bg_file)}`;
      if (settings.newtab_bg_kind === 'video') {
        els.bgImage.hidden = true;
        els.bgVideo.hidden = false;
        if (els.bgVideo.dataset.src !== url) {
          els.bgVideo.dataset.src = url;
          els.bgVideo.src = url;
        }
        els.bgVideo.play().catch(() => {});
      } else {
        els.bgVideo.pause();
        els.bgVideo.hidden = true;
        els.bgImage.hidden = false;
        if (els.bgImage.dataset.src !== url) {
          els.bgImage.dataset.src = url;
          els.bgImage.src = url;
        }
      }
    } else {
      stopAmbient();
      els.bgVideo.pause();
      els.bgVideo.hidden = true;
      els.bgImage.hidden = true;
      els.bgCanvas.hidden = true;
    }
  }

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      if (!els.bgVideo.hidden) els.bgVideo.pause();
    } else if (!els.bgVideo.hidden && settings.newtab_bg_mode === 'custom' && settings.newtab_bg_kind === 'video') {
      els.bgVideo.play().catch(() => {});
    }
  });

  async function savePatch(patch) {
    const r = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
    settings = await r.json();
    applyBackgroundUI();
  }

  // ---- Top Links ----
  document.querySelectorAll('[data-page]').forEach((btn) => {
    btn.addEventListener('click', () => LumenPage.action('open_internal', { page: btn.dataset.page }));
  });

  // ---- Search & Live Suggestions ----
  let sugItems = [];
  let sugIdx = -1;
  let sugTimer = null;

  function renderSuggestions() {
    if (!sugItems.length) {
      els.suggestions.classList.remove('open');
      els.suggestions.innerHTML = '';
      return;
    }
    els.suggestions.innerHTML = sugItems
      .map(
        (it, i) => `
          <button type="button" class="home-sug-item ${i === sugIdx ? 'selected' : ''}" data-sidx="${i}">
            <span>${LumenPage.esc(it.title)}</span>
            <span class="home-sug-sub">${LumenPage.esc(it.sub)}</span>
          </button>`
      )
      .join('');
    els.suggestions.classList.add('open');
    els.suggestions.querySelectorAll('.home-sug-item').forEach((btn) => {
      btn.addEventListener('mousedown', (e) => {
        e.preventDefault();
        const item = sugItems[Number(btn.dataset.sidx)];
        if (item) LumenPage.action('navigate', { url: item.target });
      });
    });
  }

  els.searchInput.addEventListener('input', () => {
    const q = els.searchInput.value.trim();
    clearTimeout(sugTimer);
    if (!q) {
      sugItems = [];
      sugIdx = -1;
      renderSuggestions();
      return;
    }
    sugTimer = setTimeout(async () => {
      try {
        const r = await fetch(`/api/suggest?q=${encodeURIComponent(q)}`);
        const d = await r.json();
        const list = [];
        (d.local || []).forEach((x) => list.push({ title: x.title || x.url, sub: LumenPage.domainOf(x.url), target: x.url }));
        (d.remote || []).forEach((x) => list.push({ title: x.text, sub: 'Поиск', target: x.text }));
        sugItems = list.slice(0, 6);
        sugIdx = -1;
        renderSuggestions();
      } catch (_) {}
    }, 65);
  });

  els.searchInput.addEventListener('keydown', (e) => {
    if (!sugItems.length) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      sugIdx = (sugIdx + 1) % sugItems.length;
      renderSuggestions();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      sugIdx = (sugIdx - 1 + sugItems.length) % sugItems.length;
      renderSuggestions();
    } else if (e.key === 'Escape') {
      sugItems = [];
      renderSuggestions();
    }
  });

  els.searchInput.addEventListener('blur', () => setTimeout(() => els.suggestions.classList.remove('open'), 150));

  els.searchForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const target = (sugIdx >= 0 && sugItems[sugIdx]) ? sugItems[sugIdx].target : els.searchInput.value.trim();
    if (target) LumenPage.action('navigate', { url: target });
  });

  // ---- Speed Dial Shortcuts ----
  const CLOSE_SVG = '<svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M3 3l6 6M9 3L3 9"/></svg>';
  const PLUS_SVG = '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M8 3.5v9M3.5 8h9"/></svg>';

  async function loadShortcuts() {
    const r = await fetch('/api/shortcuts');
    const d = await r.json();
    const items = d.items || [];
    els.shortcutsGrid.innerHTML = '';

    items.forEach((sc) => {
      const tile = document.createElement('div');
      tile.className = 'shortcut-tile';
      tile.title = sc.url;
      const fav = LumenPage.faviconFor(sc.url, '');
      const initial = LumenPage.esc((sc.title || 'S').charAt(0).toUpperCase());
      tile.innerHTML = `
        <button type="button" class="shortcut-del" title="Удалить">${CLOSE_SVG}</button>
        <div class="shortcut-icon"><img src="${LumenPage.esc(fav)}" alt="" onerror="this.remove();this.parentElement.textContent='${initial}'" /></div>
        <div class="shortcut-label">${LumenPage.esc(sc.title)}</div>
      `;
      tile.addEventListener('click', (e) => {
        if (e.target.closest('.shortcut-del')) return;
        LumenPage.action('navigate', { url: sc.url });
      });
      tile.querySelector('.shortcut-del').addEventListener('click', async (e) => {
        e.stopPropagation();
        await fetch(`/api/shortcuts/${sc.id}`, { method: 'DELETE' });
        loadShortcuts();
      });
      els.shortcutsGrid.appendChild(tile);
    });

    if (settings.newtab_show_add_btn !== false) {
      const addTile = document.createElement('button');
      addTile.type = 'button';
      addTile.className = 'shortcut-tile shortcut-add-tile';
      addTile.innerHTML = `<div class="shortcut-icon">${PLUS_SVG}</div><div class="shortcut-label">${LumenPage.esc(LumenPage.t('home.add', 'Добавить'))}</div>`;
      addTile.addEventListener('click', () => {
        els.addForm.classList.add('open');
        els.scTitle.focus();
      });
      els.shortcutsGrid.appendChild(addTile);
    }
  }

  els.scCancel.addEventListener('click', () => els.addForm.classList.remove('open'));
  els.addForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const title = els.scTitle.value.trim();
    const url = els.scUrl.value.trim();
    if (!url) return;
    await fetch('/api/shortcuts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title, url }),
    });
    els.scTitle.value = '';
    els.scUrl.value = '';
    els.addForm.classList.remove('open');
    loadShortcuts();
  });

  // ---- Wallpaper Panel Controls ----
  els.bgTrigger.addEventListener('click', () => {
    els.bgPanel.hidden = !els.bgPanel.hidden;
  });
  els.bgClose.addEventListener('click', () => {
    els.bgPanel.hidden = true;
  });
  document.addEventListener('mousedown', (e) => {
    if (!els.bgPanel.hidden && !e.target.closest('#bgPanel, #bgTrigger')) {
      els.bgPanel.hidden = true;
    }
  });

  document.querySelectorAll('[data-bg-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const m = btn.dataset.bgMode;
      if (m === 'custom' && !settings.newtab_bg_file) {
        els.bgFileInput.click();
        return;
      }
      savePatch({ newtab_bg_mode: m });
    });
  });

  els.bgFileInput.addEventListener('change', async () => {
    const file = els.bgFileInput.files && els.bgFileInput.files[0];
    if (!file) return;
    els.bgStatus.textContent = `Загрузка ${file.name}...`;
    try {
      const r = await fetch('/api/wallpaper/upload', {
        method: 'POST',
        headers: { 'X-Filename': file.name },
        body: file,
      });
      const d = await r.json();
      if (d.ok) {
        settings = d.settings || settings;
        applyBackgroundUI();
        els.bgStatus.textContent = d.kind === 'video' ? 'Видеообои применены.' : 'Изображение применено.';
      } else {
        els.bgStatus.textContent = d.error || 'Не удалось загрузить файл.';
      }
    } catch (_) {
      els.bgStatus.textContent = 'Ошибка загрузки файла.';
    }
    els.bgFileInput.value = '';
  });

  const bgUrlInput = document.getElementById('bgUrlInput');
  const bgUrlFetchBtn = document.getElementById('bgUrlFetchBtn');
  if (bgUrlFetchBtn && bgUrlInput) {
    bgUrlFetchBtn.addEventListener('click', async () => {
      const url = bgUrlInput.value.trim();
      if (!url) return;
      els.bgStatus.textContent = 'Скачивание и кэширование...';
      bgUrlFetchBtn.disabled = true;
      try {
        const r = await fetch('/api/wallpaper/fetch_url', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ url }),
        });
        const d = await r.json();
        if (d.ok) {
          settings = d.settings || settings;
          applyBackgroundUI();
          els.bgStatus.textContent = d.cached ? 'Загружено из локального кэша.' : 'Скачано и сохранено в кэш.';
          bgUrlInput.value = '';
        } else {
          els.bgStatus.textContent = d.error || 'Не удалось скачать видео.';
        }
      } catch (_) {
        els.bgStatus.textContent = 'Ошибка загрузки по ссылке.';
      } finally {
        bgUrlFetchBtn.disabled = false;
      }
    });
  }

  els.bgClearBtn.addEventListener('click', async () => {
    const r = await fetch('/api/wallpaper/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const d = await r.json();
    if (d.settings) settings = d.settings;
    applyBackgroundUI();
    els.bgStatus.textContent = 'Фон сброшен.';
  });

  els.bgDimRange.addEventListener('input', () => {
    els.bgScrim.style.background = `rgba(10, 10, 12, ${(Number(els.bgDimRange.value) / 100).toFixed(2)})`;
  });
  els.bgDimRange.addEventListener('change', () => savePatch({ newtab_bg_dim: Number(els.bgDimRange.value) }));

  els.bgBlurRange.addEventListener('input', () => {
    const b = Number(els.bgBlurRange.value);
    const css = b > 0 ? `blur(${b}px)` : 'none';
    els.bgCanvas.style.filter = css;
    els.bgVideo.style.filter = css;
    els.bgImage.style.filter = css;
  });
  els.bgBlurRange.addEventListener('change', () => savePatch({ newtab_bg_blur: Number(els.bgBlurRange.value) }));

  els.clockToggle.addEventListener('click', () => {
    savePatch({ newtab_show_clock: !(settings.newtab_show_clock !== false) });
  });

  window.addEventListener('lumen-theme', (e) => {
    settings.theme = e.detail.theme;
    settings.color_mode = e.detail.colorMode;
    if (e.detail.uiLang) settings.ui_lang = e.detail.uiLang;
    updateClock();
    applyBackgroundUI();
  });

  async function checkDefaultBrowserPrompt() {
    const bar = document.getElementById('defaultBrowserBar');
    if (!bar || settings.default_browser_prompt_dismissed) return;
    try {
      const r = await fetch('/api/system/status');
      const st = await r.json();
      if (!st.is_default_browser) {
        bar.hidden = false;
      }
    } catch (_) {}
  }

  const ntMakeDef = document.getElementById('ntMakeDefaultBtn');
  if (ntMakeDef) {
    ntMakeDef.addEventListener('click', async () => {
      await fetch('/api/system/register_default', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ create_shortcut: true, open_settings: true }),
      });
      document.getElementById('defaultBrowserBar').hidden = true;
    });
  }
  const ntDismissDef = document.getElementById('ntDismissDefaultBtn');
  if (ntDismissDef) {
    ntDismissDef.addEventListener('click', async () => {
      await savePatch({ default_browser_prompt_dismissed: true });
      document.getElementById('defaultBrowserBar').hidden = true;
    });
  }

  if (window.LumenNewTabCustomizer) {
    window.LumenNewTabCustomizer.init({
      getSettings: () => settings,
      savePatch,
      onShortcutsChange: loadShortcuts,
      onClockRefresh: resetClockInterval,
      onOpenAddForm: () => {
        els.bgPanel.hidden = true;
        els.addForm.classList.add('open');
        els.scTitle.focus();
      },
    });
  }

  applyBackgroundUI();
  loadShortcuts();
  checkDefaultBrowserPrompt();
})();
