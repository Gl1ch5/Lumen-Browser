"""GitHub Releases auto-updater with delta zip & silent Setup.exe installation support."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.request
import zipfile

from .. import GITHUB_REPO, __version__
from ..paths import get_data_dir

logger = logging.getLogger("lumen.updater")

RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


def parse_version(tag: str) -> tuple[int, ...]:
    """Parse semantic version tags like 'v7.1.2' or '7.0.0' into comparable integer tuples."""
    cleaned = re.sub(r"^[^0-9]*", "", str(tag or "").strip())
    parts = re.findall(r"\d+", cleaned)
    if not parts:
        return (0, 0, 0)
    nums = [int(p) for p in parts[:4]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def is_newer_version(remote_tag: str, current_ver: str = __version__) -> bool:
    return parse_version(remote_tag) > parse_version(current_ver)


def select_best_asset(
    assets: list[dict[str, Any]],
    current_ver: str = __version__,
    remote_ver: str = "",
    is_onedir: bool = False,
) -> dict[str, Any] | None:
    """Choose the smallest/safest release asset: delta zip -> full update zip -> Setup.exe -> portable EXE."""
    if not assets:
        return None

    by_name = {str(a.get("name") or "").lower(): a for a in assets if isinstance(a, dict)}
    cur_norm = ".".join(str(x) for x in parse_version(current_ver)[:3])
    rem_norm = ".".join(str(x) for x in parse_version(remote_ver)[:3]) if remote_ver else ""

    # 1. Exact delta package for onedir installs
    if is_onedir and rem_norm:
        for cand in (
            f"lumenbrowser-delta-{cur_norm}-to-{rem_norm}.zip",
            f"lumenbrowser-delta-v{cur_norm}-to-v{rem_norm}.zip",
        ):
            if cand in by_name:
                return {**by_name[cand], "kind": "delta_zip"}

    # 2. Onedir update zip or Setup.exe
    if is_onedir:
        for name, a in by_name.items():
            if name.endswith(".zip") and ("update" in name or "app" in name or "onedir" in name):
                return {**a, "kind": "update_zip"}

    for name, a in by_name.items():
        if name.endswith(".exe") and "setup" in name:
            return {**a, "kind": "setup_exe"}

    for name, a in by_name.items():
        if name == "lumenbrowser.exe" or (name.endswith(".exe") and "lumen" in name):
            return {**a, "kind": "portable_exe"}

    return None


def _is_onedir_install() -> bool:
    if not getattr(sys, "frozen", False):
        return False
    exe_dir = Path(sys.executable).resolve().parent
    return (exe_dir / "_internal").is_dir() or (exe_dir / "assets").is_dir()


def _open_url(
    url: str,
    local_proxy_url: str | None = None,
    timeout: float = 12.0,
    headers: dict[str, str] | None = None,
) -> Any:
    req_headers = {
        "User-Agent": f"LumenBrowser/{__version__}",
        "Accept": "application/vnd.github+json",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    if local_proxy_url:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": local_proxy_url, "https": local_proxy_url})
        )
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(131072), b""):
            h.update(chunk)
    return h.hexdigest().lower()


class UpdateManager:
    """Checks GitHub Releases, downloads delta/silent updates, and applies them safely."""

    def __init__(self, updates_dir: Path | None = None) -> None:
        self.updates_dir = (updates_dir or (get_data_dir() / "updates")).resolve()
        self.updates_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {
            "status": "idle",  # idle | checking | available | up_to_date | downloading | ready | error
            "current_version": __version__,
            "latest_version": __version__,
            "release_name": "",
            "release_notes": "",
            "release_url": f"https://github.com/{GITHUB_REPO}/releases",
            "asset_name": "",
            "asset_kind": "",
            "asset_size": 0,
            "download_url": "",
            "downloaded_path": "",
            "bytes_received": 0,
            "percent": 0,
            "checked_at": 0,
            "error": "",
        }
        self._downloading = False

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def check_for_updates(self, local_proxy_url: str | None = None) -> dict[str, Any]:
        with self._lock:
            self._state["status"] = "checking"
            self._state["error"] = ""

        try:
            with _open_url(RELEASES_API_URL, local_proxy_url=local_proxy_url, timeout=10.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if not isinstance(data, dict):
                raise RuntimeError("Invalid GitHub response")

            tag = str(data.get("tag_name") or "").strip()
            assets = data.get("assets") if isinstance(data.get("assets"), list) else []
            chosen = select_best_asset(
                assets,
                current_ver=__version__,
                remote_ver=tag,
                is_onedir=_is_onedir_install(),
            )
            newer = bool(tag) and is_newer_version(tag, __version__)

            with self._lock:
                self._state.update(
                    {
                        "status": "available" if newer else "up_to_date",
                        "latest_version": tag.lstrip("v") or __version__,
                        "release_name": str(data.get("name") or tag),
                        "release_notes": str(data.get("body") or "")[:2000],
                        "release_url": str(data.get("html_url") or self._state["release_url"]),
                        "asset_name": str(chosen.get("name") or "") if chosen else "",
                        "asset_kind": str(chosen.get("kind") or "") if chosen else "",
                        "asset_size": int(chosen.get("size") or 0) if chosen else 0,
                        "download_url": str(chosen.get("browser_download_url") or "") if chosen else "",
                        "checked_at": int(time.time()),
                        "error": "",
                    }
                )
                return dict(self._state)
        except Exception as exc:
            logger.warning("Update check failed: %s", exc)
            with self._lock:
                self._state["status"] = "error"
                self._state["error"] = str(exc)
                self._state["checked_at"] = int(time.time())
                return dict(self._state)

    def start_download(
        self,
        local_proxy_url: str | None = None,
        on_ready: Any = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._downloading:
                return dict(self._state)
            dl_url = str(self._state.get("download_url") or "").strip()
            asset_name = str(self._state.get("asset_name") or "").strip()
            if not dl_url or not asset_name:
                return {"ok": False, "error": "Нет доступного файла обновления"}
            self._downloading = True
            self._state["status"] = "downloading"
            self._state["bytes_received"] = 0
            self._state["percent"] = 0
            self._state["error"] = ""

        def _worker() -> None:
            out_path = self.updates_dir / os.path.basename(asset_name)
            tmp_path = out_path.with_suffix(out_path.suffix + ".part")
            try:
                with _open_url(
                    dl_url,
                    local_proxy_url=local_proxy_url,
                    timeout=30.0,
                    headers={"Accept": "application/octet-stream"},
                ) as resp:
                    total = int(resp.headers.get("Content-Length") or self._state.get("asset_size") or 0)
                    rec = 0
                    with open(tmp_path, "wb") as fh:
                        while True:
                            chunk = resp.read(65536)
                            if not chunk:
                                break
                            fh.write(chunk)
                            rec += len(chunk)
                            pct = min(100, int((rec * 100) / total)) if total > 0 else 0
                            with self._lock:
                                self._state["bytes_received"] = rec
                                self._state["asset_size"] = total or rec
                                self._state["percent"] = pct

                if out_path.suffix.lower() == ".zip":
                    # Verify zip integrity before marking ready
                    with zipfile.ZipFile(tmp_path, "r") as zf:
                        bad = zf.testzip()
                        if bad is not None:
                            raise RuntimeError(f"Повреждённый архив обновления: {bad}")

                if out_path.exists():
                    out_path.unlink(missing_ok=True)
                tmp_path.replace(out_path)
                sha = _sha256_file(out_path)

                with self._lock:
                    self._state["status"] = "ready"
                    self._state["downloaded_path"] = str(out_path)
                    self._state["sha256"] = sha
                    self._state["percent"] = 100
                    self._downloading = False
                if on_ready:
                    on_ready(self.get_status())
            except Exception as exc:
                logger.exception("Update download failed")
                try:
                    tmp_path.unlink(missing_ok=True)
                except Exception:
                    pass
                with self._lock:
                    self._state["status"] = "error"
                    self._state["error"] = str(exc)
                    self._downloading = False

        threading.Thread(target=_worker, name="LumenUpdateDownload", daemon=True).start()
        return self.get_status()

    @staticmethod
    def _spawn_detached(cmd: list[str]) -> None:
        """Spawn an updater process outside Lumen's KILL_ON_JOB_CLOSE Job Object so it survives app exit."""
        CREATE_BREAKAWAY_FROM_JOB = 0x01000000
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        CREATE_NO_WINDOW = 0x08000000
        DETACHED_PROCESS = 0x00000008
        preferred_flags = (
            CREATE_BREAKAWAY_FROM_JOB
            | CREATE_NEW_PROCESS_GROUP
            | CREATE_NO_WINDOW
            | DETACHED_PROCESS
        )
        fallback_flags = CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW | DETACHED_PROCESS
        try:
            subprocess.Popen(cmd, creationflags=preferred_flags, close_fds=True)
        except OSError:
            subprocess.Popen(cmd, creationflags=fallback_flags, close_fds=True)

    def apply_downloaded_update(self, silent: bool = True, relaunch: bool = True) -> dict[str, Any]:
        """Spawn a detached silent updater to swap binaries after this process exits."""
        with self._lock:
            path_str = str(self._state.get("downloaded_path") or "")
            kind = str(self._state.get("asset_kind") or "")

        dl_path = Path(path_str)
        if not path_str or not dl_path.is_file():
            return {"ok": False, "error": "Файл обновления не загружен"}

        pid = os.getpid()

        if kind == "setup_exe":
            args = [str(dl_path), "--update", f"--wait-pid={pid}"]
            if silent:
                args.append("--silent")
            if relaunch:
                args.append("--launch")
            if getattr(sys, "frozen", False):
                args.append(f"--dir={Path(sys.executable).resolve().parent}")
            self._spawn_detached(args)
            return {"ok": True, "mode": "setup_exe", "should_exit": True}

        if not getattr(sys, "frozen", False):
            return {"ok": False, "error": "Применение бинарного обновления доступно в установленной версии EXE"}

        current_exe = Path(sys.executable).resolve()
        install_dir = current_exe.parent
        helper_ps = self.updates_dir / "apply_update.ps1"
        staging_dir = self.updates_dir / "staging"
        log_file = self.updates_dir / "apply_update.log"

        def _psq(p: Path) -> str:
            return str(p).replace("'", "''")

        relaunch_line = (
            f"Start-Process -FilePath '{_psq(current_exe)}' -WorkingDirectory '{_psq(install_dir)}'"
            if relaunch
            else ""
        )

        if kind in ("delta_zip", "update_zip"):
            script = f"""$ErrorActionPreference = 'Continue'
$logPath = '{_psq(log_file)}'
function Log($m) {{ Add-Content -Path $logPath -Value ("[" + (Get-Date -Format 's') + "] " + $m) -ErrorAction SilentlyContinue }}
Log "Starting zip update pid={pid}"

$pidToWait = {pid}
$installDir = '{_psq(install_dir)}'
$zipPath = '{_psq(dl_path)}'
$staging = '{_psq(staging_dir)}'

for ($i = 0; $i -lt 120; $i++) {{
    $alive = Get-Process -Id $pidToWait -ErrorAction SilentlyContinue
    if (-not $alive) {{ break }}
    Start-Sleep -Milliseconds 250
}}
Start-Sleep -Milliseconds 500

try {{
    if (Test-Path $staging) {{ Remove-Item -Path $staging -Recurse -Force -ErrorAction SilentlyContinue }}
    New-Item -ItemType Directory -Path $staging -Force | Out-Null
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zipPath, $staging)
    Log "Extracted zip to staging"

    $files = Get-ChildItem -Path $staging -Recurse -File
    foreach ($f in $files) {{
        $rel = $f.FullName.Substring($staging.Length).TrimStart('\\', '/')
        $dst = Join-Path $installDir $rel
        $dstDir = Split-Path -Parent $dst
        if ($dstDir -and -not (Test-Path $dstDir)) {{
            New-Item -ItemType Directory -Path $dstDir -Force | Out-Null
        }}
        $copied = $false
        for ($try = 0; $try -lt 10; $try++) {{
            try {{
                Copy-Item -Path $f.FullName -Destination $dst -Force -ErrorAction Stop
                $copied = $true
                break
            }} catch {{
                Start-Sleep -Milliseconds 400
            }}
        }}
        if (-not $copied) {{ Log "FAILED copying $rel" }}
    }}
    Log "Copied $($files.Count) files into $installDir"
    Remove-Item -Path $staging -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -Path $zipPath -Force -ErrorAction SilentlyContinue
}} catch {{
    Log ("ERROR: " + $_.Exception.Message)
}}

Log "Relaunching browser"
{relaunch_line}
"""
        else:
            # Portable single EXE atomic replace with retry
            script = f"""$ErrorActionPreference = 'Continue'
$logPath = '{_psq(log_file)}'
function Log($m) {{ Add-Content -Path $logPath -Value ("[" + (Get-Date -Format 's') + "] " + $m) -ErrorAction SilentlyContinue }}
Log "Starting portable EXE update pid={pid}"

$pidToWait = {pid}
for ($i = 0; $i -lt 120; $i++) {{
    if (-not (Get-Process -Id $pidToWait -ErrorAction SilentlyContinue)) {{ break }}
    Start-Sleep -Milliseconds 250
}}
Start-Sleep -Milliseconds 500

for ($try = 0; $try -lt 10; $try++) {{
    try {{
        Copy-Item -Path '{_psq(dl_path)}' -Destination '{_psq(current_exe)}' -Force -ErrorAction Stop
        Remove-Item -Path '{_psq(dl_path)}' -Force -ErrorAction SilentlyContinue
        Log "Portable EXE replaced"
        break
    }} catch {{
        Start-Sleep -Milliseconds 400
    }}
}}
{relaunch_line}
"""
        helper_ps.write_text(script, encoding="utf-8-sig")
        self._spawn_detached(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(helper_ps)]
        )
        return {"ok": True, "mode": kind or "portable_exe", "should_exit": True}
