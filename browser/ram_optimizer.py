"""Compatibility shim re-exporting RAM optimization primitives from browser.memory_control."""

from .memory_control.chromium_flags import (
    YOUTUBE_BLOAT_SUBSTRINGS,
    YOUTUBE_RAM_DIET_JS,
    get_low_ram_chromium_args,
    is_youtube_bloat_url,
)
from .memory_control.controller import MemoryControlManager, run_memory_saver_pass
from .memory_control.process_metrics import trim_process_tree_memory

__all__ = [
    "MemoryControlManager",
    "YOUTUBE_BLOAT_SUBSTRINGS",
    "YOUTUBE_RAM_DIET_JS",
    "get_low_ram_chromium_args",
    "is_youtube_bloat_url",
    "run_memory_saver_pass",
    "trim_process_tree_memory",
]
