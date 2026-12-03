"""Custom application icon manager: built-in presets, custom PNG/ICO import, live Win32 icon & shortcut sync."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import os
from pathlib import Path
import struct
import time
from typing import Any

from ..paths import get_data_dir, resource_path

logger = logging.getLogger("lumen.app_icon")

PNG_SIG = b"\x89PNG\r\n\x1a\n"
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)

WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
SHCNE_ASSOCCHANGED = 0x08000000

ICON_PRESETS: tuple[dict[str, str], ...] = (
    {"id": "default", "name_ru": "Классическая", "name_en": "Classic"},
    {"id": "obsidian", "name_ru": "Обсидиан и золото", "name_en": "Obsidian Gold"},
    {"id": "paper", "name_ru": "Светлая", "name_en": "Paper Light"},
    {"id": "cobalt", "name_ru": "Кобальт", "name_en": "Cobalt Solid"},
    {"id": "emerald", "name_ru": "Изумруд", "name_en": "Emerald Night"},
    {"id": "crimson", "name_ru": "Алая", "name_en": "Crimson Pulse"},
    {"id": "violet", "name_ru": "Ультрафиолет", "name_en": "Ultraviolet"},
    {"id": "monochrome", "name_ru": "Монохром", "name_en": "Monochrome"},
)

VALID_PRESET_IDS: frozenset[str] = frozenset(p["id"] for p in ICON_PRESETS)


def get_custom_icons_dir(data_dir: Path | None = None) -> Path:
    d = (data_dir or get_data_dir()) / "app_icons"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_preset_paths(preset_id: str) -> tuple[Path, Path]:
    pid = preset_id if preset_id in VALID_PRESET_IDS else "default"
    ico = Path(resource_path("assets", "icons", f"{pid}.ico"))
    png = Path(resource_path("assets", "icons", f"{pid}.png"))
    if not ico.is_file():
        ico = Path(resource_path("assets", "icon.ico"))
    if not png.is_file():
        png = Path(resource_path("assets", "icon.png"))
    return ico, png


def is_valid_ico(raw: bytes) -> bool:
    if len(raw) < 22:
        return False
    reserved, img_type, count = struct.unpack_from("<HHH", raw, 0)
    return reserved == 0 and img_type == 1 and 1 <= count <= 64


def is_png_bytes(raw: bytes) -> bool:
    return len(raw) >= 24 and raw[:8] == PNG_SIG


def _png_dimensions(png_bytes: bytes) -> tuple[int, int]:
    if not is_png_bytes(png_bytes):
        return (256, 256)
    w, h = struct.unpack_from(">II", png_bytes, 16)
    return (max(1, int(w)), max(1, int(h)))


def pack_png_frames_to_ico(frames: list[tuple[int, int, bytes]]) -> bytes:
    """Pack one or more (width, height, png_bytes) tuples into a valid Windows ICO binary."""
    if not frames:
        raise ValueError("No PNG frames supplied")
    count = len(frames)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries: list[bytes] = []
    blobs: list[bytes] = []
    for w, h, data in frames:
        bw = 0 if w >= 256 else max(1, min(255, int(w)))
        bh = 0 if h >= 256 else max(1, min(255, int(h)))
        entries.append(
            struct.pack("<BBBBHHII", bw, bh, 0, 0, 1, 32, len(data), offset)
        )
        blobs.append(data)
        offset += len(data)
    return header + b"".join(entries) + b"".join(blobs)


def _resize_image_bytes_dotnet(raw_bytes: bytes, size: int) -> bytes | None:
    """Decode arbitrary raster bytes via System.Drawing and export square PNG of `size`x`size`."""
    try:
        from System.Drawing import Bitmap, Color, Graphics, Imaging, Rectangle
        from System.Drawing.Drawing2D import (
            CompositingQuality,
            InterpolationMode,
            SmoothingMode,
        )
        from System.IO import MemoryStream

        src_ms = MemoryStream(raw_bytes)
        try:
            src = Bitmap(src_ms)
            try:
                sw = max(1, int(src.Width))
                sh = max(1, int(src.Height))
                scale = min(size / float(sw), size / float(sh))
                dw = max(1, int(round(sw * scale)))
                dh = max(1, int(round(sh * scale)))
                dx = (size - dw) // 2
                dy = (size - dh) // 2

                dst = Bitmap(size, size)
                try:
                    g = Graphics.FromImage(dst)
                    try:
                        g.Clear(Color.Transparent)
                        g.InterpolationMode = InterpolationMode.HighQualityBicubic
                        g.SmoothingMode = SmoothingMode.HighQuality
                        g.CompositingQuality = CompositingQuality.HighQuality
                        g.DrawImage(src, Rectangle(dx, dy, dw, dh))
                    finally:
                        g.Dispose()
                    out_ms = MemoryStream()
                    try:
                        dst.Save(out_ms, Imaging.ImageFormat.Png)
                        return bytes(out_ms.ToArray())
                    finally:
                        out_ms.Dispose()
                finally:
                    dst.Dispose()
            finally:
                src.Dispose()
        finally:
            src_ms.Dispose()
    except Exception:
        return None


def _extract_png_from_ico_pure(ico_bytes: bytes) -> bytes | None:
    """Extract the largest embedded PNG frame from an ICO file without external dependencies."""
    if not is_valid_ico(ico_bytes):
        return None
    _, _, count = struct.unpack_from("<HHH", ico_bytes, 0)
    best: tuple[int, bytes] | None = None
    for i in range(count):
        base = 6 + i * 16
        if base + 16 > len(ico_bytes):
            break
        bw, bh, _, _, _, _, size, offset = struct.unpack_from("<BBBBHHII", ico_bytes, base)
        w = 256 if bw == 0 else bw
        h = 256 if bh == 0 else bh
        chunk = ico_bytes[offset : offset + size]
        if is_png_bytes(chunk):
            area = w * h
            if best is None or area > best[0]:
                best = (area, chunk)
    return best[1] if best else None


def extract_png_preview_from_ico(ico_bytes: bytes) -> bytes | None:
    """Convert an ICO binary into a 256x256 (or largest available) PNG preview for UI display."""
    # Prefer embedded high-res PNG frame first (zero recompression)
    embedded = _extract_png_from_ico_pure(ico_bytes)
    if embedded is not None:
        w, h = _png_dimensions(embedded)
        if w >= 64 and h >= 64:
            return embedded
    # Fall back to System.Drawing.Icon (handles classic BMP/DIB ICO files like Chrome/Firefox icons)
    try:
        from System.Drawing import Icon, Imaging, Size
        from System.IO import MemoryStream

        ms = MemoryStream(ico_bytes)
        try:
            ico = Icon(ms, Size(256, 256))
            try:
                bmp = ico.ToBitmap()
                try:
                    out_ms = MemoryStream()
                    try:
                        bmp.Save(out_ms, Imaging.ImageFormat.Png)
                        return bytes(out_ms.ToArray())
                    finally:
                        out_ms.Dispose()
                finally:
                    bmp.Dispose()
            finally:
                ico.Dispose()
        finally:
            ms.Dispose()
    except Exception:
        return embedded


def build_ico_and_png_from_upload(
    raw_bytes: bytes,
    filename: str = "",
) -> tuple[bytes, bytes]:
    """Convert uploaded .ico or raster image bytes into (ico_bytes, png_preview_bytes)."""
    if not raw_bytes or len(raw_bytes) < 16:
        raise ValueError("Empty or invalid icon file")
    if len(raw_bytes) > 12 * 1024 * 1024:
        raise ValueError("Icon file too large (max 12 MB)")

    ext = Path(filename or "").suffix.lower()
    if ext == ".ico" or is_valid_ico(raw_bytes):
        if not is_valid_ico(raw_bytes):
            raise ValueError("Invalid .ico file header")
        png_preview = extract_png_preview_from_ico(raw_bytes)
        if png_preview is None:
            # Fallback to default preview if exotic ICO cannot be rasterized
            _, def_png = get_preset_paths("default")
            png_preview = def_png.read_bytes() if def_png.is_file() else b""
        return raw_bytes, png_preview

    # Raster image (PNG / JPG / BMP / GIF) -> build multi-size PNG-in-ICO
    frames: list[tuple[int, int, bytes]] = []
    preview_png: bytes | None = None
    for sz in ICO_SIZES:
        resized = _resize_image_bytes_dotnet(raw_bytes, sz)
        if resized and is_png_bytes(resized):
            frames.append((sz, sz, resized))
            if sz == 256:
                preview_png = resized

    if not frames:
        # Pure-Python fallback (e.g. unit tests without CLR): accept valid PNG directly
        if is_png_bytes(raw_bytes):
            w, h = _png_dimensions(raw_bytes)
            frames.append((w, h, raw_bytes))
            preview_png = raw_bytes
        else:
            raise ValueError("Unsupported image format (use PNG or ICO)")

    if preview_png is None:
        preview_png = frames[-1][2]

    ico_bytes = pack_png_frames_to_ico(frames)
    return ico_bytes, preview_png


def save_custom_icon(
    raw_bytes: bytes,
    filename: str = "",
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Save a user-supplied PNG/ICO as Lumen's custom app icon (both .ico and .png preview)."""
    ico_bytes, png_bytes = build_ico_and_png_from_upload(raw_bytes, filename=filename)
    icons_dir = get_custom_icons_dir(data_dir)
    ico_path = icons_dir / "custom.ico"
    png_path = icons_dir / "custom.png"
    ico_path.write_bytes(ico_bytes)
    if png_bytes:
        png_path.write_bytes(png_bytes)
    ver = int(time.time() * 1000)
    return {
        "ok": True,
        "preset": "custom",
        "ico_path": str(ico_path),
        "png_path": str(png_path),
        "version": ver,
    }


