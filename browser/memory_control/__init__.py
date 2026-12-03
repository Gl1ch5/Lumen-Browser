"""Modular Memory Control package for Lumen Browser.

Submodules:
- process_metrics: Win32 process-tree RAM telemetry, EmptyWorkingSet trim, tracker blocklist
- chromium_flags: Low-RAM Chromium/WebView2 launch flags & YouTube RAM Diet
- media_guard: Video/media activity detection so tabs with loaded video are never unloaded
- tab_snapshot: Silent JPEG freeze-snapshots & 0ms visual restore with seamless live swap
- controller: MemoryControlManager orchestrating sleep/discard/trim passes
"""

from .chromium_flags import (
    YOUTUBE_BLOAT_SUBSTRINGS,
    YOUTUBE_RAM_DIET_JS,
    get_low_ram_chromium_args,
    is_youtube_bloat_url,
)
from .controller import MemoryControlManager, run_memory_saver_pass
from .media_guard import MEDIA_GUARD_JS, evaluate_tab_protection
from .process_metrics import (
    BLOCKED_DOMAINS,
    PROCESSENTRY32W,
    PROCESS_MEMORY_COUNTERS_EX,
    TH32CS_SNAPPROCESS,
    _kernel32,
    _psapi,
    get_browser_memory_mb,
    is_blocked_tracker_url,
    trim_process_tree_memory,
)
from .tab_snapshot import TabSnapshotPresenter, TabSnapshotStore

__all__ = [
    "BLOCKED_DOMAINS",
    "MEDIA_GUARD_JS",
    "MemoryControlManager",
    "PROCESSENTRY32W",
    "PROCESS_MEMORY_COUNTERS_EX",
    "TH32CS_SNAPPROCESS",
    "TabSnapshotPresenter",
    "TabSnapshotStore",
    "YOUTUBE_BLOAT_SUBSTRINGS",
    "YOUTUBE_RAM_DIET_JS",
    "_kernel32",
    "_psapi",
    "evaluate_tab_protection",
    "get_browser_memory_mb",
    "get_low_ram_chromium_args",
    "is_blocked_tracker_url",
    "is_youtube_bloat_url",
    "run_memory_saver_pass",
    "trim_process_tree_memory",
]
