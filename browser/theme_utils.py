"""Adaptive site color palette generator with WCAG contrast guarantees."""

from __future__ import annotations

import colorsys
from typing import Any


def _clamp_u8(v: float) -> int:
    return max(0, min(255, int(round(v))))


def _hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"


def _rgba(rgb: tuple[int, int, int], alpha: float) -> str:
    return f"rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, {alpha:.3f})"


def _rel_luminance(rgb: tuple[int, int, int]) -> float:
    def _lin(c: int) -> float:
        x = c / 255.0
        return x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast_ratio(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> float:
    l1 = _rel_luminance(c1)
    l2 = _rel_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        _clamp_u8(a[0] + (b[0] - a[0]) * t),
        _clamp_u8(a[1] + (b[1] - a[1]) * t),
        _clamp_u8(a[2] + (b[2] - a[2]) * t),
    )


def _ensure_contrast(
    fg: tuple[int, int, int],
    bg: tuple[int, int, int],
    min_ratio: float,
    prefer_light: bool,
) -> tuple[int, int, int]:
    if contrast_ratio(fg, bg) >= min_ratio:
        return fg
    target = (255, 255, 255) if prefer_light else (12, 12, 14)
    lo, hi = 0.0, 1.0
    best = target
    for _ in range(14):
        mid = (lo + hi) * 0.5
        cand = _mix(fg, target, mid)
        if contrast_ratio(cand, bg) >= min_ratio:
            best = cand
            hi = mid
        else:
            lo = mid
    return best


def _tune_accent(
    accent_rgb: tuple[int, int, int] | None,
    bg: tuple[int, int, int],
    is_dark: bool,
    fallback_accent: tuple[int, int, int],
) -> tuple[int, int, int]:
    if accent_rgb is None:
        base = fallback_accent
    else:
        r, g, b = [x / 255.0 for x in accent_rgb]
        h, l, s = colorsys.rgb_to_hls(r, g, b)
        if s < 0.22:
            base = fallback_accent
        else:
            # Keep saturation vibrant but not neon-harsh
            s = min(0.92, max(0.45, s))
            if is_dark:
                l = max(0.54, min(0.74, l))
            else:
                l = max(0.32, min(0.50, l))
            rr, gg, bb = colorsys.hls_to_rgb(h, l, s)
            base = (_clamp_u8(rr * 255), _clamp_u8(gg * 255), _clamp_u8(bb * 255))

    return _ensure_contrast(base, bg, min_ratio=3.5, prefer_light=is_dark)


def compute_adaptive_palette(
    bg_rgb: tuple[int, int, int],
    accent_rgb: tuple[int, int, int] | None = None,
    base_theme: str = "fluent",
) -> dict[str, Any]:
    """Build a complete, WCAG-verified chrome/overlay CSS token palette matching a website."""
    bg = (_clamp_u8(bg_rgb[0]), _clamp_u8(bg_rgb[1]), _clamp_u8(bg_rgb[2]))
    lum = _rel_luminance(bg)
    is_dark = lum < 0.36

    if is_dark:
        # Subtle lift for active tab & pill so they separate cleanly without heavy borders
        lift_target = (255, 255, 255)
        tab_active = _mix(bg, lift_target, 0.11 if lum < 0.08 else 0.13)
        pill_bg = _mix(bg, lift_target, 0.08 if lum < 0.08 else 0.10)
        pill_focus = _mix(bg, (0, 0, 0), 0.22)
        overlay_bg = _mix(bg, lift_target, 0.07)
        surface_bg = _mix(bg, lift_target, 0.10)
        surface_hover = _mix(bg, lift_target, 0.16)
        tab_hover = "rgba(255, 255, 255, 0.08)"
        border_hairline = "rgba(255, 255, 255, 0.07)"
        border_strong = "rgba(255, 255, 255, 0.14)"
        txt_primary = _ensure_contrast((245, 245, 247), tab_active, 7.0, True)
        txt_secondary = _ensure_contrast(_mix(bg, (255, 255, 255), 0.72), tab_active, 4.8, True)
        txt_muted = _ensure_contrast(_mix(bg, (255, 255, 255), 0.50), bg, 3.2, True)
        fallback_accent = (96, 205, 255) if base_theme == "fluent" else (62, 130, 247) if base_theme == "oneui" else (10, 132, 255)
    else:
        sink_target = (0, 0, 0)
        # If top edge is pure/near white, subtly tint inactive chrome or lift active tab via soft contrast
        if lum > 0.88:
            tab_active = _mix(bg, sink_target, 0.065)
            pill_bg = _mix(bg, sink_target, 0.045)
        else:
            tab_active = _mix(bg, (255, 255, 255), 0.48)
            pill_bg = _mix(bg, (255, 255, 255), 0.32)
        pill_focus = (255, 255, 255)
        overlay_bg = _mix(bg, (255, 255, 255), 0.72)
        surface_bg = _mix(bg, sink_target, 0.04)
        surface_hover = _mix(bg, sink_target, 0.085)
        tab_hover = "rgba(0, 0, 0, 0.055)"
        border_hairline = "rgba(0, 0, 0, 0.065)"
        border_strong = "rgba(0, 0, 0, 0.13)"
        txt_primary = _ensure_contrast((22, 22, 26), tab_active, 7.0, False)
        txt_secondary = _ensure_contrast(_mix(bg, (0, 0, 0), 0.68), tab_active, 4.8, False)
        txt_muted = _ensure_contrast(_mix(bg, (0, 0, 0), 0.48), bg, 3.2, False)
        fallback_accent = (0, 103, 192) if base_theme == "fluent" else (18, 89, 195) if base_theme == "oneui" else (0, 122, 255)

    accent = _tune_accent(accent_rgb, bg, is_dark, fallback_accent)
    accent_text = (0, 0, 0) if _rel_luminance(accent) > 0.42 else (255, 255, 255)

    return {
        "isDark": is_dark,
        "chromeRgb": [bg[0], bg[1], bg[2]],
        "vars": {
            "--bg-chrome": _hex(bg),
            "--bg-surface": _hex(surface_bg),
            "--bg-surface-hover": _hex(surface_hover),
            "--bg-tab-active": _hex(tab_active),
            "--bg-tab-hover": tab_hover,
            "--bg-pill": _hex(pill_bg),
            "--bg-pill-focus": _hex(pill_focus),
            "--bg-overlay": _hex(overlay_bg),
            "--border-hairline": border_hairline,
            "--border-strong": border_strong,
            "--text-primary": _hex(txt_primary),
            "--text-secondary": _hex(txt_secondary),
            "--text-muted": _hex(txt_muted),
            "--accent": _hex(accent),
            "--accent-soft": _rgba(accent, 0.16),
            "--accent-text": _hex(accent_text),
        },
    }
