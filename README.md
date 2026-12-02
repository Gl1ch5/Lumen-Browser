# Lumen Browser

A fast, ultra-minimalist single-row desktop browser for Windows 11 built on Python + Edge WebView2 (`pythonnet` / `WinForms`). Designed to keep RAM low, remove visual clutter, and ship everyday power tools right out of the box.

![Lumen Browser Home](docs/screenshots/home.png)

## Feature Showcase

| Custom Right-Click Menu | First-Run Setup & Chrome Import | Tools & Extensions |
| :---: | :---: | :---: |
| ![Custom Context Menu](docs/screenshots/context_menu.png) | ![Welcome & Chrome Migration](docs/screenshots/welcome.png) | ![Tools Popover](docs/screenshots/tools.png) |

| Settings & Themes | macOS Theme + Menu |
| :---: | :---: |
| ![Settings](docs/screenshots/settings.png) | ![macOS Style](docs/screenshots/macos_menu.png) |

## What's Inside

- **Ultra-slim 34px single-row bar**: tabs, navigation (`Back` / `Forward` / `Reload`), shortened URL pill, proxy padlock, tools button, and universal menu/downloads indicator in one symmetric row.
- **Custom Themed Context Menu (Right-Click)**:
  - Replaces the stock WebView2 menu with a compact themed menu (`Back`, `Forward`, `Reload`, `Translate` strip at the top).
  - **One-click Save Image / Video Frame as JPG**: right-click any image, canvas, CSS background, or **paused/playing video** (including YouTube) and save directly to `Downloads` as a `.jpg` with zero confirmation dialogs.
  - **Built-in Page & Selection Translator**: translates full pages or selected text using free APIs, with a floating `Original` / `Never translate site` bar and a configurable domain blacklist.
  - **Quick actions**: open/copy link, copy/search/translate selection, Picture-in-Picture, unlock copy/right-click, print/PDF, DevTools.
- **First-Run Onboarding (`lumen://welcome`), Chrome Migration & 1-Click Chrome Extension**:
  - Includes a Manifest V3 **Chrome Sync Extension** (`chrome-extension/`) that transfers **all active sessions & cookies** (bypassing Chrome `v20` App-Bound encryption, preserving `HttpOnly`, `Secure`, `SameSite`, `__Host-`, `__Secure-`), **open tabs**, **bookmarks**, **top sites**, and **history** directly into Lumen Browser in one click over localhost (`127.0.0.1:47891`), with offline `.json` export fallback.
  - Also supports direct local Chrome profile import and JSON/`cookies.txt` import.
- **Lightweight Account Sync (`login + password`)**:
  - Syncs settings, bookmarks, shortcuts, recent history, and translator/proxy blacklists across devices using just a username and password (from 4+ chars / 6 digits, no email or verification codes).
- **Adaptive Tab & URL Strip**: automatically compacts the URL pill (`url-compact` / `url-mini`) and collapses tabs down to `26px` icon tiles when many tabs are open; supports drag-to-reorder, pinning, muting, sleeping, and middle-click close.
- **Three Built-in Themes + Custom Scrollbars**:
  - **Windows 11 Fluent UI** (default), **macOS**, and **One UI**, each with Dark/Light modes and custom scrollbars injected into websites.
- **Adaptive Site Tint, Auto-Dark & Website Font Mode**:
  - Blends the top bar and accent color into the active website with automatic WCAG contrast checks, darkens bright white sites in Dark mode without inverting media, and optionally adapts UI fonts to the active website.
- **Built-in Proxy & Instant Blacklist Bypass**:
  - Supports **HTTP**, **HTTPS**, **SOCKS4/4a**, and **SOCKS5** via an in-process async IOCP router (`127.0.0.1`) with instant toggling, CIDR/wildcard bypass rules, and immediate drop of stale tunnels.
- **Built-in Power Tools (`Tools` button)**:
  - **Cookie Extractor** (inspect, copy JSON or Netscape `cookies.txt`), **YouTube SponsorBlock**, **Tracker Blocker**, **Unlock Copy & Right-Click**, **Picture-in-Picture**, and live **RAM telemetry / Free idle**.
