"""Chrome-parity Tab Search (Ctrl+Shift+A) & Browser Task Manager (Shift+Esc) data providers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..shell.window_manager import WindowManager


def search_open_and_closed_tabs(
    window_manager: "WindowManager",
    query: str = "",
) -> dict[str, Any]:
    """Return matching open tabs across all windows plus recently closed tabs."""
    q = str(query or "").strip().lower()
    open_items: list[dict[str, Any]] = []
    closed_items: list[dict[str, Any]] = []

    for win_idx, win in enumerate(list(window_manager.windows)):
        if win._closing:
            continue
        for tab in list(win.tabs):
            title = tab.title or tab.url
            if q and q not in title.lower() and q not in tab.url.lower():
                continue
            open_items.append(
                {
                    "tabId": tab.id,
                    "windowIndex": win_idx,
                    "title": title,
                    "url": tab.url,
                    "favicon": tab.favicon,
                    "active": win.active_tab is tab,
                    "pinned": tab.pinned,
                    "private": tab.private,
                    "sleeping": tab.is_sleeping,
                    "discarded": tab.is_discarded,
                    "audio": tab.is_playing_audio,
                    "muted": tab.is_muted,
                }
            )
        for c_idx, item in enumerate(reversed(win.closed_tabs)):
            title = str(item.get("title") or item.get("url") or "")
            url = str(item.get("url") or "")
            if q and q not in title.lower() and q not in url.lower():
                continue
            closed_items.append(
                {
                    "closedIndex": c_idx,
                    "windowIndex": win_idx,
                    "title": title,
                    "url": url,
                    "favicon": str(item.get("favicon") or ""),
                }
            )

    return {
        "open": open_items[:40],
        "closed": closed_items[:15],
    }


def get_task_manager_rows(window_manager: "WindowManager") -> dict[str, Any]:
    """Build Chrome Shift+Esc Task Manager rows for all windows and tabs + total process RAM."""
    telemetry = window_manager.get_telemetry()
    rows: list[dict[str, Any]] = []
    for win_idx, win in enumerate(list(window_manager.windows)):
        if win._closing:
            continue
        for tab in list(win.tabs):
            status = (
                "Выгружена (0 МБ)"
                if tab.is_discarded
                else ("Спит" if tab.is_sleeping else ("Активна" if win.active_tab is tab else "В фоне"))
            )
            rows.append(
                {
                    "tabId": tab.id,
                    "windowIndex": win_idx + 1,
                    "title": tab.title or tab.url,
                    "url": tab.url,
                    "status": status,
                    "active": win.active_tab is tab,
                    "sleeping": tab.is_sleeping,
                    "discarded": tab.is_discarded,
                    "pinned": tab.pinned,
                    "private": tab.private,
                }
            )
    return {
        "telemetry": telemetry,
        "tabs": rows,
    }
