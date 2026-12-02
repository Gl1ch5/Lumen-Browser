# Lumen Browser

A fast, ultra-minimalist single-row desktop browser for Windows 11 built on Python + Edge WebView2 (`pythonnet` / `WinForms`). Built to stay lightweight on RAM, avoid visual clutter, and pack the tools people usually install five separate extensions for right out of the box.

## What It Does

- **Ultra-slim 34px single-row bar**: tabs, navigation (`Back` / `Forward` / `Reload`), shortened URL pill, proxy padlock, tools button, and a universal menu/download button sit on one symmetric bar.
- **Adaptive tab & URL strip**: when you open lots of tabs, the URL pill shrinks automatically (`url-compact` / `url-mini`) and tabs smoothly collapse down to `26px` icon tiles. Supports drag-to-reorder, pinning, muting, tab sleeping, middle-click close, and right-click menu. Clicking the URL pill or pressing `Ctrl+L` expands it back to full width.
- **Three built-in themes + custom scrollbars**:
  - **Windows 11 Fluent UI** (default, Mica surfaces, custom Fluent SVG icons, flush Win11 caption controls)
  - **macOS** (SF-style 1.5px icons, traffic lights)
  - **One UI** (rounded pill geometry, 2px icons)
  - Each theme has its own Light/Dark mode and custom adapted scrollbars across both internal pages and websites.