- **Low-RAM Engine & Unified Task Manager Grouping**: shared WebView2 environment, lazy session restore (`0 MB` for background tabs until clicked), automatic `TrySuspendAsync` tab sleeping, deep tab unloading, Win32 AppUserModelID + Job Object lifecycle, and `--onedir` installer layout so Windows Task Manager groups Lumen Browser and all child WebView2 processes under one **Lumen Browser** entry showing total combined RAM.
- **Native Windows Installer (`LumenBrowserSetup.exe`), Default Browser, Autostart & Auto-Updater**:
  - Registers HKCU file/protocol handlers (`http://`, `https://`, `.html`, `.htm`, `.mhtml`, `.pdf`, `.svg`, `.webp`, `.avif`), Start Menu / Desktop shortcuts, optional Windows logon autostart, and Uninstall entry (no UAC admin required).
  - Checks GitHub Releases automatically with delta/silent updates (`--silent --update`).
- **Multi-Window, Tab Tear-Off & Single-Instance IPC**:
  - Drag any tab outside the tab strip (or right-click -> *Move to New Window*) to tear it off into a fresh browser window while preserving the live WebView2 session.
  - External links and `.html`/`.pdf` files opened from Windows route via authenticated localhost IPC directly into the running window.
- **Password Manager (`lumen://passwords`) & E2E Sync**:
  - Windows DPAPI-encrypted local vault, AES-256-GCM end-to-end encrypted cloud sync, built-in strong password generator, and automatic form capture/autofill.
- **Advanced Downloads, Built-in PDF/Media Viewer (`lumen://viewer`) & Crash Recovery**:
  - Live download speed and ETA, category filters (PDF/Docs, Media, Archives, Programs), inline preview for PDF/images/video/audio/text with HTTP Range streaming.
  - Automatic renderer crash recovery (`ProcessFailed`) that preserves scroll position and non-password form inputs with crash-loop protection.
- **Chrome-Parity Built-ins**:
  - Per-site permissions manager (camera, microphone, geolocation, notifications, clipboard), Reader Mode & Reading List (`lumen://reading`), Tab Search (`Ctrl+Shift+A`), Browser Task Manager (`Shift+Esc`, `lumen://taskmanager`), and 1-click PNG viewport screenshots.

## Shortcuts

- `Ctrl+T` New tab | `Ctrl+N` New window | `Ctrl+Shift+N` Private tab | `Ctrl+W` Close tab | `Ctrl+Shift+T` Reopen closed tab
- `Ctrl+L` / `Alt+D` Address bar | `Ctrl+F` Find in page | `Ctrl+D` Bookmark | `Ctrl+Shift+A` Tab Search
- `Ctrl+H` History | `Ctrl+J` Downloads | `Ctrl+B` Bookmarks | `Ctrl+Shift+P` Passwords | `Ctrl+,` Settings | `Shift+Esc` Task Manager
- `Ctrl+Tab` / `Ctrl+Shift+Tab` / `Ctrl+1..9` Switch tabs
- `Ctrl+R` / `F5` Reload | `Alt+Left/Right` Back/Forward | `Ctrl++/-/0` Zoom | `F11` Fullscreen | `F12` DevTools

## Run from Source / Build Installer & EXE

```bash
pip install -r requirements.txt
python main.py
```

Build `dist/LumenBrowserSetup.exe`, `dist/LumenBrowser-update.zip`, and portable `dist/LumenBrowser.exe`:

```bash
python installer/build_release.py
```

Tests:

```bash
python tests/test_core.py
python tests/test_hidden_gui.py source
```

---

## О проекте (Русский)

**Lumen Browser** — лёгкий минималистичный браузер под Windows 11 на базе Python + Edge WebView2 (`pythonnet` / `WinForms`). Вся панель управления умещается в одну узкую полоску `34px`, бережно расходует ОЗУ и уже включает функции, ради которых обычно ставят несколько расширений.

### Основные возможности

- **Кастомное меню по ПКМ**:
  - Полностью заменяет системное меню WebView2, подстраивается под тему браузера и содержит верхнюю панель быстрых действий (`Назад`, `Вперёд`, `Обновить`, `Перевести`).
  - **Мгновенное сохранение картинки или кадра видео в `.jpg`**: кликните ПКМ по любой картинке или видео (даже на паузе на YouTube) и нажмите `Сохранить картинку как JPG` / `Сохранить кадр как JPG` — файл сразу сохраняется в `Загрузки` без диалогов подтверждения.
  - **Встроенный бесплатный переводчик**: переводит страницу целиком или выделенный фрагмент; в нижней плашке и в меню ПКМ можно одним кликом добавить сайт в исключения («Не переводить сайт»), а весь список и язык настраиваются в `Настройках`.
