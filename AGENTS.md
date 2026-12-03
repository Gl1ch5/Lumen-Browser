# Lumen Browser — Project Guide (`AGENTS.md`)

## Stack & Commands
- **Runtime**: Python 3.13 + `pythonnet` (WinForms) + Microsoft Edge WebView2 (`Microsoft.Web.WebView2.*`).
- **JS syntax check**: `for f in assets/chrome/*.js assets/overlay/*.js assets/pages/*.js assets/shared/*.js chrome-extension/*.js; do node --check "$f" || exit 1; done`
- **Core unit tests**: `python tests/test_core.py`
- **Invisible hidden-desktop GUI verification** (safe while desktop is in use via `CreateDesktopW`):
  - From source: `python tests/test_hidden_gui.py source`
  - From frozen EXE: `python tests/test_hidden_gui.py exe`
  - README screenshots: `python tests/capture_readme_screenshots.py`
- **Release build**: `python installer/build_release.py` -> outputs `dist/LumenBrowserSetup.exe` (`--onedir`), `dist/LumenBrowser-update.zip`, and portable `dist/LumenBrowser.exe`.
- **GitHub release**: push `main` + tag to `Gl1ch5/Lumen-Browser` and publish a GitHub Release attaching `LumenBrowserSetup.exe`, `LumenBrowser.exe`, and `LumenBrowser-update.zip`. (`gh` CLI is not installed on this host; use GitHub REST API with token from `git credential fill`.)

## Architecture
- `main.py` — entry point (`AppUserModelID`, `JobObject`, single-instance IPC, STA WinForms host, `--self-test`).
- `browser/`:
  - Core shell: `app.py`, `tab.py`, `server.py`, `storage.py`, `proxy.py`, `page_cache.py`, `mods.py`, `settings_agent.py`, `translator.py`, `context_menu.py`, `media_save.py`, `chrome_import.py`, `extension_bridge.py`, `sync_client.py`, `win32_window.py`, `theme_utils.py`, `tools_features.py`.
  - `browser/memory_control/` — modular RAM optimization package (`process_metrics.py`, `chromium_flags.py`, `media_guard.py`, `tab_snapshot.py`, `controller.py`); `browser/memory.py` and `browser/ram_optimizer.py` are compatibility shims.
  - `browser/extensions/sponsorblock.py` — native YouTube SponsorBlock (SHA-256 hash-prefix API `sponsor.ajay.app/api/skipSegments/{prefix}`, progress bar markers, Undo toast, mute/poi/full actions, persistent stats).
  - `browser/shell/` — `overlays.py`, `shortcuts.py`, `commands.py`, `window_manager.py`.
  - `browser/system/` — `app_icon.py` (8 preset icons in `assets/icons/`, custom PNG/ICO converter, live `WM_SETICON` + shortcut sync), `win32_process.py`, `windows_integration.py`, `updater.py`, `single_instance.py`.
  - `browser/vault/passwords.py` — DPAPI local vault + AES-256-GCM sync + autofill JS.
  - `browser/media/` — `downloads_manager.py`, `crash_recovery.py`, `favicon_cache.py`, `wallpaper_cache.py`.
  - `browser/chrome_parity/` — `permissions.py`, `reader_mode.py`, `tab_search.py`, `screenshot.py`.
- `installer/` — `setup_main.py`, `version_info.py`, `build_release.py`, `LumenBrowserApp.spec`, `LumenBrowser.spec`, `LumenBrowserSetup.spec`.
- `assets/` — `chrome/`, `overlay/`, `pages/`, `shared/` (`i18n.js` ru/en, `icons.js`, `themes.css`), `icons/` (built-in preset `.png`/`.ico`), `fonts/`.
- `chrome-extension/` — Manifest V3 1-click Chrome migration extension.

## Critical Pitfalls & Conventions
- **Python.NET CLR generic delegates**: NEVER pass `Action[Any](...)` to `.NET Task.ContinueWith(...)` — `typing.Any` is not a CLR type and throws `TypeError` at runtime. Always use exact CLR types:
  - `ExecuteScriptAsync`: `Action[Task[String]]`
  - `CapturePreviewAsync`: `Action[Task]`
  - `TrySuspendAsync`: `Action[Task[Boolean]]`
  - `CookieManager.GetCookiesAsync`: `Action[Task[ClrList[WVCore.CoreWebView2Cookie]]]` (`from System.Collections.Generic import List as ClrList`)
- **No runtime Pillow (`PIL`)**: `PIL` is intentionally excluded in `LumenBrowserApp.spec` and `LumenBrowser.spec`. Runtime image/icon processing must use `.NET System.Drawing` + pure-Python ICO/PNG helpers (or Chromium `<canvas>` in frontend JS). Keep `cryptography`/`aead` and `collect_submodules('browser')` in specs.
- **Frameless WinForms WndProc**: Python.NET 3.x `Form.WndProc` overrides pass `ref Message` by value, so `m.Result` does not reach Win32 `LRESULT`. Keep real Win32 `SetWindowLongPtrW(GWLP_WNDPROC)` subclassing in `browser/win32_window.py` (`WS_CAPTION|WS_THICKFRAME` + `WM_NCCALCSIZE`, omit `DwmExtendFrameIntoClientArea` to prevent alpha=0 click-through).
- **Proxy router**: WebView2 shares one `CoreWebView2Environment` per `userDataFolder`, so `LocalProxyRouter` (`127.0.0.1`) runs permanently via `--proxy-server` + `--proxy-bypass-list=127.0.0.1;localhost;<-loopback>`, cancels tasks on `stop()`, and drops mismatched tunnels on config/whitelist edits. Use `ProxyRuleSet(blacklist, bypass_local=False)` to test explicit user proxy whitelist membership.
- **WinForms + WebView2 UI**:
  - Defer `overlay_form.Hide()` inside `Deactivate`/`WM_ACTIVATE` via `BeginInvoke` + `hide_popup_preserve_owner` + `GA_ROOTOWNER`.
  - Omit `min-height: 100%` on `.overlay-root` and wrap multi-block popovers in one root child so `syncHeight()` never clips.
  - When waking a discarded tab behind a `PictureBox` freeze-snapshot, add `WebView2` with `Visible = False` and call `wv.CreateControl()` so it initializes/navigates in background, then reveal it and hide the snapshot on `dom_ready`/`NavigationCompleted`.
  - In `chrome.js`, observe `chromeBar` and reconcile `.tab` nodes in-place.
- **Downloads**: decode `int(op.State)` (`0=in_progress, 1=interrupted/paused, 2=completed`) since pythonnet stringifies `CoreWebView2DownloadState` as `"2"`, retain CLR handler refs, reconcile `.crdownload`, and record browser-generated files (saved JPEG, PNG screenshot) via `downloads_manager.record_completed_file(...)` + `window_manager.broadcast_state()` + `window_manager.broadcast_downloads_overlay()`.
- **YouTube RAM Diet**: never remove offscreen `ytd-rich-item-renderer` nodes from DOM (collapses height above viewport and jumps scroll back up); use CSS `content-visibility: auto; contain-intrinsic-size: auto 320px`.
- **Memory & Chrome Import**: use `min(WorkingSetSize, PrivateUsage)` in `process_metrics.py`; keep `wintypes.HANDLE` on `CreateFileW` in `chrome_import.py` and strip leading `.` on `__Host-` cookies.
- **Task Manager RAM grouping**: keep `AppUserModelID` + `JobObject` (`KILL_ON_JOB_CLOSE`) + `--onedir` Setup + PE `VSVersionInfo`.