- **Adaptive Site Tint**: optional toggle that samples the top bar and accent color of the active website (e.g. YouTube's dark `#0f0f0f` header) so the browser top bar blends directly into the page, while checking WCAG contrast so text and icons always stay readable.
- **Auto-Dark for Light Websites**: detects predominantly white/light pages (like Gmail or docs) when Dark mode is active and darkens them automatically while keeping images, videos, and backgrounds un-inverted.
- **Custom Browser Font + Website Font Mode**: ships with a clean bundled variable font (`Inter` / `Nunito Sans`) and an optional toggle (`Use website font`) that adapts the browser bar and menus to the font of whichever site you're on.
- **Built-in Proxy & Instant Blacklist Bypass**:
  - Supports **HTTP**, **HTTPS**, **SOCKS4/4a**, and **SOCKS5** (with optional login/password).
  - Runs an in-process async IOCP proxy router (`127.0.0.1`), so toggling proxy, switching servers, or editing the blacklist applies immediately without restarting the browser.
  - **Reliable bypass**: blacklisted domains, wildcards (`*.ru`), URLs, IP/CIDRs (`192.168.0.0/16`), and local LAN addresses connect directly and drop stale keep-alive proxy tunnels immediately so bypassed traffic never leaks back through the proxy.
  - Quick padlock button on the bar lets you bypass or re-route the current site in one click.
- **Tools & Built-in Extensions (`Tools` button)**:
  - **Cookie Extractor**: reads all cookies for the current site (including `HttpOnly` and `Secure`), lets you inspect/copy individual values, or export everything to clipboard as **JSON** or **Netscape `cookies.txt`** (`yt-dlp` / `curl` ready).
  - **YouTube SponsorBlock**: automatically skips sponsor segments, intros, outros, and self-promos using the SponsorBlock API.
  - **Tracker Blocker**: blocks common ad and analytics domains without extra memory overhead.
  - **Unlock Copy & Right-Click**: removes `contextmenu` / `selectstart` / `copy` locks on restrictive pages.
  - **Picture-in-Picture**: pops any playing video into a floating PiP window.
- **Universal Menu / Downloads Button**: stays as a clean `⋯` menu button in normal browsing; when a download starts, morphs into a live radial progress indicator (click once for Downloads, click again or right-click for the main Menu).
- **Low-RAM Engine**: shared WebView2 environment, lazy session restore (`0 MB` for background tabs until clicked), automatic renderer suspension (`TrySuspendAsync`), deep tab unloading, and live RAM readout.

## Shortcuts

- `Ctrl+T` New tab | `Ctrl+Shift+N` Private tab | `Ctrl+W` Close tab | `Ctrl+Shift+T` Reopen closed tab
- `Ctrl+L` / `Alt+D` Address bar | `Ctrl+F` Find in page | `Ctrl+D` Bookmark
- `Ctrl+H` History | `Ctrl+J` Downloads | `Ctrl+B` Bookmarks | `Ctrl+,` Settings
- `Ctrl+Tab` / `Ctrl+Shift+Tab` / `Ctrl+1..9` Switch tabs
- `Ctrl+R` / `F5` Reload | `Alt+Left/Right` Back/Forward | `Ctrl++/-/0` Zoom | `F11` Fullscreen | `F12` DevTools

## Run from Source / Build EXE

```bash
pip install -r requirements.txt
python main.py
```

To build a standalone single-file `LumenBrowser.exe`:

```bat
build.bat
```

Tests:

```bash
python tests/test_core.py
python tests/test_hidden_gui.py source
```

---

## О проекте (Русский)

**Lumen Browser** — лёгкий минималистичный браузер под Windows 11 на базе Python + Edge WebView2 (`pythonnet` / `WinForms`). Вся панель управления умещается в одну узкую полоску `34px`, не жрёт лишнюю оперативку и уже содержит внутри те вещи, ради которых обычно ставят пачку расширений.

### Основные возможности

- **Узкая симметричная панель (34 px)**: вкладки, кнопки навигации, сокращённый адрес, иконка прокси (замочек), кнопка инструментов и универсальная кнопка меню/загрузок. При большом числе вкладок строка адреса сама сжимается, чтобы вкладкам хватало места, а при клике или `Ctrl+L` раскрывается обратно.
- **3 темы оформления + свои скроллбары**: **Windows 11 Fluent UI** (по умолчанию), **macOS** и **One UI** (светлая и тёмная), с адаптированными скроллбарами под каждую тему даже на обычных сайтах.
- **Адаптивная тема под сайт (`Adaptive site tint`)**: отдельный переключатель — берёт цвет шапки и акцент активного сайта (например, чёрный верх на YouTube), сливает верхнюю панель со страницей и автоматически проверяет контраст текста, чтобы всё всегда читалось.
- **Авто-тёмная тема для белых сайтов**: отдельный переключатель — находит преимущественно светлые сайты (например, Gmail) и перекрашивает их в тёмные тона, не ломая картинки и видео.
- **Кастомный шрифт + режим шрифта сайта**: в браузере используется встроенный шрифт (`Inter`), а в инструментах есть фановый переключатель `Use website font`, который подстраивает шрифт всего интерфейса браузера под шрифт открытого сайта.
- **Встроенный прокси и быстрый чёрный список (обход)**:
  - Поддержка **HTTP**, **HTTPS**, **SOCKS4/4a** и **SOCKS5** (включая логин/пароль).
  - Свой локальный асинхронный роутер внутри браузера — все изменения, переключения и обход работают мгновенно без перезапуска и без залипания старых соединений.
  - Чёрный список принимает домены, маски (`*.ru`), ссылки и подсети (`192.168.0.0/16`). Добавить текущий сайт в обход можно в один клик через замочек на панели.
- **Кнопка «Инструменты»**:
  - **Cookie Extractor**: вытаскивает все cookie сайта (включая `HttpOnly`), даёт скопировать нужную по клику или выгрузить всё в буфер обмена в **JSON** или **Netscape `cookies.txt`** (для `yt-dlp`, `curl` и т.п.).
  - **YouTube SponsorBlock**: автоматически пропускает рекламные интеграции, интро и аутро на YouTube.
  - **Tracker Blocker**, **Разблокировка копирования/ПКМ**, **Картинка в картинке (PiP)** и сброс RAM неактивных вкладок.
- **Универсальная кнопка меню / загрузок**: в обычном режиме работает как меню `⋯`; при скачивании показывает круговой прогресс загрузки (клик — загрузки, повторный клик или ПКМ — основное меню).
- **Экономия памяти**: единый процесс WebView2, ленивое восстановление вкладок (`0 MB` до клика), авто-сон и глубокая выгрузка неактивных вкладок.
