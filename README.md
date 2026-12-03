# Lumen Browser

Lumen Browser is a lightweight, single-row Chromium desktop browser for Windows 11 built with Python (`pythonnet` / WinForms) and Microsoft Edge WebView2. It keeps idle RAM low, replaces heavy Chrome setups out of the box, and ships with a native Windows installer, built-in proxy router, DPAPI/E2E password manager, PDF/media viewer, AI settings agent, and in-process UI/page mods.

![Lumen Browser Home](docs/screenshots/home.png)

## Visual Showcase

| Password Manager (`lumen://passwords`) | Downloads & Inline Preview (`lumen://downloads`) |
| :---: | :---: |
| ![Password Manager](docs/screenshots/passwords.png) | ![Downloads & Preview](docs/screenshots/downloads.png) |

| System, Default Browser & Updates (`lumen://settings`) | Browser Task Manager (`lumen://taskmanager`) |
| :---: | :---: |
| ![System & Updates Settings](docs/screenshots/settings_system.png) | ![Task Manager](docs/screenshots/taskmanager.png) |

| Native Installer (`LumenBrowserSetup.exe`) | First-Run Onboarding & Chrome Migration (`lumen://welcome`) |
| :---: | :---: |
| ![Setup Installer](docs/screenshots/setup_installer.png) | ![Welcome & Chrome Migration](docs/screenshots/welcome.png) |

| Main Menu | Tools & Built-in Extensions | Tab Search (`Ctrl+Shift+A`) | Custom Right-Click Menu |
| :---: | :---: | :---: | :---: |
| ![Main Menu](docs/screenshots/menu.png) | ![Tools Popover](docs/screenshots/tools.png) | ![Tab Search](docs/screenshots/tab_search.png) | ![Custom Context Menu](docs/screenshots/context_menu.png) |

## Feature Overview

### 1. Native Windows Installer, Default Browser, Autostart & Auto-Updater
- **No-UAC Installer (`LumenBrowserSetup.exe`)**: installs a fast `--onedir` build into `%LOCALAPPDATA%\Programs\LumenBrowser` with Start Menu and Desktop shortcuts, optional Windows logon autostart (`HKCU\...\Run\LumenBrowser`), and a clean uninstaller registered in Windows Installed Apps.
- **Full Default Browser Registration**: registers HKCU handlers for `http://`, `https://`, `.html`, `.htm`, `.shtml`, `.xhtml`, `.xht`, `.mhtml`, `.mht`, `.pdf`, `.webp`, `.svg`, `.avif`, and `.xml`, and opens Windows Default Apps directly on Lumen Browser.
- **Unified Windows Task Manager RAM Grouping**: embeds PE `VERSIONINFO` (`Lumen Browser`), sets `SetCurrentProcessExplicitAppUserModelID("Lumen.Browser")`, attaches a Win32 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` Job Object, and uses `--onedir` layout (no onefile bootloader parent) so Windows Task Manager groups Lumen Browser and all child `msedgewebview2.exe` processes under one **Lumen Browser** entry showing total combined RAM, with zero orphaned WebView2 processes on exit.
- **GitHub Releases Auto-Updater**: checks `Gl1ch5/Lumen-Browser` releases automatically and downloads the smallest matching package (`delta.zip` -> `update.zip` -> `LumenBrowserSetup.exe --silent --update` -> portable `.exe`) for silent update and relaunch.

### 2. Multi-Window, Tab Tear-Off & Single-Instance IPC
- **Multi-Window Sharing One Engine**: open additional windows (`Ctrl+N`) inside the same STA process and shared `CoreWebView2Environment` without duplicating local servers or proxy routers.
- **Tab Tear-Off**: drag any tab vertically out of the tab strip (or right-click -> *Move to New Window*) to detach it into a new browser window while transferring its live `WebView2` control and session without reloading the page.
- **Single-Instance `argv` IPC**: clicking links in Telegram/Discord or opening `.html`/`.pdf` files in Windows Explorer forwards URLs over authenticated localhost IPC directly into the active running window and brings it to foreground.

### 3. Password Manager & E2E Encrypted Sync (`lumen://passwords`)
- **Windows DPAPI Local Vault**: every saved password is encrypted locally with `CryptProtectData` bound to the current Windows user account.
- **End-to-End Encrypted Cloud Sync**: credentials are encrypted client-side using **AES-256-GCM** with a key derived via **PBKDF2-SHA256** before syncing, so the sync server never sees plaintext passwords.
- **Autofill, Capture & Generator**: detects login/password forms on websites, offers inline credential selection and strong password generation, and shows a compact save prompt on form submission with per-site *Never* support.

