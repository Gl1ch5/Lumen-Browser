"""Generate PyInstaller VSVersionInfo files so Windows Task Manager displays 'Lumen Browser'."""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from browser import APP_NAME, __version__


def _version_tuple(ver: str) -> tuple[int, int, int, int]:
    parts = [int(p) for p in ver.split(".") if p.isdigit()]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])  # type: ignore[return-value]


def render_version_info(
    file_description: str,
    internal_name: str,
    original_filename: str,
    product_name: str = APP_NAME,
    version: str = __version__,
) -> str:
    v = _version_tuple(version)
    v_str = ".".join(str(x) for x in v)
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={v},
    prodvers={v},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040904B0',
          [
            StringStruct('CompanyName', 'Gl1ch5'),
            StringStruct('FileDescription', '{file_description}'),
            StringStruct('FileVersion', '{v_str}'),
            StringStruct('InternalName', '{internal_name}'),
            StringStruct('OriginalFilename', '{original_filename}'),
            StringStruct('ProductName', '{product_name}'),
            StringStruct('ProductVersion', '{v_str}')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def write_all_version_files() -> tuple[Path, Path]:
    out_dir = Path(__file__).resolve().parent
    browser_ver = out_dir / "browser_version.txt"
    setup_ver = out_dir / "setup_version.txt"
    browser_ver.write_text(
        render_version_info(
            file_description=APP_NAME,
            internal_name="LumenBrowser",
            original_filename="LumenBrowser.exe",
        ),
        encoding="utf-8",
    )
    setup_ver.write_text(
        render_version_info(
            file_description=f"{APP_NAME} Setup",
            internal_name="LumenBrowserSetup",
            original_filename="LumenBrowserSetup.exe",
        ),
        encoding="utf-8",
    )
    return browser_ver, setup_ver


if __name__ == "__main__":
    a, b = write_all_version_files()
    print(f"Generated {a} and {b}")
