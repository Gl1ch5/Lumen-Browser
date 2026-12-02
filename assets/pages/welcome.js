(async () => {
  let settings = await LumenPage.initTheme();

  const els = {
    chromeScanDesc: document.getElementById('chromeScanDesc'),
    chromeProfileSelect: document.getElementById('chromeProfileSelect'),
    chkBookmarks: document.getElementById('chkBookmarks'),
    chkShortcuts: document.getElementById('chkShortcuts'),
    chkCookies: document.getElementById('chkCookies'),
    chkHistory: document.getElementById('chkHistory'),
    metaBookmarks: document.getElementById('metaBookmarks'),
    metaShortcuts: document.getElementById('metaShortcuts'),
    metaCookies: document.getElementById('metaCookies'),
    metaHistory: document.getElementById('metaHistory'),
    btnImportChrome: document.getElementById('btnImportChrome'),
    btnOpenChromeExt: document.getElementById('btnOpenChromeExt'),
    cookiesFileInput: document.getElementById('cookiesFileInput'),
    chromeStatusBox: document.getElementById('chromeStatusBox'),
    chromeStatusText: document.getElementById('chromeStatusText'),
    btnCloseChromeRetry: document.getElementById('btnCloseChromeRetry'),

    syncLoggedOut: document.getElementById('syncLoggedOut'),
    syncLoggedIn: document.getElementById('syncLoggedIn'),
    syncUser: document.getElementById('syncUser'),
    syncPass: document.getElementById('syncPass'),
    btnSyncLogin: document.getElementById('btnSyncLogin'),
    btnSyncRegister: document.getElementById('btnSyncRegister'),
    syncAccountInfo: document.getElementById('syncAccountInfo'),
    btnSyncNow: document.getElementById('btnSyncNow'),
    btnSyncLogout: document.getElementById('btnSyncLogout'),
    syncStatusBox: document.getElementById('syncStatusBox'),
    syncStatusText: document.getElementById('syncStatusText'),

    trLangSelect: document.getElementById('trLangSelect'),
    trAutoSwitch: document.getElementById('trAutoSwitch'),
    btnSkipTop: document.getElementById('btnSkipTop'),
    btnFinish: document.getElementById('btnFinish'),
  };

  let chromeProfiles = [];

  function showChromeStatus(text, kind = '') {
    els.chromeStatusBox.hidden = false;
    els.chromeStatusBox.className = 'w-notice' + (kind ? ' ' + kind : '');
    els.chromeStatusText.textContent = text;
  }

  function showSyncStatus(text, kind = '') {
    els.syncStatusBox.hidden = false;
    els.syncStatusBox.className = 'w-notice' + (kind ? ' ' + kind : '');
    els.syncStatusText.textContent = text;
  }

  function syncSettingsUI() {
    els.trLangSelect.value = settings.translate_target_lang || 'ru';
    const autoOn = !!settings.translate_auto;
    els.trAutoSwitch.classList.toggle('on', autoOn);
    els.trAutoSwitch.setAttribute('aria-checked', String(autoOn));

    const signedIn = !!(settings.sync_user && settings.sync_token);
    els.syncLoggedOut.hidden = signedIn;
    els.syncLoggedIn.hidden = !signedIn;
    if (signedIn) {
      els.syncAccountInfo.textContent = `Аккаунт: ${settings.sync_user}`;
    }
  }

  function updateProfileMeta() {
    const id = els.chromeProfileSelect.value;
    const p = chromeProfiles.find((x) => x.id === id) || chromeProfiles[0];
    if (!p) return;
    els.metaBookmarks.textContent = `${p.bookmarks_count}`;
    els.metaShortcuts.textContent = `${p.shortcuts_count}`;
    els.metaHistory.textContent = p.has_history ? 'доступна' : 'нет';
    els.metaCookies.textContent = p.has_cookies
      ? (p.cookies_locked ? 'Chrome открыт' : 'готово')
      : 'нет';
  }

  async function inspectChrome() {
    try {
      const r = await fetch('/api/chrome/inspect');
      const d = await r.json();
      chromeProfiles = d.profiles || [];
      if (!d.installed || !chromeProfiles.length) {
        els.chromeScanDesc.textContent = 'Google Chrome на этом ПК не найден. Можно загрузить cookies из файла.';
        els.btnImportChrome.disabled = true;
        return;
      }
      els.chromeScanDesc.textContent = `Найдено профилей: ${chromeProfiles.length}`;
      if (chromeProfiles.length > 1) {
        els.chromeProfileSelect.hidden = false;
      }
      els.chromeProfileSelect.innerHTML = chromeProfiles
        .map((p) => `<option value="${LumenPage.esc(p.id)}">${LumenPage.esc(p.name)} (${p.bookmarks_count})</option>`)
        .join('');
      updateProfileMeta();
    } catch (e) {
      els.chromeScanDesc.textContent = 'Не удалось проверить профили Chrome.';
    }
  }

  async function runChromeImport(closeChromeIfLocked = false) {
    const profile = els.chromeProfileSelect.value || (chromeProfiles[0] && chromeProfiles[0].id) || 'Default';
    els.btnImportChrome.disabled = true;
    els.btnCloseChromeRetry.hidden = true;
    showChromeStatus('Выполняется перенос данных из Chrome...');
    try {
      const r = await fetch('/api/chrome/import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          profile,
          bookmarks: els.chkBookmarks.checked,
          shortcuts: els.chkShortcuts.checked,
          history: els.chkHistory.checked,
          cookies: els.chkCookies.checked,
          close_chrome: closeChromeIfLocked,
        }),
      });
      const d = await r.json();
      if (!d.ok) {
        showChromeStatus(d.error || 'Ошибка импорта', 'err');
        return;
      }
      const parts = [];
      if (d.bookmarks_imported) parts.push(`закладок: ${d.bookmarks_imported}`);
      if (d.shortcuts_imported) parts.push(`быстрых кнопок: ${d.shortcuts_imported}`);
      if (d.history_imported) parts.push(`история: ${d.history_imported}`);
      if (d.cookies_imported) parts.push(`куки: ${d.cookies_imported}`);

      if (d.cookies_locked) {
        const msg = (parts.length ? `Перенесено (${parts.join(', ')}). ` : '') +
          'Файл Cookies занят запущенным Chrome.';
        showChromeStatus(msg, '');
        els.btnCloseChromeRetry.hidden = false;
      } else if (d.cookies_v20_skipped > 0) {
        const msg = (parts.length ? `Перенесено (${parts.join(', ')}). ` : '') +
          `Пропущено ${d.cookies_v20_skipped} куки с защитой Chrome v20 (App-Bound). Для переноса активных сессий (например, GitHub) экспортируйте cookies.json / cookies.txt и выберите файл выше.`;
        showChromeStatus(msg, '');
      } else {
        showChromeStatus(
          parts.length ? `Готово! Перенесено — ${parts.join(', ')}.` : 'Новых данных не найдено.',
          'ok'
        );
      }
      inspectChrome();
    } catch (e) {
      showChromeStatus('Ошибка при обращении к импортёру Chrome.', 'err');
    } finally {
      els.btnImportChrome.disabled = false;
    }
  }

  els.chromeProfileSelect.addEventListener('change', updateProfileMeta);
  els.btnImportChrome.addEventListener('click', () => runChromeImport(false));
  els.btnCloseChromeRetry.addEventListener('click', () => runChromeImport(true));

  if (els.btnOpenChromeExt) {
    els.btnOpenChromeExt.addEventListener('click', async () => {
      try {
        const r = await fetch('/api/chrome/open_extension_folder', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        const d = await r.json();
        if (d.ok) {
          showChromeStatus(
            `Папка расширения открыта (${d.path}). В Chrome откройте chrome://extensions → Режим разработчика → Загрузить распакованное → выберите эту папку, затем нажмите «Перенести всё в Lumen».`,
            'ok'
          );
        } else {
          showChromeStatus(d.error || 'Не удалось открыть папку расширения.', 'err');
        }
      } catch (e) {
        showChromeStatus('Ошибка при открытии папки расширения.', 'err');
      }
    });
  }

  els.cookiesFileInput.addEventListener('change', async () => {
    const file = els.cookiesFileInput.files && els.cookiesFileInput.files[0];
    if (!file) return;
    try {
      const content = await file.text();
      const r = await fetch('/api/chrome/import_cookies_file', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content }),
      });
      const d = await r.json();
      if (d.ok) {
        if (d.bundle) {
          const parts = [];
          if (d.count) parts.push(`куки: ${d.count}`);
          if (d.tabs_opened) parts.push(`вкладок: ${d.tabs_opened}`);
          if (d.bookmarks_imported) parts.push(`закладок: ${d.bookmarks_imported}`);
          if (d.shortcuts_imported) parts.push(`быстрых кнопок: ${d.shortcuts_imported}`);
          if (d.history_imported) parts.push(`история: ${d.history_imported}`);
          showChromeStatus(
            parts.length ? `Готово! Импортировано из файла — ${parts.join(', ')}.` : 'Файл импортирован.',
            'ok'
          );
        } else {
          showChromeStatus(`Импортировано куки из файла: ${d.count}`, 'ok');
        }
      } else {
        showChromeStatus(d.error || 'Не удалось распознать файл cookies', 'err');
      }
    } catch (e) {
      showChromeStatus('Ошибка чтения файла cookies', 'err');
    }
    els.cookiesFileInput.value = '';
  });
  async function doSyncAuth(mode) {
    const user = els.syncUser.value.trim();
    const pass = els.syncPass.value;
    if (!user || pass.length < 4) {
      showSyncStatus('Введите логин и пароль (от 4 символов)', 'err');
      return;
    }
    showSyncStatus(mode === 'register' ? 'Создание аккаунта...' : 'Вход и синхронизация...');
    try {
      const r = await fetch(`/api/sync/${mode}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user, pass }),
      });
      const d = await r.json();
      if (!d.ok) {
        showSyncStatus(d.error || 'Ошибка авторизации', 'err');
        return;
      }
      settings = d.settings || (await (await fetch('/api/settings')).json());
      LumenPage.applyTheme(settings.theme, settings.color_mode);
      syncSettingsUI();
      showSyncStatus(`Синхронизация подключена (${d.user})`, 'ok');
    } catch (e) {
      showSyncStatus('Сервер синхронизации недоступен', 'err');
    }
  }

  els.btnSyncLogin.addEventListener('click', () => doSyncAuth('login'));
  els.btnSyncRegister.addEventListener('click', () => doSyncAuth('register'));

  els.btnSyncNow.addEventListener('click', async () => {
    showSyncStatus('Синхронизация...');
    const r = await fetch('/api/sync/now', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const d = await r.json();
    if (d.ok) {
      settings = d.settings || settings;
      syncSettingsUI();
      showSyncStatus('Данные синхронизированы', 'ok');
    } else {
      showSyncStatus(d.error || 'Ошибка синхронизации', 'err');
    }
  });

  els.btnSyncLogout.addEventListener('click', async () => {
    const r = await fetch('/api/sync/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const d = await r.json();
    settings = d.settings || settings;
    syncSettingsUI();
    showSyncStatus('Вышли из аккаунта синхронизации');
  });

  async function saveTranslatorPatch(patch) {
    const r = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
    settings = await r.json();
    syncSettingsUI();
  }

  els.trLangSelect.addEventListener('change', () => saveTranslatorPatch({ translate_target_lang: els.trLangSelect.value }));
  els.trAutoSwitch.addEventListener('click', () => saveTranslatorPatch({ translate_auto: !settings.translate_auto }));

  async function finishOnboarding() {
    await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ onboarding_done: true }),
    });
    await LumenPage.action('navigate', { url: 'lumen://newtab' });
  }

  els.btnSkipTop.addEventListener('click', finishOnboarding);
  els.btnFinish.addEventListener('click', finishOnboarding);

  syncSettingsUI();
  inspectChrome();
})();