### 4. Advanced Downloads, Built-in PDF/Media Viewer & Crash Recovery
- **Advanced Downloads Panel (`lumen://downloads`)**: live download speed (B/s, KB/s, MB/s), ETA, search, category filters (*All*, *PDF & Docs*, *Media*, *Archives*, *Programs*), pause/resume/cancel/retry, copy link, and inline preview pane.
- **Built-in Viewer (`lumen://viewer`)**: previews downloaded PDFs, images (with zoom and 90-degree rotation), HTML5 video/audio with HTTP `Range` seeking, and plain-text/Markdown/JSON files directly inside the browser.
- **Renderer Crash Recovery (`ProcessFailed`)**: tracks scroll offset and non-password form inputs (`text`, `email`, `textarea`, `select`, `checkbox`, `radio`) per tab; if a renderer crashes, Lumen reloads the tab and restores scroll position and form fields automatically, with crash-loop protection (max 3 auto-recoveries per 60s).

### 5. Chrome-Parity Built-ins
- **Per-Site Permissions Manager**: intercepts `CoreWebView2.PermissionRequested` for camera, microphone, geolocation, notifications, clipboard, and autoplay with persistent per-host allow/deny rules in `Settings -> System & Updates`.
- **Reader Mode & Reading List (`lumen://reading`)**: strips page clutter into a clean reading overlay and saves articles to a persistent read-later list.
- **Tab Search (`Ctrl+Shift+A`)**: instant fuzzy search across all open tabs across all windows plus recently closed tabs.
- **Browser Task Manager (`Shift+Esc`, `lumen://taskmanager`)**: displays total process-tree RAM, window/process count, and every tab with one-click *Focus*, *Discard (0 MB)*, *Close*, and *Free Memory*.
- **Viewport Screenshot (PNG)**: saves the active page viewport directly to Downloads via `CapturePreviewAsync`.

