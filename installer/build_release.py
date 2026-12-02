"""Build script for Lumen Browser onedir app, update zip, Setup.exe installer, and portable EXE."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from installer.version_info import write_all_version_files


def _run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(ROOT), check=True)


def _zip_dir(src_dir: Path, out_zip: Path) -> None:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for p in sorted(src_dir.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(src_dir))


def build_all(dist_dir: Path | None = None, build_portable: bool = True) -> dict[str, Path]:
    dist = (dist_dir or (ROOT / "dist")).resolve()
    dist.mkdir(parents=True, exist_ok=True)
    write_all_version_files()

    app_dist = ROOT / "build" / "dist_app"
    shutil.rmtree(app_dist, ignore_errors=True)

    # 1. Build --onedir app (zero bootloader overhead, unified Task Manager RAM grouping)
    _run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", str(app_dist),
        "LumenBrowserApp.spec",
    ])
    onedir_root = app_dist / "LumenBrowser"
    assert (onedir_root / "LumenBrowser.exe").is_file(), f"Missing {onedir_root / 'LumenBrowser.exe'}"

    # 2. Pack payload.zip (embedded into Setup.exe + also published as update archive)
    payload_zip = ROOT / "build" / "payload.zip"
    _zip_dir(onedir_root, payload_zip)
    update_zip = dist / "LumenBrowser-update.zip"
    shutil.copy2(payload_zip, update_zip)

    # 3. Build LumenBrowserSetup.exe
    _run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", str(dist),
        "LumenBrowserSetup.spec",
    ])
    setup_exe = dist / "LumenBrowserSetup.exe"
    assert setup_exe.is_file(), f"Missing {setup_exe}"

    out: dict[str, Path] = {
        "setup_exe": setup_exe,
        "update_zip": update_zip,
        "onedir_exe": onedir_root / "LumenBrowser.exe",
    }

    # 4. Build portable single-file LumenBrowser.exe
    if build_portable:
        _run([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
            "--distpath", str(dist),
            "LumenBrowser.spec",
        ])
        portable_exe = dist / "LumenBrowser.exe"
        assert portable_exe.is_file(), f"Missing {portable_exe}"
        out["portable_exe"] = portable_exe

    return out


if __name__ == "__main__":
    alt = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    res = build_all(dist_dir=alt, build_portable=True)
    for k, v in res.items():
        size_mb = v.stat().st_size / (1024 * 1024)
        print(f"Built {k}: {v} ({size_mb:.1f} MB)")