- **Стартовый экран (`lumen://welcome`), перенос из Chrome и расширение для Chrome в 1 клик**:
  - В комплект входит расширение для Google Chrome (**Lumen Sync**, папка `chrome-extension/`), которое в один клик переносит **все активные сессии и куки** (в обход шифрования Chrome `v20`, с сохранением `HttpOnly`, `Secure`, `SameSite`, `__Host-`), **открытые вкладки**, **закладки**, **быстрые кнопки** и **историю** напрямую в запущенный Lumen Browser (либо в локальный `.json`-файл).
  - Папку расширения можно открыть одной кнопкой прямо из `Настроек` или мастера переноса (`lumen://welcome`).
- **Облачная синхронизация по логину и паролю**:
  - Простая регистрация и вход только по логину и паролю (достаточно даже 4–6 цифр), без почты и кодов подтверждения. Синхронизирует настройки, закладки, быстрые кнопки и списки исключений.
- **3 темы оформления + свои скроллбары**: **Windows 11 Fluent UI** (по умолчанию), **macOS** и **One UI** (светлая и тёмная), со стилизованными скроллбарами даже на внешних сайтах.
- **Адаптивная тема под сайт, авто-тёмный режим и шрифт сайта**: подстраивает цвет панели под шапку сайта с проверкой контраста, затемняет светлые сайты (например, Gmail) без инверсии картинок и при желании подхватывает шрифт сайта.
- **Встроенный прокси и мгновенный чёрный список**: HTTP, HTTPS, SOCKS4/4a и SOCKS5 через локальный асинхронный роутер без перезапуска браузера, с обходом по доменам, маскам (`*.ru`) и подсетям (`192.168.0.0/16`).
- **Инструменты (`Tools`) и экономия памяти**: **Cookie Extractor** (JSON / `cookies.txt`), **YouTube SponsorBlock**, **Tracker Blocker**, **Разблокировка копирования/ПКМ**, **PiP**, ленивое восстановление вкладок (`0 MB` до клика), авто-сон и глубокая выгрузка неактивных вкладок.
- **Установщик (`LumenBrowserSetup.exe`), автозапуск, браузер по умолчанию и автообновление**:
  - Устанавливает `--onedir` сборку без прав администратора, чтобы в Диспетчере задач Windows отображался единый **Lumen Browser** с общим расходом ОЗУ всех подпроцессов WebView2 (без дублей bootloader и без зависающих фоновых процессов благодаря AppUserModelID и Job Object).
  - Регистрирует ассоциации для `http://`, `https://`, `.html`, `.htm`, `.pdf`, `.svg`, `.webp`, создаёт ярлыки в Пуск и на рабочем столе, настраивает автозапуск при входе в Windows и проверяет обновления на GitHub Releases с дельта/тихой установкой.
- **Несколько окон, отрыв вкладок и перехват внешних ссылок**:
  - Перетащите вкладку вниз за пределы панели вкладок (или через ПКМ -> *Move to New Window*), чтобы вынести её в новое окно без потери сессии; ссылки из Telegram/Discord и локальные `.html`/`.pdf` открываются прямо в уже запущенном окне по single-instance IPC.
- **Менеджер паролей (`lumen://passwords`)**: локальное шифрование Windows DPAPI, E2E-синхронизация AES-256-GCM, генератор паролей, автозаполнение и автосохранение в формах входа.
- **Продвинутые загрузки, встроенный просмотр PDF/медиа (`lumen://viewer`) и crash-recovery**:
  - Фильтры, поиск, скорость и ETA, встроенный предпросмотр PDF, картинок, видео и аудио с HTTP Range.
  - Восстановление упавшей вкладки (`ProcessFailed`) с сохранением позиции прокрутки и заполненных полей форм (кроме паролей) и защитой от цикла падений.
- **Полная замена Chrome**: менеджер разрешений сайтов (камера, микрофон, гео, уведомления), режим чтения и список для чтения (`lumen://reading`), поиск по вкладкам (`Ctrl+Shift+A`), диспетчер задач (`Shift+Esc`, `lumen://taskmanager`) и скриншоты PNG в 1 клик.