### 6. Custom App Icons, Modular Memory Control, SponsorBlock, Proxy, Translator & AI Agent
- **Custom App Icon (`Settings -> App Icon`)**: choose from 8 built-in Lumen Browser icon variants (*Classic*, *Obsidian Gold*, *Paper Light*, *Cobalt*, *Emerald*, *Crimson*, *Ultraviolet*, *Monochrome*) or upload any `.png` / `.ico` / `.webp` / `.svg` file (even disguise Lumen as another browser); updates window, Windows Taskbar (`WM_SETICON`), and Start Menu / Desktop shortcuts immediately without restart.
- **Modular Memory Control (`browser/memory_control/`)**: lazy tab restoration (`0 MB` until clicked), automatic `TrySuspendAsync` sleeping, deep tab disposal, **Video/Media Guard** (never discards background tabs with loaded or buffered `<video>` so playback/buffer is never lost), **Instant Freeze-Snapshots** (silently captures lightweight JPEG previews of tabs and displays them at `0 ms` on return with seamless live swap once loaded), scroll-safe YouTube RAM Diet (`content-visibility: auto`, zero scroll jump-back), and `EmptyWorkingSet` trimming.
- **Rebuilt YouTube SponsorBlock (`browser/extensions/sponsorblock.py`)**: powered by the official `ajayyy/SponsorBlock` privacy-preserving SHA-256 hash-prefix API (`sponsor.ajay.app`), with per-category toggles (`sponsor`, `selfpromo`, `interaction`, `intro`, `outro`, `preview`, `music_offtopic`, `filler`, `poi_highlight`), colored segment markers on YouTube's timeline, interactive Skip Notice with 1-click Undo, auto-mute for `mute` segments, highlight jump pill, and persistent saved-time telemetry.
- **Built-in Async Proxy Router & 1-Click Whitelist**: HTTP, HTTPS, SOCKS4/4a, and SOCKS5 on `127.0.0.1` with instant toggling, wildcard/CIDR rules, immediate drop of mismatched tunnels, and a dedicated **Add to / Remove from proxy whitelist** toggle right inside the *Tools* menu.
- **34px Single-Row Chrome & 3 Built-in Themes**: Fluent UI (Windows 11 Mica default), macOS, and One UI in Dark/Light modes, with adaptive site tinting, pre-paint auto-dark for bright websites (0ms zlib disk cache), website font mode, and themed custom scrollbars.
- **Custom Context Menu, Instant JPG Save & Free Translator**: right-click any image, canvas, SVG, or paused/playing video frame (including YouTube) to save directly as `.jpg` into Downloads; translate full pages or selected text with a per-domain exclusion list.
- **1-Click Chrome Migration (`chrome-extension/`), Streaming AI Agent & Mods**: Manifest V3 extension for Chrome cookies/tabs/bookmarks/history, natural-language AI settings/mod agent, native CSS/JS mods, and custom MP4/WebM video wallpapers on `lumen://newtab`.

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+T` / `Ctrl+N` / `Ctrl+Shift+N` | New tab / New window / New private tab |
| `Ctrl+W` / `Ctrl+Shift+T` | Close tab / Reopen closed tab |
| `Ctrl+Shift+A` | Search open and recently closed tabs |
| `Ctrl+L` or `Alt+D` | Focus address bar |
| `Ctrl+F` | Find in page |
| `Ctrl+D` | Toggle bookmark |
| `Ctrl+H` / `Ctrl+B` / `Ctrl+J` | History / Bookmarks / Downloads |
| `Ctrl+Shift+P` | Password Manager |
| `Shift+Esc` | Browser Task Manager |
| `Ctrl+,` | Settings |
| `Ctrl+P` | Print / Save as PDF |
| `Ctrl+R` or `F5` / `Ctrl+Shift+R` | Reload / Hard reload |
| `Alt+Left` / `Alt+Right` | Back / Forward |
| `Ctrl+Tab` / `Ctrl+Shift+Tab` / `Ctrl+1..9` | Switch tabs |
| `Ctrl++` / `Ctrl+-` / `Ctrl+0` | Zoom in / out / reset |
| `F11` / `F12` | Fullscreen / Developer Tools |

## Project Architecture

```text
Lumen Browser/
├── main.py                      # Entry point (AppUserModelID, JobObject, single-instance IPC, STA host)
├── browser/
│   ├── app.py                   # BrowserApp window shell & tab lifecycle
│   ├── tab.py                   # BrowserTab WebView2 wrapper, hooks & memory lifecycle
│   ├── server.py                # Localhost static assets & REST API server (HTTP Range, SSE)
│   ├── storage.py               # Thread-safe SQLite storage (settings, history, bookmarks, downloads, session)
│   ├── sync_client.py           # Account sync client (settings, bookmarks, history, E2E password vault)
│   ├── proxy.py                 # In-process async HTTP/HTTPS/SOCKS4/SOCKS5 router & bypass rules
│   ├── memory_control/          # Modular low-RAM engine (metrics, flags, video guard, freeze-snapshots, controller)
│   ├── extensions/
│   │   └── sponsorblock.py      # Native SponsorBlock (hash-prefix API, timeline markers, undo notice, mute/poi)
│   ├── page_cache.py            # Zlib-compressed 0ms adaptive theme & snapshot disk cache
│   ├── mods.py                  # In-process UI & page CSS/JS mod engine
│   ├── settings_agent.py        # Streaming OpenAI-compatible AI settings/mod agent
│   ├── translator.py            # Built-in page & selection translator with blacklist
│   ├── context_menu.py          # Custom WebView2 right-click menu dispatcher
│   ├── media_save.py            # Instant image/video/canvas/SVG JPG capture into Downloads
│   ├── chrome_import.py         # Local Chrome profile & cookies.json/cookies.txt importer
│   ├── extension_bridge.py      # Localhost bridge for the Chrome Sync MV3 extension
│   ├── win32_window.py          # Native Win32 frameless WndProc, DWM styling & popup focus safety
│   ├── shell/                   # Refactored UI shell modules
│   │   ├── overlays.py          # OverlayPopupForm & OverlayController
│   │   ├── shortcuts.py         # Keyboard shortcut handler
│   │   ├── commands.py          # Chrome, overlay, menu, tools & HTTP action dispatchers
│   │   └── window_manager.py    # Multi-window coordinator, shared env & tab tear-off
│   ├── system/                  # Windows OS integration & updates
│   │   ├── app_icon.py          # 8 preset icons, custom PNG/ICO converter, live WM_SETICON & shortcut sync
│   │   ├── win32_process.py     # AppUserModelID & Job Object (Task Manager RAM grouping)
│   │   ├── windows_integration.py # HKCU default browser registration, shortcuts & autostart
│   │   ├── updater.py           # GitHub Releases checker & delta/silent updater
│   │   └── single_instance.py   # Authenticated localhost argv IPC
│   ├── vault/
│   │   └── passwords.py         # DPAPI local vault, AES-256-GCM sync, generator & autofill JS
│   ├── media/
│   │   ├── downloads_manager.py # Live speed/ETA, file classification & preview metadata
│   │   ├── favicon_cache.py     # Persistent local domain favicon cache
│   │   ├── wallpaper_cache.py   # Local video/image wallpaper cache
│   │   └── crash_recovery.py    # Scroll/form state tracker & ProcessFailed recovery
│   └── chrome_parity/
│       ├── permissions.py       # Per-site permissions SQLite store & WebView2 handler
│       ├── reader_mode.py       # Reader Mode overlay JS & Reading List store
│       ├── tab_search.py        # Multi-window tab search & Task Manager data provider
│       └── screenshot.py        # Viewport PNG capture via CapturePreviewAsync
├── installer/
│   ├── setup_main.py            # Native WinForms GUI & silent/update/uninstall CLI installer
│   ├── version_info.py          # PE VSVersionInfo generator for Task Manager identity
│   └── build_release.py         # Builds --onedir app, update zip, Setup.exe & portable EXE
├── assets/                      # Chrome bar, overlays, shared icons/themes, internal pages
├── chrome-extension/            # Manifest V3 1-click Chrome Sync extension
└── tests/
    ├── test_core.py             # Headless unit tests for all core subsystems
    └── test_hidden_gui.py       # Invisible WinForms/WebView2 verification via CreateDesktopW
