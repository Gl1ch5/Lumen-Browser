"""Memory Control orchestrator: smart tab sleep/discard, video protection, freeze-snapshots & working-set trim."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

from .media_guard import evaluate_tab_protection
from .process_metrics import trim_process_tree_memory
from .tab_snapshot import TabSnapshotStore

if TYPE_CHECKING:
    from ..app import BrowserApp
    from ..tab import BrowserTab

logger = logging.getLogger("lumen.memory_control")


class MemoryControlManager:
    """Central modular coordinator for Lumen's low-RAM engine across all browser windows."""

    def __init__(self, snapshot_store: TabSnapshotStore | None = None) -> None:
        self.snapshots = snapshot_store or TabSnapshotStore()
        self.total_discarded: int = 0
        self.total_slept: int = 0
        self.total_video_protected_skips: int = 0

    def on_tab_closed(self, tab_id: str) -> None:
        self.snapshots.remove_tab(tab_id)

    def clear_snapshots(self) -> None:
        self.snapshots.clear()

    def schedule_tab_snapshot(self, tab: "BrowserTab", force: bool = False) -> bool:
        return self.snapshots.capture_tab_async(tab, force=force)

    def get_snapshot_for_restore(self, tab: "BrowserTab") -> Any:
        if tab is None or tab.private or tab.is_internal():
            return None
        if not bool(tab.app.settings.get("tab_freeze_snapshot", True)):
            return None
        return self.snapshots.get_snapshot_path(tab.id, expected_url=tab.url)

    def get_status(self, windows: list["BrowserApp"]) -> dict[str, Any]:
        all_tabs = [t for w in windows for t in w.tabs]
        video_protected = sum(
            1
            for t in all_tabs
            if getattr(t, "has_loaded_video", False) or getattr(t, "is_video_playing", False)
        )
        snap_stats = self.snapshots.get_stats()
        return {
            "protected_video_tabs": video_protected,
            "snapshots_count": snap_stats["count"],
            "snapshots_kb": snap_stats["size_kb"],
            "snapshots_mb": snap_stats["size_mb"],
            "total_discarded": self.total_discarded,
            "total_slept": self.total_slept,
            "video_saves": self.total_video_protected_skips,
        }

    def run_pass(self, app: "BrowserApp", force_deep: bool = False) -> dict[str, int]:
        """Run one memory optimization pass for a window: protect active/audio/video tabs, discard/sleep idle ones."""
        now = time.time()
        settings = app.settings
        sleep_min = float(settings.get("sleep_minutes", 1) or 0)
        discard_min = float(settings.get("discard_minutes", 4) or 0)
        max_live = int(settings.get("max_active_tabs", 4) or 0)
        ram_mode = str(settings.get("ram_saver_mode", "aggressive") or "aggressive").lower()

        bg_live: list["BrowserTab"] = []
        video_protected_count = 0

        for t in app.tabs:
            if t is app.active_tab or t.webview is None:
                continue
            protected, reason = evaluate_tab_protection(
                t,
                settings,
                is_active=False,
                allow_pinned=False,
                allow_video_discard=False,
            )
            if protected:
                if reason == "video":
                    video_protected_count += 1
                continue
            bg_live.append(t)

        if video_protected_count:
            self.total_video_protected_skips += video_protected_count

        discarded = 0
        slept = 0

        if force_deep:
            # User clicked "Free memory now": discard all eligible non-video, non-audio, non-pinned background tabs
            for t in list(bg_live):
                if t.discard(allow_pinned=False):
                    discarded += 1
                elif not t.is_sleeping and t.suspend():
                    slept += 1
            trimmed = trim_process_tree_memory(list(app.webview_pids))
            self.total_discarded += discarded
            self.total_slept += slept
            app.emit_state()
            return {
                "discarded": discarded,
                "slept": slept,
                "trimmed": trimmed,
                "video_protected": video_protected_count,
            }

        if ram_mode == "off":
            return {
                "discarded": 0,
                "slept": 0,
                "trimmed": 0,
                "video_protected": video_protected_count,
            }

        # 1. Deep discard old background tabs FIRST (0 MB renderer RAM; visual snapshot already saved!)
        if discard_min > 0:
            discard_sec = discard_min * 60.0
            for t in list(bg_live):
                if (now - t.last_active_at) >= discard_sec:
                    if t.discard():
                        discarded += 1
                        bg_live.remove(t)

        # 2. Enforce max_active_tabs budget by discarding oldest unpinned non-video tabs
        if max_live > 0 and len(bg_live) + 1 > max_live:
            candidates = sorted(bg_live, key=lambda x: x.last_active_at)
            excess = len(bg_live) + 1 - max_live
            for t in candidates[:excess]:
                if t.discard():
                    discarded += 1
                    bg_live.remove(t)
                elif not t.is_sleeping and t.suspend():
                    slept += 1

        # 3. Suspend remaining idle background tabs (TrySuspendAsync)
        if sleep_min > 0:
            sleep_sec = sleep_min * 60.0
            for t in bg_live:
                if not t.is_sleeping and (now - t.last_active_at) >= sleep_sec:
                    if t.suspend():
                        slept += 1

        # 4. Trim OS working sets if aggressive mode or tabs were freed
        trimmed = 0
        if discarded > 0 or slept > 0 or ram_mode == "aggressive":
            trimmed = trim_process_tree_memory(list(app.webview_pids))

        self.total_discarded += discarded
        self.total_slept += slept
        if discarded or slept:
            app.emit_state()
        return {
            "discarded": discarded,
            "slept": slept,
            "trimmed": trimmed,
            "video_protected": video_protected_count,
        }


def run_memory_saver_pass(app: "BrowserApp", force_deep: bool = False) -> dict[str, int]:
    """Compatibility helper delegating to the window manager's MemoryControlManager."""
    mc = getattr(app, "memory_control", None)
    if mc is not None:
        return mc.run_pass(app, force_deep=force_deep)
    return MemoryControlManager().run_pass(app, force_deep=force_deep)
