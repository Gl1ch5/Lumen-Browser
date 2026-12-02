(async () => {
  let settings = await LumenPage.initTheme();

  const $ = (id) => document.getElementById(id);

  // ---- Category Navigation ----
  const navBtns = Array.from(document.querySelectorAll('.nav-cat'));
  const panes = Array.from(document.querySelectorAll('.cat-pane'));

  function selectCategory(cat) {
    navBtns.forEach((b) => b.classList.toggle('active', b.dataset.cat === cat));
    panes.forEach((p) => p.classList.toggle('active', p.dataset.pane === cat));
    if (cat === 'performance') refreshTelemetryAndCache();
    if (cat === 'mods') loadMods();
    if (cat === 'system') refreshSystemStatus();
  }

  navBtns.forEach((btn) => {
    btn.addEventListener('click', () => selectCategory(btn.dataset.cat));
  });

  const initSection = new URLSearchParams(location.search).get('section');
  if (initSection && panes.some((p) => p.dataset.pane === initSection)) {
    selectCategory(initSection);
  }

  // ---- Helpers ----
  function setSwitch(el, on) {
    if (!el) return;
    el.classList.toggle('on', !!on);
    el.setAttribute('aria-checked', String(!!on));
  }

  async function save(patch) {
    const r = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
    settings = await r.json();
    LumenPage.applyTheme(settings.theme, settings.color_mode, undefined, settings.ui_lang);
    syncUI();
  }

  function syncModelSelect(models, selected) {
    const sel = $('aiModelSelect');
    const cur = selected !== undefined ? selected : (settings.ai_model || '');
    const list = Array.isArray(models) ? [...models] : [];
    if (cur && !list.includes(cur)) list.unshift(cur);
    const opts = ['<option value="">Не выбрана (офлайн-команды)</option>'];
    for (const m of list) {
      opts.push(`<option value="${LumenPage.esc(m)}">${LumenPage.esc(m)}</option>`);
    }
    sel.innerHTML = opts.join('');
    sel.value = cur;
  }

  function syncUI() {
    const curTheme = settings.theme || 'fluent';
    $('themeFluent').classList.toggle('active', curTheme === 'fluent');
    $('themeMac').classList.toggle('active', curTheme === 'macos');
    $('themeOneUI').classList.toggle('active', curTheme === 'oneui');
    $('modeDark').classList.toggle('active', settings.color_mode === 'dark');
    $('modeLight').classList.toggle('active', settings.color_mode === 'light');

    const bh = String(settings.bar_height_override || 0);
    const bhSel = $('barHeightSelect');
    if (bh !== '0' && !Array.from(bhSel.options).some((o) => o.value === bh)) {
      const opt = document.createElement('option');
      opt.value = bh;
      opt.textContent = `Пользовательская (${bh}px)`;
      bhSel.appendChild(opt);
    }
    bhSel.value = bh;

    setSwitch($('adaptiveSwitch'), settings.adaptive_theme !== false);
    setSwitch($('autoDarkSwitch'), settings.auto_dark_sites !== false);
    setSwitch($('adaptiveFontSwitch'), !!settings.adaptive_font);
    setSwitch($('ytDietSwitch'), settings.youtube_ram_diet !== false);
    setSwitch($('instantCacheSwitch'), settings.instant_cache_enabled !== false);
    setSwitch($('sponsorblockSwitch'), settings.sponsorblock_enabled !== false);
    setSwitch($('adblockSwitch'), !!settings.adblock_enabled);
    setSwitch($('proxySwitch'), !!settings.proxy_enabled);
    setSwitch($('bypassLocalSwitch'), settings.proxy_bypass_local !== false);
    setSwitch($('trAutoSwitch'), !!settings.translate_auto);
    setSwitch($('aiCacheSwitch'), settings.ai_cache_enabled !== false);
    setSwitch($('sysAutoUpdateSwitch'), settings.auto_update_enabled !== false);
    setSwitch($('sysPasswordsSwitch'), settings.passwords_enabled !== false);
    setSwitch($('sysPasswordsSyncSwitch'), settings.passwords_sync_enabled !== false);

    $('ramModeSelect').value = settings.ram_saver_mode || 'aggressive';
    $('sleepSelect').value = String(settings.sleep_minutes ?? 1);
    $('discardSelect').value = String(settings.discard_minutes ?? 4);
    $('maxLiveSelect').value = String(settings.max_active_tabs ?? 4);
    $('searchSelect').value = settings.search_engine || 'google';
    $('homeSelect').value = settings.homepage_mode || 'newtab';
    $('startupSelect').value = settings.startup_mode || 'restore';
    if ($('uiLangSelect')) $('uiLangSelect').value = settings.ui_lang || 'ru';

    $('proxyType').value = settings.proxy_type || 'socks5';
    $('proxyHost').value = settings.proxy_host || '';
    $('proxyPort').value = String(settings.proxy_port ?? 1080);
    $('proxyUser').value = settings.proxy_username || '';
    $('proxyPass').value = settings.proxy_password || '';
    $('proxyBlacklist').value = settings.proxy_blacklist || '';

    $('trLangSelect').value = settings.translate_target_lang || 'ru';
    $('trBlacklist').value = settings.translate_blacklist || '';

    $('aiApiBase').value = settings.ai_api_base || 'https://api.openai.com/v1';
    $('aiApiKey').value = settings.ai_api_key || '';
    if (!$('aiModelSelect').options.length || $('aiModelSelect').value !== (settings.ai_model || '')) {
      syncModelSelect([], settings.ai_model || '');
    }

    const signedIn = !!(settings.sync_user && settings.sync_token);
    $('syncOutBlock').hidden = signedIn;
    $('syncInBlock').hidden = !signedIn;
    if (signedIn) {
      $('sSyncAccount').textContent = `Аккаунт: ${settings.sync_user}`;
    }
  }

  // ---- Appearance & General ----
  $('themeFluent').addEventListener('click', () => save({ theme: 'fluent' }));
  $('themeMac').addEventListener('click', () => save({ theme: 'macos' }));
  $('themeOneUI').addEventListener('click', () => save({ theme: 'oneui' }));
  $('modeDark').addEventListener('click', () => save({ color_mode: 'dark' }));
  $('modeLight').addEventListener('click', () => save({ color_mode: 'light' }));
  if ($('uiLangSelect')) {
    $('uiLangSelect').addEventListener('change', () => save({ ui_lang: $('uiLangSelect').value }));
  }
  $('barHeightSelect').addEventListener('change', () => save({ bar_height_override: Number($('barHeightSelect').value) }));
  $('adaptiveSwitch').addEventListener('click', () => save({ adaptive_theme: !(settings.adaptive_theme !== false) }));
  $('autoDarkSwitch').addEventListener('click', () => save({ auto_dark_sites: !(settings.auto_dark_sites !== false) }));
  $('adaptiveFontSwitch').addEventListener('click', () => save({ adaptive_font: !settings.adaptive_font }));
  $('searchSelect').addEventListener('change', () => save({ search_engine: $('searchSelect').value }));
  $('homeSelect').addEventListener('change', () => save({ homepage_mode: $('homeSelect').value }));
  $('startupSelect').addEventListener('change', () => save({ startup_mode: $('startupSelect').value }));

  // ---- Performance & Compressed Disk Cache ----
  $('ramModeSelect').addEventListener('change', () => save({ ram_saver_mode: $('ramModeSelect').value }));
  $('ytDietSwitch').addEventListener('click', () => save({ youtube_ram_diet: !(settings.youtube_ram_diet !== false) }));
  $('instantCacheSwitch').addEventListener('click', () => save({ instant_cache_enabled: !(settings.instant_cache_enabled !== false) }));
  $('sleepSelect').addEventListener('change', () => save({ sleep_minutes: Number($('sleepSelect').value) }));
  $('discardSelect').addEventListener('change', () => save({ discard_minutes: Number($('discardSelect').value) }));
  $('maxLiveSelect').addEventListener('change', () => save({ max_active_tabs: Number($('maxLiveSelect').value) }));

  async function refreshTelemetryAndCache() {
    try {
      const [tr, cr] = await Promise.all([fetch('/api/telemetry'), fetch('/api/cache/stats')]);
      const t = await tr.json();
      const c = await cr.json();
      $('statRamVal').textContent = `${t.total_mb} МБ`;
      $('statRamSub').textContent = `Всего по дереву (${t.process_count || 1} проц. · ${t.windows_count || 1} окн.)`;
      $('statTabsVal').textContent = `${t.tabs_live} / ${t.tabs_total}`;
      $('statCacheVal').textContent = `${c.compressed_mb} МБ`;
      $('statCacheSub').textContent = `Тем: ${c.themes_count} · Снимков: ${c.snapshots_count}${c.saved_pct ? ` (−${c.saved_pct}%)` : ''}`;
    } catch (_) {}
  }

  $('freeNowBtn').addEventListener('click', async () => {
    await LumenPage.action('free_memory');
    setTimeout(refreshTelemetryAndCache, 450);
  });

  $('clearPageCacheBtn').addEventListener('click', async () => {
    await fetch('/api/cache/clear', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    $('cacheClearStatus').textContent = 'Сжатый кэш тем и снимков очищен.';
    refreshTelemetryAndCache();
  });

  // ---- AI Settings & UI Mod Agent (Auto-Model Discovery + Live SSE Streaming) ----
  let discoveredModels = [];

  async function fetchModels() {
    const api_base = $('aiApiBase').value.trim();
    const api_key = $('aiApiKey').value.trim();
    $('aiCfgStatus').className = 'status-text';
    $('aiCfgStatus').textContent = 'Загрузка списка моделей из API...';
    try {
      const r = await fetch('/api/agent/models', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_base, api_key }),
      });
      const d = await r.json();
      if (d.ok && d.models && d.models.length) {
        discoveredModels = d.models;
        const preferred = settings.ai_model && d.models.includes(settings.ai_model)
          ? settings.ai_model
          : d.models[0];
        syncModelSelect(discoveredModels, preferred);
        $('aiCfgStatus').className = 'status-text ok';
        $('aiCfgStatus').textContent = `Найдено моделей: ${d.models.length}`;
      } else {
        $('aiCfgStatus').className = 'status-text err';
        $('aiCfgStatus').textContent = d.error || 'Модели не найдены';
      }
    } catch (_) {
      $('aiCfgStatus').className = 'status-text err';
      $('aiCfgStatus').textContent = 'Не удалось подключиться к API';
    }
  }

  $('aiFetchModelsBtn').addEventListener('click', fetchModels);
  $('aiSaveCfgBtn').addEventListener('click', async () => {
    await save({
      ai_api_base: $('aiApiBase').value.trim() || 'https://api.openai.com/v1',
      ai_api_key: $('aiApiKey').value.trim(),
      ai_model: $('aiModelSelect').value,
    });
    $('aiCfgStatus').className = 'status-text ok';
    $('aiCfgStatus').textContent = 'Конфигурация AI-агента сохранена.';
  });
  $('aiCacheSwitch').addEventListener('click', () => save({ ai_cache_enabled: !(settings.ai_cache_enabled !== false) }));
  $('aiClearCacheBtn').addEventListener('click', async () => {
    await fetch('/api/agent/clear_cache', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    $('aiCfgStatus').textContent = 'Кэш ответов агента очищен.';
  });

  function appendChat(role, text) {
    const box = $('agentChatBox');
    const div = document.createElement('div');
    div.className = `agent-msg ${role}`;
    div.textContent = text;
    box.appendChild(div);
    box.scrollTop = box.scrollHeight;
    return div;
  }

  let agentBusy = false;
  async function sendAgentPrompt(promptText) {
    const q = (promptText || '').trim();
    if (!q || agentBusy) return;
    agentBusy = true;
    $('agentSendBtn').disabled = true;
    appendChat('user', q);
    const botEl = appendChat('bot', '');
    const box = $('agentChatBox');

    try {
      const r = await fetch('/api/agent/chat_stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt: q, use_cache: settings.ai_cache_enabled !== false }),
      });
      if (!r.ok || !r.body) {
        botEl.textContent = 'Ошибка запуска стриминга агента.';
        return;
      }
      const reader = r.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buf = '';
      let streamed = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const chunks = buf.split('\n\n');
        buf = chunks.pop() || '';
        for (const chunk of chunks) {
          const line = chunk.trim();
          if (!line.startsWith('data:')) continue;
          try {
            const ev = JSON.parse(line.slice(5).trim());
            if (ev.type === 'token' && ev.text) {
              streamed += ev.text;
              botEl.textContent = streamed;
              box.scrollTop = box.scrollHeight;
            } else if (ev.type === 'error') {
              botEl.textContent = ev.error || 'Ошибка API';
            } else if (ev.type === 'done') {
              if (!streamed && ev.reply) botEl.textContent = ev.reply;
              if (ev.settings) {
                settings = ev.settings;
                LumenPage.applyTheme(settings.theme, settings.color_mode);
                syncUI();
              }
              if (ev.mods) renderModsList(ev.mods);
              const metaParts = [];
              if (ev.cached) metaParts.push('из кэша (0 токенов)');
              const ap = ev.applied || {};
              const sKeys = Object.keys(ap.settings_changed || {});
              if (sKeys.length) metaParts.push(`настройки: ${sKeys.join(', ')}`);
              if ((ap.mods_upserted || []).length) metaParts.push(`моды: ${ap.mods_upserted.join(', ')}`);
              if ((ap.actions_executed || []).length) metaParts.push(`действия: ${ap.actions_executed.join(', ')}`);
              if (metaParts.length) {
                const meta = document.createElement('div');
                meta.className = 'agent-msg-meta';
                meta.textContent = metaParts.join(' · ');
                botEl.appendChild(meta);
              }
              box.scrollTop = box.scrollHeight;
            }
          } catch (_) {}
        }
      }
    } catch (_) {
      botEl.textContent = 'Сбой соединения с агентом.';
    } finally {
      agentBusy = false;
      $('agentSendBtn').disabled = false;
    }
  }

  $('agentForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const val = $('agentInput').value;
    $('agentInput').value = '';
    sendAgentPrompt(val);
  });

  document.querySelectorAll('.preset-chip').forEach((chip) => {
    chip.addEventListener('click', () => sendAgentPrompt(chip.dataset.prompt || ''));
  });

  // ---- Built-in In-Process Mods & Plugins ----
  function renderModsList(items) {
    const box = $('modsList');
    if (!items || !items.length) {
      box.innerHTML = '<div class="mod-item"><span class="mod-desc">Модов пока нет.</span></div>';
      return;
    }
    const scopeLbl = { ui: 'Интерфейс', page: 'Сайты', both: 'UI + Сайты' };
    box.innerHTML = items
      .map(
        (m) => `
          <div class="mod-item">
            <div class="mod-info">
              <div class="mod-head">
                <span class="mod-name">${LumenPage.esc(m.name)}</span>
                <span class="mod-tag">${scopeLbl[m.scope] || 'Мод'}</span>
                ${m.builtin ? '<span class="mod-tag">Встроен</span>' : ''}
              </div>
              <div class="mod-desc">${LumenPage.esc(m.description || (m.match && m.match.length ? m.match.join(', ') : ''))}</div>
            </div>
            <div class="mod-actions">
              ${!m.builtin ? `<button type="button" class="btn btn-danger" style="height:28px;padding:0 10px;font-size:12px;" data-mod-del="${LumenPage.esc(m.id)}">Удалить</button>` : ''}
              <button type="button" class="switch ${m.enabled ? 'on' : ''}" role="switch" aria-checked="${!!m.enabled}" data-mod-toggle="${LumenPage.esc(m.id)}"></button>
            </div>
          </div>`
      )
      .join('');

    box.querySelectorAll('[data-mod-toggle]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const r = await fetch('/api/mods/toggle', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id: btn.dataset.modToggle }),
        });
        const d = await r.json();
        if (d.items) renderModsList(d.items);
      });
    });

    box.querySelectorAll('[data-mod-del]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        await fetch(`/api/mods/${encodeURIComponent(btn.dataset.modDel)}`, { method: 'DELETE' });
        loadMods();
      });
    });
  }

  async function loadMods() {
    try {
      const r = await fetch('/api/mods');
      const d = await r.json();
      renderModsList(d.items || []);
    } catch (_) {}
  }

  $('modCreateBtn').addEventListener('click', async () => {
    const name = $('modName').value.trim();
    const chrome_css = $('modChromeCss').value;
    const page_css = $('modPageCss').value;
    const page_js = $('modPageJs').value;
    if (!name || (!chrome_css.trim() && !page_css.trim() && !page_js.trim())) {
      $('modFormStatus').className = 'status-text err';
      $('modFormStatus').textContent = 'Укажите название и хотя бы CSS или JS код.';
      return;
    }
    const r = await fetch('/api/mods', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name,
        scope: $('modScope').value,
        match: $('modMatch').value,
        chrome_css,
        page_css,
        page_js,
        enabled: true,
      }),
    });
    const d = await r.json();
    if (d.ok) {
      $('modName').value = '';
      $('modMatch').value = '';
      $('modChromeCss').value = '';
      $('modPageCss').value = '';
      $('modPageJs').value = '';
      $('modFormStatus').className = 'status-text ok';
      $('modFormStatus').textContent = `Мод «${d.mod.name}» создан и применён.`;
      renderModsList(d.items || []);
    }
  });

  // ---- Proxy ----
  function readProxyPatch() {
    return {
      proxy_type: $('proxyType').value,
      proxy_host: $('proxyHost').value.trim(),
      proxy_port: Math.max(1, Math.min(65535, Number($('proxyPort').value) || 1080)),
      proxy_username: $('proxyUser').value.trim(),
      proxy_password: $('proxyPass').value,
      proxy_blacklist: $('proxyBlacklist').value,
    };
  }

  $('proxySwitch').addEventListener('click', () => {
    const patch = readProxyPatch();
    patch.proxy_enabled = !settings.proxy_enabled;
    save(patch);
  });
  $('bypassLocalSwitch').addEventListener('click', () => save({ proxy_bypass_local: !(settings.proxy_bypass_local !== false) }));
  $('proxySaveBtn').addEventListener('click', async () => {
    await save(readProxyPatch());
    $('proxyStatusText').className = 'status-text ok';
    $('proxyStatusText').textContent = 'Правила прокси применены.';
  });
  $('proxyTestBtn').addEventListener('click', async () => {
    const patch = readProxyPatch();
    await save(patch);
    $('proxyStatusText').className = 'status-text';
    $('proxyStatusText').textContent = 'Проверка подключения...';
    try {
      const r = await fetch('/api/proxy/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      const res = await r.json();
      if (res.ok) {
        $('proxyStatusText').className = 'status-text ok';
        $('proxyStatusText').textContent = `Подключено за ${res.latency_ms} мс`;
      } else {
        $('proxyStatusText').className = 'status-text err';
        $('proxyStatusText').textContent = `Ошибка: ${res.error || 'Не удалось подключиться'}`;
      }
    } catch (_) {
      $('proxyStatusText').className = 'status-text err';
      $('proxyStatusText').textContent = 'Ошибка проверки прокси';
    }
  });

  // ---- Privacy & Translator ----
  $('adblockSwitch').addEventListener('click', () => save({ adblock_enabled: !settings.adblock_enabled }));
  $('sponsorblockSwitch').addEventListener('click', () => save({ sponsorblock_enabled: !(settings.sponsorblock_enabled !== false) }));
  $('clearCacheBtn').addEventListener('click', async () => {
    await LumenPage.action('clear_browsing_data', { history: true, cookies: false, downloads: false });
    $('clearStatus').textContent = 'Кэш и история очищены.';
  });
  $('clearAllBtn').addEventListener('click', async () => {
    await LumenPage.action('clear_browsing_data', { history: true, cookies: true, downloads: true });
    $('clearStatus').textContent = 'Кэш, история, загрузки и куки очищены.';
  });
  $('trLangSelect').addEventListener('change', () => save({ translate_target_lang: $('trLangSelect').value }));
  $('trAutoSwitch').addEventListener('click', () => save({ translate_auto: !settings.translate_auto }));
  $('trSaveBtn').addEventListener('click', async () => {
    await save({ translate_blacklist: $('trBlacklist').value });
    $('trStatusText').className = 'status-text ok';
    $('trStatusText').textContent = 'Список исключений сохранён.';
  });

  // ---- Sync & Chrome Migration ----
  $('openWelcomeBtn').addEventListener('click', () => LumenPage.action('open_internal', { page: 'welcome' }));
  $('openChromeExtBtn').addEventListener('click', async () => {
    try {
      const r = await fetch('/api/chrome/open_extension_folder', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      const d = await r.json();
      if (d.ok) {
        $('chromeExtHint').textContent = `Папка открыта (${d.path}). В Chrome: chrome://extensions → Режим разработчика → Загрузить распакованное.`;
      }
    } catch (_) {}
  });

  async function doSyncAuth(mode) {
    const user = $('sSyncUser').value.trim();
    const pass = $('sSyncPass').value;
    if (!user || pass.length < 4) {
      $('sSyncStatus').className = 'status-text err';
      $('sSyncStatus').textContent = 'Введите логин и пароль (от 4 символов)';
      return;
    }
    $('sSyncStatus').className = 'status-text';
    $('sSyncStatus').textContent = mode === 'register' ? 'Создание аккаунта...' : 'Вход...';
    const r = await fetch(`/api/sync/${mode}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ user, pass }),
    });
    const d = await r.json();
    if (!d.ok) {
      $('sSyncStatus').className = 'status-text err';
      $('sSyncStatus').textContent = d.error || 'Ошибка авторизации';
      return;
    }
    settings = d.settings || settings;
    LumenPage.applyTheme(settings.theme, settings.color_mode);
    syncUI();
  }
  $('sSyncLoginBtn').addEventListener('click', () => doSyncAuth('login'));
  $('sSyncRegBtn').addEventListener('click', () => doSyncAuth('register'));
  $('sSyncNowBtn').addEventListener('click', async () => {
    $('sSyncInStatus').textContent = 'Синхронизация...';
    const r = await fetch('/api/sync/now', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const d = await r.json();
    if (d.ok) {
      settings = d.settings || settings;
      LumenPage.applyTheme(settings.theme, settings.color_mode);
      syncUI();
      $('sSyncInStatus').textContent = 'Данные синхронизированы.';
    } else {
      $('sSyncInStatus').textContent = d.error || 'Ошибка синхронизации';
    }
  });
  $('sSyncLogoutBtn').addEventListener('click', async () => {
    const r = await fetch('/api/sync/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const d = await r.json();
    settings = d.settings || settings;
    syncUI();
  });

  // ---- System, Default Browser, Autostart, Updates & Permissions ----
  let updPollTimer = null;

  function renderUpdateState(st) {
    if (!st) return;
    const statusEl = $('sysUpdateStatus');
    const dlBtn = $('sysDownloadUpdateBtn');
    const applyBtn = $('sysApplyUpdateBtn');
    $('sysUpdateDesc').textContent = `Текущая версия: v${st.current_version || '7.0.0'} · Тихое и дельта-обновление`;

    dlBtn.hidden = true;
    applyBtn.hidden = true;

    if (st.status === 'checking') {
      statusEl.textContent = 'Проверка обновлений на GitHub...';
    } else if (st.status === 'up_to_date') {
      statusEl.textContent = `Установлена актуальная версия (v${st.current_version}).`;
    } else if (st.status === 'available') {
      statusEl.textContent = `Доступна новая версия v${st.latest_version}${st.asset_name ? ` (${st.asset_name})` : ''}.`;
      dlBtn.hidden = !st.download_url;
    } else if (st.status === 'downloading') {
      statusEl.textContent = `Загрузка обновления: ${st.percent || 0}%...`;
      if (!updPollTimer) {
        updPollTimer = setInterval(async () => {
          const r = await fetch('/api/updater/status');
          const s = await r.json();
          renderUpdateState(s);
          if (s.status !== 'downloading') {
            clearInterval(updPollTimer);
            updPollTimer = null;
          }
        }, 700);
      }
    } else if (st.status === 'ready') {
      statusEl.textContent = `Обновление v${st.latest_version} загружено и готово к установке.`;
      applyBtn.hidden = false;
    } else if (st.status === 'error') {
      statusEl.textContent = `Ошибка обновления: ${st.error || 'нет соединения'}`;
    }
  }

  async function loadPermissions() {
    const wrap = $('sysPermsList');
    if (!wrap) return;
    try {
      const r = await fetch('/api/permissions');
      const d = await r.json();
      const items = d.items || [];
      if (!items.length) {
        wrap.innerHTML = '<div class="setting-desc">Нет сохранённых разрешений для сайтов.</div>';
        return;
      }
      wrap.innerHTML = items.map((it) => `
        <div class="setting-row" style="padding:8px 0">
          <div class="setting-info">
            <div class="setting-name">${LumenPage.esc(it.host)} · ${LumenPage.esc(it.label)}</div>
            <div class="setting-desc">Решение: ${it.decision === 'allow' ? 'Разрешено' : 'Заблокировано'}</div>
          </div>
          <button type="button" class="btn btn-sm" data-reset-perm-host="${LumenPage.esc(it.host)}" data-reset-perm-kind="${LumenPage.esc(it.kind)}">Сбросить</button>
        </div>
      `).join('');
      wrap.querySelectorAll('[data-reset-perm-host]').forEach((b) => {
        b.addEventListener('click', async () => {
          await fetch('/api/permissions', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ host: b.dataset.resetPermHost, kind: b.dataset.resetPermKind, decision: 'ask' }),
          });
          loadPermissions();
        });
      });
    } catch (_) {}
  }

  async function refreshSystemStatus() {
    try {
      const [sr, ur] = await Promise.all([fetch('/api/system/status'), fetch('/api/updater/status')]);
      const sys = await sr.json();
      const upd = await ur.json();
      setSwitch($('sysAutostartSwitch'), !!sys.autostart);
      const defs = sys.defaults || {};
      const parts = [
        `http/https: ${defs.is_default ? 'да' : 'нет'}`,
        `.html: ${defs.html ? 'да' : 'нет'}`,
        `.pdf: ${defs.pdf ? 'да' : 'нет'}`,
      ];
      $('sysDefaultDesc').textContent = `${sys.registered ? 'Зарегистрирован в Windows' : 'Не зарегистрирован'} (${parts.join(', ')})`;
      $('sysShortcutsDesc').textContent = `Пуск: ${sys.start_menu_shortcut ? 'есть' : 'нет'} · Рабочий стол: ${sys.desktop_shortcut ? 'есть' : 'нет'}`;
      renderUpdateState(upd);
      loadPermissions();
    } catch (_) {}
  }

  $('sysMakeDefaultBtn').addEventListener('click', async () => {
    $('sysDefaultDesc').textContent = 'Регистрация ассоциаций и открытие настроек Windows...';
    const r = await fetch('/api/system/register_default', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ create_shortcut: true, open_settings: true }),
    });
    const d = await r.json();
    if (d.ok) {
      $('sysDefaultDesc').textContent = 'Ассоциации зарегистрированы. Выберите Lumen Browser в открывшемся окне Windows.';
      refreshSystemStatus();
    }
  });

  $('sysAutostartSwitch').addEventListener('click', async () => {
    const cur = $('sysAutostartSwitch').classList.contains('on');
    const r = await fetch('/api/system/autostart', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled: !cur }),
    });
    const d = await r.json();
    if (d.status) setSwitch($('sysAutostartSwitch'), !!d.status.autostart);
  });

  $('sysStartShortcutBtn').addEventListener('click', async () => {
    await fetch('/api/system/shortcuts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ start_menu: true, desktop: false }),
    });
    refreshSystemStatus();
  });

  $('sysDeskShortcutBtn').addEventListener('click', async () => {
    await fetch('/api/system/shortcuts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ start_menu: false, desktop: true }),
    });
    refreshSystemStatus();
  });

  $('sysAutoUpdateSwitch').addEventListener('click', () => save({ auto_update_enabled: !(settings.auto_update_enabled !== false) }));
  $('sysPasswordsSwitch').addEventListener('click', () => save({ passwords_enabled: !(settings.passwords_enabled !== false) }));
  $('sysPasswordsSyncSwitch').addEventListener('click', () => save({ passwords_sync_enabled: !(settings.passwords_sync_enabled !== false) }));
  $('sysOpenPasswordsBtn').addEventListener('click', () => LumenPage.action('open_internal', { page: 'passwords' }));
  $('sysRefreshPermsBtn').addEventListener('click', loadPermissions);

  $('sysCheckUpdateBtn').addEventListener('click', async () => {
    $('sysUpdateStatus').textContent = 'Проверка релизов GitHub...';
    const r = await fetch('/api/updater/check', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    renderUpdateState(await r.json());
  });
  $('sysDownloadUpdateBtn').addEventListener('click', async () => {
    const r = await fetch('/api/updater/download', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    renderUpdateState(await r.json());
  });
  $('sysApplyUpdateBtn').addEventListener('click', async () => {
    $('sysUpdateStatus').textContent = 'Запуск тихого обновления и перезапуск...';
    const r = await fetch('/api/updater/apply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ silent: true, relaunch: true }),
    });
    const d = await r.json();
    if (!d.ok) $('sysUpdateStatus').textContent = d.error || 'Не удалось применить обновление';
  });

  window.addEventListener('lumen-theme', (e) => {
    settings.theme = e.detail.theme;
    settings.color_mode = e.detail.colorMode;
    syncUI();
  });

  syncUI();
  refreshTelemetryAndCache();
  loadMods();
  refreshSystemStatus();
  setInterval(refreshTelemetryAndCache, 4000);
})();
