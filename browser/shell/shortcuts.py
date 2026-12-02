"""Keyboard shortcuts dispatcher for Lumen Browser WinForms chrome, overlays, and tabs."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import System.Windows.Forms as WinForms

if TYPE_CHECKING:
    from ..app import BrowserApp


def on_chrome_keydown(app: "BrowserApp", sender: Any, e: Any) -> None:
    if handle_winforms_keydown(app, e):
        e.Handled = True
        e.SuppressKeyPress = True


def on_overlay_keydown(app: "BrowserApp", sender: Any, e: Any) -> None:
    if e.KeyCode == WinForms.Keys.Escape:
        app.dismiss_overlay()
        e.Handled = True
        e.SuppressKeyPress = True
        return
    if handle_winforms_keydown(app, e):
        e.Handled = True
        e.SuppressKeyPress = True


def handle_winforms_keydown(app: "BrowserApp", e: Any) -> bool:
    Keys = WinForms.Keys
    ctrl = bool(e.Control)
    shift = bool(e.Shift)
    alt = bool(e.Alt)
    code = e.KeyCode

    if code == Keys.Escape:
        if shift and not ctrl and not alt:
            app.open_or_focus_internal("taskmanager")
            return True
        if app._overlay_mode:
            app.dismiss_overlay()
            return True
        if app.is_fullscreen:
            app.set_html_fullscreen(False)
            return True
        if app.active_tab and app.active_tab.is_loading:
            app.active_tab.stop()
            return True
        return False

    if code == Keys.F5:
        if app.active_tab:
            app.active_tab.reload(hard=ctrl or shift)
        return True
    if code == Keys.F11:
        app.set_html_fullscreen(not app.is_fullscreen)
        return True
    if code == Keys.F12:
        if app.active_tab:
            app.active_tab.open_devtools()
        return True

    if alt and not ctrl:
        if code == Keys.Left and app.active_tab:
            app.active_tab.go_back()
            return True
        if code == Keys.Right and app.active_tab:
            app.active_tab.go_forward()
            return True
        if code == Keys.D:
            app.focus_url_bar()
            return True

    if ctrl and not alt:
        if code == Keys.T and not shift:
            app.create_tab("lumen://newtab", activate=True)
            return True
        if code == Keys.T and shift:
            app.reopen_closed_tab()
            return True
        if code == Keys.N and not shift:
            app.open_new_window()
            return True
        if code == Keys.N and shift:
            app.create_tab("lumen://newtab", private=True, activate=True)
            return True
        if code == Keys.W:
            if app.active_tab:
                app.close_tab(app.active_tab.id)
            return True
        if code == Keys.L:
            app.focus_url_bar()
            return True
        if code == Keys.R:
            if app.active_tab:
                app.active_tab.reload(hard=shift)
            return True
        if code == Keys.F:
            app.show_overlay("find")
            return True
        if code == Keys.D:
            if app.active_tab and not app.active_tab.is_internal():
                app.storage.toggle_bookmark(
                    app.active_tab.url, app.active_tab.title, app.active_tab.favicon
                )
                app.emit_state()
                app._schedule_sync_push()
            return True
        if code == Keys.H:
            app.open_or_focus_internal("history")
            return True
        if code == Keys.J:
            app.open_or_focus_internal("downloads")
            return True
        if code == Keys.B:
            app.open_or_focus_internal("bookmarks")
            return True
        if code == Keys.P and shift:
            app.open_or_focus_internal("passwords")
            return True
        if code == Keys.A and shift:
            app.show_overlay("tab_search")
            return True
        if code == Keys.Oemcomma:
            app.open_or_focus_internal("settings")
            return True
        if code == Keys.P and not shift:
            if app.active_tab:
                app.active_tab.print_page()
            return True
        if code == Keys.I and shift:
            if app.active_tab:
                app.active_tab.open_devtools()
            return True
        if code == Keys.Tab:
            app.cycle_tab(-1 if shift else 1)
            return True
        if code in (Keys.Oemplus, Keys.Add):
            if app.active_tab:
                app.active_tab.zoom_in()
            return True
        if code in (Keys.OemMinus, Keys.Subtract):
            if app.active_tab:
                app.active_tab.zoom_out()
            return True
        if code in (Keys.D0, Keys.NumPad0):
            if app.active_tab:
                app.active_tab.zoom_reset()
            return True

        num_map = {
            Keys.D1: 0,
            Keys.D2: 1,
            Keys.D3: 2,
            Keys.D4: 3,
            Keys.D5: 4,
            Keys.D6: 5,
            Keys.D7: 6,
            Keys.D8: 7,
            Keys.D9: -1,
        }
        if code in num_map and app.tabs:
            idx = num_map[code]
            target = app.tabs[-1] if idx == -1 else (app.tabs[idx] if idx < len(app.tabs) else None)
            if target:
                app.activate_tab(target.id)
            return True

    return False