```

## Run from Source, Build & Test

### Run from source
```bash
pip install -r requirements.txt
python main.py
```

### Build Installer (`Setup.exe`), Update Archive & Portable EXE
```bash
python installer/build_release.py
```
Outputs in `dist/`:
- `dist/LumenBrowserSetup.exe` — full installer (`--silent`, `--update`, `--uninstall`, `--dir=<path>`, `--autostart`, `--no-autostart`, `--default-browser`, `--launch`)
- `dist/LumenBrowser-update.zip` — `--onedir` update payload
- `dist/LumenBrowser.exe` — standalone portable executable

### Verify
```bash
python tests/test_core.py
python tests/test_hidden_gui.py source
python tests/test_hidden_gui.py exe
```

---

## О проекте (Русский)

**Lumen Browser** — лёгкий минималистичный браузер для Windows 11 на базе Python (`pythonnet` / WinForms) и Microsoft Edge WebView2. Вся навигация и вкладки умещаются в одну компактную полосу высотой `34px`, а встроенный набор инструментов полностью закрывает сценарии Google Chrome без десятков сторонних расширений.

### Что нового и ключевые возможности

1. **Установщик (`LumenBrowserSetup.exe`), браузер по умолчанию, автозапуск и автообновление**:
   - Устанавливает быструю `--onedir`-сборку в `%LOCALAPPDATA%\Programs\LumenBrowser` без запроса прав администратора UAC.
   - Регистрирует Lumen Browser как браузер по умолчанию для `http://`, `https://`, `.html`, `.htm`, `.mhtml`, `.pdf`, `.webp`, `.svg`, `.avif` и `.xml`, создаёт ярлыки в меню Пуск и на рабочем столе, поддерживает **автозапуск при входе в Windows** (`HKCU\...\Run\LumenBrowser`) и чистое удаление через «Установленные приложения».
   - **Единый учёт ОЗУ в Диспетчере задач Windows**: встроенный PE `VERSIONINFO` (`Lumen Browser`), `AppUserModelID`, Win32 Job Object (`KILL_ON_JOB_CLOSE`) и установка без промежуточного onefile-загрузчика гарантируют, что Диспетчер задач объединяет главный процесс и все дочерние `msedgewebview2.exe` в одну строку **Lumen Browser** с общим расходом памяти, а после закрытия браузера не остаётся зависших фоновых процессов.
   - **Автообновление с GitHub Releases**: автоматически проверяет новые релизы, скачивает минимальный пакет (`delta.zip` / `update.zip` / `LumenBrowserSetup.exe`) и выполняет тихое обновление с перезапуском.

2. **Несколько окон, отрыв вкладок и перехват внешних ссылок**:
   - Несколько окон (`Ctrl+N`) работают в одном процессе и разделяют единое окружение WebView2, локальный сервер и прокси-роутер.
   - **Отрыв вкладки (tab tear-off)**: потяните вкладку вниз за пределы панели вкладок (или через ПКМ -> *Move to New Window*), чтобы вынести её в новое окно без перезагрузки страницы и потери сессии.
   - **Single-instance IPC**: ссылки из Telegram/Discord и локальные `.html`/`.pdf`-файлы открываются напрямую в уже запущенном окне браузера.