def has_custom_icon(data_dir: Path | None = None) -> bool:
    d = get_custom_icons_dir(data_dir)
    return (d / "custom.ico").is_file()


def resolve_active_icon_paths(
    settings: dict[str, Any] | None = None,
    data_dir: Path | None = None,
) -> tuple[Path, Path]:
    """Return (ico_path, png_path) for the currently selected app icon."""
    choice = str((settings or {}).get("app_icon", "default") or "default").strip().lower()
    if choice == "custom":
        d = get_custom_icons_dir(data_dir)
        ico = d / "custom.ico"
        png = d / "custom.png"
        if ico.is_file():
            if not png.is_file():
                _, def_png = get_preset_paths("default")
                png = def_png
            return ico, png
    return get_preset_paths(choice)


def list_icon_state(
    settings: dict[str, Any] | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Return full metadata for the Settings -> App Icon UI."""
    s = settings or {}
    active = str(s.get("app_icon", "default") or "default").strip().lower()
    custom_ok = has_custom_icon(data_dir)
    if active == "custom" and not custom_ok:
        active = "default"
    ver = 0
    if custom_ok:
        try:
            ver = int((get_custom_icons_dir(data_dir) / "custom.ico").stat().st_mtime * 1000)
        except Exception:
            ver = int(time.time() * 1000)
    presets = [
        {
            "id": p["id"],
            "name_ru": p["name_ru"],
            "name_en": p["name_en"],
            "preview_url": f"/api/app_icon/preview?id={p['id']}",
        }
        for p in ICON_PRESETS
    ]
    return {
        "active": active,
        "has_custom": custom_ok,
        "custom_preview_url": f"/api/app_icon/preview?id=custom&v={ver}" if custom_ok else "",
        "presets": presets,
    }


def apply_icon_to_form(form: Any, ico_path: Path) -> bool:
    """Apply an .ico file to a WinForms Form AND update its live Win32 Taskbar/Alt-Tab icons."""
    if form is None or not ico_path or not ico_path.is_file():
        return False
    ok = False
    path_str = str(ico_path)
    try:
        from System.Drawing import Icon

        new_icon = Icon(path_str)
        form.Icon = new_icon
        ok = True
    except Exception:
        logger.debug("WinForms Form.Icon assignment failed for %s", path_str, exc_info=True)

    # Also apply explicit small (16/24px) & big (32/48/256px) Win32 icons so Windows Taskbar updates live
    try:
        if form.IsHandleCreated:
            hwnd = int(form.Handle.ToInt64())
            user32 = ctypes.windll.user32
            user32.LoadImageW.argtypes = [
                wintypes.HINSTANCE,
                wintypes.LPCWSTR,
                wintypes.UINT,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.SendMessageW.argtypes = [
                wintypes.HWND,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
            ]
            user32.SendMessageW.restype = ctypes.c_ssize_t
            user32.DestroyIcon.argtypes = [wintypes.HANDLE]
            user32.DestroyIcon.restype = wintypes.BOOL

            h_small = user32.LoadImageW(None, path_str, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            h_big = user32.LoadImageW(None, path_str, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
            if not h_big:
                h_big = user32.LoadImageW(None, path_str, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)

            prev_handles = getattr(form, "_lumen_hicons", [])
            new_handles: list[int] = []
            if h_small:
                user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, h_small)
                new_handles.append(int(h_small))
                ok = True
            if h_big:
                user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, h_big)
                new_handles.append(int(h_big))
                ok = True
            setattr(form, "_lumen_hicons", new_handles)
            for old_h in prev_handles:
                try:
                    user32.DestroyIcon(old_h)
                except Exception:
                    pass
    except Exception:
        logger.debug("Win32 WM_SETICON failed for %s", path_str, exc_info=True)
    return ok


def sync_existing_shortcuts_icon(ico_path: Path) -> dict[str, Any]:
    """Update existing Start Menu / Desktop shortcuts to use the chosen .ico and notify Windows Shell."""
    from .windows_integration import (
        create_shortcut,
        get_desktop_shortcut_path,
        get_start_menu_shortcut_path,
        resolve_browser_command,
    )

    updated: list[str] = []
    if not ico_path or not ico_path.is_file():
        return {"ok": False, "updated": updated}

    exe, _, _ = resolve_browser_command()
    args = ""
    if not exe.lower().endswith("lumenbrowser.exe"):
        main_py = str(Path(__file__).resolve().parent.parent.parent / "main.py")
        args = f'"{main_py}"'

    icon_spec = f"{ico_path},0"
    for label, lnk in (("start_menu", get_start_menu_shortcut_path()), ("desktop", get_desktop_shortcut_path())):
        if lnk.is_file():
            res = create_shortcut(lnk, target_exe=exe, arguments=args, icon_location=icon_spec)
            if res.get("ok"):
                updated.append(label)

    if updated:
        try:
            shell32 = ctypes.windll.shell32
            shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, 0, None, None)
        except Exception:
            pass
    return {"ok": True, "updated": updated}
