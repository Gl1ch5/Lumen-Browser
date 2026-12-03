/* Extensible client-side UI localization for Lumen Browser (ru / en, ready for additional locales). */
window.LumenI18n = (() => {
  const DICTS = {
    ru: {
      // Navigation & Home
      'nav.bookmarks': 'Закладки',
      'nav.history': 'История',
      'nav.downloads': 'Загрузки',
      'nav.passwords': 'Пароли',
      'nav.settings': 'Настройки',
      'home.title': 'Новая вкладка',
      'home.search_placeholder': 'Поиск или адрес сайта',
      'home.add': 'Добавить',
      'home.add_title': 'Название',
      'home.add_url': 'https://example.com',
      'home.cancel': 'Отмена',
      'home.bg': 'Фон',
      'home.customize': 'Кастомизировать',
      'home.customize_title': 'Кастомизация главного экрана',
      'home.tab_grid': 'Сетка',
      'home.tab_layout': 'Макет',
      'home.tab_bg': 'Фон',
      'home.bg_title': 'Фон новой вкладки',
      'home.bg_close': 'Закрыть',
      'home.bg_clean': 'Чистый',
      'home.bg_ambient': 'Живой',
      'home.bg_custom': 'Видео / Фото',
      'home.bg_upload': 'Загрузить файл',
      'home.bg_url_placeholder': 'Ссылка на MP4 / WebM / фото...',
      'home.bg_url_btn': 'Скачать в кэш',
      'home.bg_reset': 'Сброс',
      'home.bg_dim': 'Затемнение',
      'home.bg_blur': 'Размытие',
      'home.bg_clock': 'Часы',
      'home.bg_hint': 'Видео кэшируется локально и ставится на паузу в фоне.',
      'home.default_prompt': 'Сделать Lumen браузером по умолчанию (сайты, HTML, PDF)',
      'home.default_btn': 'Выбрать',
      'home.hide': 'Скрыть',

      // Downloads
      'dl.title': 'Загрузки',
      'dl.clear_finished': 'Очистить завершённые',
      'dl.search': 'Поиск по имени файла или адресу...',
      'dl.filter_all': 'Все',
      'dl.filter_docs': 'Документы',
      'dl.filter_media': 'Медиа',
      'dl.filter_archive': 'Архивы',
      'dl.filter_executable': 'Программы',
      'dl.empty': 'Загрузок пока нет.',
      'dl.done': 'Готово',
      'dl.moved': 'файл перемещён',
      'dl.paused': 'На паузе',
      'dl.interrupted': 'Прервано',
      'dl.pause': 'Пауза',
      'dl.resume': 'Продолжить',
      'dl.cancel': 'Отмена',
      'dl.retry': 'Повторить',
      'dl.preview': 'Просмотр',
      'dl.open': 'Открыть',
      'dl.folder': 'Папка',
      'dl.link': 'Ссылка',
      'dl.copied': 'Скопировано',
      'dl.hide': 'Скрыть',
      'dl.remove': 'Удалить',
      'dl.preview_title': 'Предпросмотр',
      'dl.in_tab': 'Во вкладке',
      'dl.close': 'Закрыть',

      // Menu & Overlays
      'menu.new_tab': 'Новая вкладка',
      'menu.new_window': 'Новое окно',
      'menu.new_private': 'Приватная вкладка',
      'menu.history': 'История',
      'menu.bookmarks': 'Закладки',
      'menu.downloads': 'Загрузки',
      'menu.passwords': 'Пароли',
      'menu.reading': 'Список для чтения',
      'menu.tab_search': 'Поиск вкладок',
      'menu.zoom': 'Масштаб',
      'menu.find': 'Найти на странице',
      'menu.print': 'Печать / PDF',
      'menu.taskmanager': 'Диспетчер задач',
      'menu.style': 'Стиль',
      'menu.theme': 'Тема',
      'menu.dark': 'Тёмная',
      'menu.light': 'Светлая',
      'menu.switch': 'Сменить',
      'menu.toggle': 'Перекл.',
      'menu.ram_free': 'Сбросить',
      'menu.settings': 'Настройки',
      'menu.update': 'Доступно обновление',
      'menu.install': 'Установить',

      // Tools overlay
      'tools.adaptive': 'Адаптивный цвет панели',
      'tools.auto_dark': 'Авто-тёмная для сайтов',
      'tools.site_font': 'Шрифт активного сайта',
      'tools.sponsorblock': 'YouTube SponsorBlock',
      'tools.adblock': 'Блокировка трекеров',
      'tools.proxy': 'Прокси',
      'tools.proxy_wl_add': 'В белый список прокси',
      'tools.proxy_wl_remove': 'Убрать из белого списка',
      'tools.proxy_whitelisted': 'В списке',
      'tools.proxy_proxied': 'Прокси',
      'tools.proxy_direct': 'Прямое',
      'tools.proxy_site_only': 'Сайт',
      'tools.cookies': 'Cookie Extractor',
      'tools.unlock_copy': 'Разблокировать копирование',
      'tools.pip': 'Картинка в картинке',
      'tools.reader': 'Режим чтения',
      'tools.save_reading': 'В список для чтения',
      'tools.screenshot': 'Скриншот страницы (PNG)',
      'tools.passwords': 'Менеджер паролей',
      'tools.devtools': 'Инструменты разработчика',
      'tools.proxy_settings': 'Настройки прокси',
      'tools.free_idle': 'Освободить',

      // Settings categories & key labels
      'set.brand': 'Настройки',
      'set.cat_appearance': 'Внешний вид',
      'set.cat_icon': 'Иконка приложения',
      'set.cat_performance': 'Память и кэш',
      'set.cat_agent': 'AI-агент',
      'set.cat_mods': 'Моды и плагины',
      'set.cat_proxy': 'Прокси и сеть',
      'set.cat_privacy': 'Приватность и перевод',
      'set.cat_sync': 'Синхронизация',
      'set.cat_system': 'Система и обновления',
      'set.lang_name': 'Язык интерфейса',
      'set.lang_desc': 'Применяется ко всем меню и страницам браузера',
      'set.color_mode': 'Цветовой режим',
      'set.color_mode_desc': 'Применяется к панели, меню и веб-сайтам',
      'set.dark': 'Тёмный',
      'set.light': 'Светлый',
      'set.bar_height': 'Высота верхней панели',
      'set.adaptive': 'Адаптивная окраска под сайт',
      'set.auto_dark': 'Авто-тёмная тема для светлых сайтов',
      'set.adaptive_font': 'Шрифт активного сайта',
      'set.search_engine': 'Поисковая система',

      // Passwords & Task Manager
      'pw.title': 'Менеджер паролей',
      'pw.add': 'Добавить пароль',
      'pw.gen_title': 'Генератор паролей',
      'pw.gen_btn': 'Сгенерировать',
      'pw.copy': 'Копировать',
      'pw.search': 'Поиск по сайту или логину...',
      'tm.title': 'Диспетчер задач',
      'tm.free': 'Освободить память',
      'tm.ram': 'Общая память процесса',
      'tm.tabs': 'Активные / Всего вкладок',
      'tm.procs': 'Окон / Процессов',
    },
    en: {
      // Navigation & Home
      'nav.bookmarks': 'Bookmarks',
      'nav.history': 'History',
      'nav.downloads': 'Downloads',
      'nav.passwords': 'Passwords',
      'nav.settings': 'Settings',
      'home.title': 'New Tab',
      'home.search_placeholder': 'Search or enter address',
      'home.add': 'Add',
      'home.add_title': 'Title',
      'home.add_url': 'https://example.com',
      'home.cancel': 'Cancel',
      'home.bg': 'Wallpaper',
      'home.customize': 'Customize',
      'home.customize_title': 'Customize Home Screen',
      'home.tab_grid': 'Grid',
      'home.tab_layout': 'Layout',
      'home.tab_bg': 'Background',
      'home.bg_title': 'New Tab Wallpaper',
      'home.bg_close': 'Close',
      'home.bg_clean': 'Clean',
      'home.bg_ambient': 'Ambient',
      'home.bg_custom': 'Video / Photo',
      'home.bg_upload': 'Upload file',
      'home.bg_url_placeholder': 'Direct MP4 / WebM / image URL...',
      'home.bg_url_btn': 'Download & cache',
      'home.bg_reset': 'Reset',
      'home.bg_dim': 'Dimming',
      'home.bg_blur': 'Blur',
      'home.bg_clock': 'Clock',
      'home.bg_hint': 'Video is cached locally and pauses automatically in background.',
      'home.default_prompt': 'Set Lumen as default browser (web, HTML, PDF)',
      'home.default_btn': 'Set default',
      'home.hide': 'Dismiss',

      // Downloads
      'dl.title': 'Downloads',
      'dl.clear_finished': 'Clear finished',
      'dl.search': 'Search by filename or URL...',
      'dl.filter_all': 'All',
      'dl.filter_docs': 'Documents',
      'dl.filter_media': 'Media',
      'dl.filter_archive': 'Archives',
      'dl.filter_executable': 'Apps',
      'dl.empty': 'No downloads yet.',
      'dl.done': 'Completed',
      'dl.moved': 'file moved',
      'dl.paused': 'Paused',
      'dl.interrupted': 'Interrupted',
      'dl.pause': 'Pause',
      'dl.resume': 'Resume',
      'dl.cancel': 'Cancel',
      'dl.retry': 'Retry',
      'dl.preview': 'Preview',
      'dl.open': 'Open',
      'dl.folder': 'Folder',
      'dl.link': 'Copy link',
      'dl.copied': 'Copied',
      'dl.hide': 'Hide',
      'dl.remove': 'Remove',
      'dl.preview_title': 'Preview',
      'dl.in_tab': 'Open tab',
      'dl.close': 'Close',

      // Menu & Overlays
      'menu.new_tab': 'New Tab',
      'menu.new_window': 'New Window',
      'menu.new_private': 'New Private Tab',
      'menu.history': 'History',
      'menu.bookmarks': 'Bookmarks',
      'menu.downloads': 'Downloads',
      'menu.passwords': 'Passwords',
      'menu.reading': 'Reading List',
      'menu.tab_search': 'Search Tabs',
      'menu.zoom': 'Zoom',
      'menu.find': 'Find in Page',
      'menu.print': 'Print / Save PDF',
      'menu.taskmanager': 'Task Manager',
      'menu.style': 'Style',
      'menu.theme': 'Theme',
      'menu.dark': 'Dark',
      'menu.light': 'Light',
      'menu.switch': 'Switch',
      'menu.toggle': 'Toggle',
      'menu.ram_free': 'Free',
      'menu.settings': 'Settings',
      'menu.update': 'Update available',
      'menu.install': 'Install',

      // Tools overlay
      'tools.adaptive': 'Adaptive site tint',
      'tools.auto_dark': 'Auto-dark light sites',
      'tools.site_font': 'Use website font',
      'tools.sponsorblock': 'YouTube SponsorBlock',
      'tools.adblock': 'Tracker blocker',
      'tools.proxy': 'Proxy',
      'tools.proxy_wl_add': 'Add to proxy whitelist',
      'tools.proxy_wl_remove': 'Remove from whitelist',
      'tools.proxy_whitelisted': 'Bypass',
      'tools.proxy_proxied': 'Proxied',
      'tools.proxy_direct': 'Direct',
      'tools.proxy_site_only': 'Site',
      'tools.cookies': 'Cookie Extractor',
      'tools.unlock_copy': 'Unlock copy & right-click',
      'tools.pip': 'Picture-in-Picture',
      'tools.reader': 'Reader Mode',
      'tools.save_reading': 'Save to Reading List',
      'tools.screenshot': 'Save Screenshot (PNG)',
      'tools.passwords': 'Password Manager',
      'tools.devtools': 'Developer Tools',
      'tools.proxy_settings': 'Proxy settings',
      'tools.free_idle': 'Free idle',

      // Settings categories & key labels
      'set.brand': 'Settings',
      'set.cat_appearance': 'Appearance',
      'set.cat_icon': 'App Icon',
      'set.cat_performance': 'Memory & Cache',
      'set.cat_agent': 'AI Agent',
      'set.cat_mods': 'Mods & Plugins',
      'set.cat_proxy': 'Proxy & Network',
      'set.cat_privacy': 'Privacy & Translate',
      'set.cat_sync': 'Sync',
      'set.cat_system': 'System & Updates',
      'set.lang_name': 'Interface language',
      'set.lang_desc': 'Applies to browser menus and internal pages',
      'set.color_mode': 'Color mode',
      'set.color_mode_desc': 'Applies to toolbar, menus, and websites',
      'set.dark': 'Dark',
      'set.light': 'Light',
      'set.bar_height': 'Top bar height',
      'set.adaptive': 'Adaptive site tint',
      'set.auto_dark': 'Auto-dark for light websites',
      'set.adaptive_font': 'Use website font',
      'set.search_engine': 'Search engine',

      // Passwords & Task Manager
      'pw.title': 'Password Manager',
      'pw.add': 'Add password',
      'pw.gen_title': 'Password Generator',
      'pw.gen_btn': 'Generate',
      'pw.copy': 'Copy',
      'pw.search': 'Search by site or username...',
      'tm.title': 'Task Manager',
      'tm.free': 'Free memory',
      'tm.ram': 'Total process memory',
      'tm.tabs': 'Live / Total tabs',
      'tm.procs': 'Windows / Processes',
    },
  };

  let currentLang = 'ru';

  function setLang(lang) {
    currentLang = DICTS[lang] ? lang : 'ru';
    document.documentElement.lang = currentLang;
    applyToDom();
  }

  function getLang() {
    return currentLang;
  }

  function t(key, fallback) {
    const dict = DICTS[currentLang] || DICTS.ru;
    return dict[key] ?? DICTS.ru[key] ?? fallback ?? key;
  }

  function applyToDom(root = document) {
    root.querySelectorAll('[data-i18n]').forEach((el) => {
      const k = el.getAttribute('data-i18n');
      if (k) el.textContent = t(k, el.textContent);
    });
    root.querySelectorAll('[data-i18n-placeholder]').forEach((el) => {
      const k = el.getAttribute('data-i18n-placeholder');
      if (k) el.setAttribute('placeholder', t(k, el.getAttribute('placeholder') || ''));
    });
    root.querySelectorAll('[data-i18n-title]').forEach((el) => {
      const k = el.getAttribute('data-i18n-title');
      if (k) el.setAttribute('title', t(k, el.getAttribute('title') || ''));
    });
  }

  function registerLocale(code, entries) {
    if (!code || !entries || typeof entries !== 'object') return;
    DICTS[code] = Object.assign({}, DICTS.en, entries);
  }

  return { setLang, getLang, t, applyToDom, registerLocale, locales: () => Object.keys(DICTS) };
})();