3. **Менеджер паролей (`lumen://passwords`) и зашифрованная синхронизация**:
   - Локальное хранилище защищено **Windows DPAPI** (привязка к учётной записи пользователя).
   - Облачная синхронизация шифрует базу паролей на клиенте алгоритмом **AES-256-GCM + PBKDF2-SHA256** до отправки на сервер.
   - Встроенный криптостойкий генератор паролей, автозаполнение в формах входа и автоматическое предложение сохранить пароль.

4. **Продвинутая панель загрузок, встроенный просмотр PDF/медиа и Crash-Recovery**:
   - Панель загрузок (`lumen://downloads`) с живой скоростью, оставшимся временем (ETA), поиском и фильтрами по категориям (*PDF и документы*, *Медиа*, *Архивы*, *Программы*).
   - Встроенный предпросмотр (`lumen://viewer` и боковая панель) для **PDF**, картинок (зум и поворот), **видео/аудио** с перемоткой (HTTP `Range`) и текстовых файлов.
   - **Crash-Recovery**: при аварийном падении рендерера (`ProcessFailed`) вкладка автоматически восстанавливается с сохранением **позиции прокрутки** и введённых значений **форм** (кроме паролей) и защитой от бесконечного цикла перезагрузок.

5. **Полная замена Chrome**:
   - **Разрешения сайтов**: управление камерой, микрофоном, геолокацией, уведомлениями и буфером обмена по доменам в `Настройки -> Система и обновления`.
   - **Режим чтения и Список для чтения (`lumen://reading`)**: очистка статьи от лишних элементов и сохранение материалов «на потом».
   - **Поиск по вкладкам (`Ctrl+Shift+A`)** по всем открытым окнам и недавно закрытым вкладкам.
   - **Диспетчер задач браузера (`Shift+Esc`, `lumen://taskmanager`)**: общий расход ОЗУ и управление каждой вкладкой (*Перейти*, *Выгрузить 0 МБ*, *Закрыть*).
   - **Скриншот страницы в PNG** в один клик из меню *Инструменты*.

6. **Кастомные иконки, модульный Memory Control, SponsorBlock, прокси, переводчик, AI-агент и моды**:
   - **Иконка приложения (`Настройки -> Иконка приложения`)**: 8 фирменных вариантов иконки Lumen и загрузка любой своей `.png` или `.ico` — мгновенное применение к окну, панели задач Windows и ярлыкам без перезапуска.
   - **Модульная система Memory Control (`browser/memory_control/`)**: защита фоновых вкладок с загруженным видео (вкладка не выгружается из ОЗУ, буфер не теряется), мгновенные JPEG-снимки выгруженных вкладок с бесшовной подменой после загрузки, ленивое восстановление (`0 МБ`), авто-сон и YouTube RAM Diet без рывков прокрутки.
   - **Встроенный YouTube SponsorBlock**: переработан по протоколу `ajayyy/SponsorBlock` (приватный SHA-256 hash-prefix API `sponsor.ajay.app`), с выбором категорий, цветными метками на таймлайне YouTube, кнопкой отмены пропуска (Undo), авто-mute и счётчиком сэкономленного времени.
   - **Встроенный асинхронный прокси-роутер (HTTP/HTTPS/SOCKS4/SOCKS5)**: кнопка **«В белый список прокси» / «Убрать из белого списка»** прямо в меню *Инструменты* для добавления или удаления текущего сайта в 1 клик.
   - 3 встроенные темы (**Fluent UI**, **macOS**, **One UI**), адаптивная окраска под сайт, авто-тёмная тема, сохранение любых картинок/кадров видео в `.jpg` прямо в Загрузки, бесплатный переводчик, перенос из Chrome в 1 клик, потоковый AI-агент настроек, движок модов CSS/JS и видеообои на главном экране.

### Сборка и запуск из исходников

```bash
pip install -r requirements.txt
python main.py
```

Сборка установщика `LumenBrowserSetup.exe`, архива обновлений и портативного `LumenBrowser.exe`:

```bash
python installer/build_release.py
```

Запуск тестов (полностью невидимо на скрытом рабочем столе Windows):

```bash
python tests/test_core.py
python tests/test_hidden_gui.py source
python tests/test_hidden_gui.py exe
```
