"""Compatibility shim re-exporting process RAM telemetry & tracker filter from browser.memory_control."""

from .memory_control.process_metrics import (
    BLOCKED_DOMAINS,
    PROCESSENTRY32W,
    PROCESS_MEMORY_COUNTERS_EX,
    PROCESS_QUERY_LIMITED_INFORMATION,
    PROCESS_SET_QUOTA,
    PROCESS_VM_READ,
    TH32CS_SNAPPROCESS,
    _get_process_private_mb,
    _kernel32,
    _psapi,
    get_browser_memory_mb,
    is_blocked_tracker_url,
    trim_process_tree_memory,
)

__all__ = [
    "BLOCKED_DOMAINS",
    "PROCESSENTRY32W",
    "PROCESS_MEMORY_COUNTERS_EX",
    "PROCESS_QUERY_LIMITED_INFORMATION",
    "PROCESS_SET_QUOTA",
    "PROCESS_VM_READ",
    "TH32CS_SNAPPROCESS",
    "_get_process_private_mb",
    "_kernel32",
    "_psapi",
    "get_browser_memory_mb",
    "is_blocked_tracker_url",
    "trim_process_tree_memory",
]
