"""Single-instance argv IPC so external links (http://, https://, .html, .pdf) open in the running window."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import secrets
import socket
import threading
from typing import Any, Callable

from ..paths import get_data_dir
from .win32_process import is_pid_alive

logger = logging.getLogger("lumen.ipc")

_KNOWN_FLAGS = {"--self-test", "--new-window", "--background", "--silent", "--no-single-instance"}
_LOCAL_OPEN_EXTS = {
    ".html", ".htm", ".shtml", ".xhtml", ".pdf",
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg",
    ".mp4", ".webm", ".mp3", ".wav", ".ogg", ".txt", ".json",
}


def parse_launch_argv(argv: list[str]) -> dict[str, Any]:
    """Extract navigable URLs/files and launch flags from CLI arguments."""
    urls: list[str] = []
    new_window = False
    background = False
    skip_next = False

    for arg in argv:
        if skip_next:
            skip_next = False
            continue
        raw = str(arg or "").strip()
        if not raw:
            continue
        low = raw.lower()
        if low == "--self-test":
            skip_next = True
            continue
        if low == "--new-window":
            new_window = True
            continue
        if low == "--background":
            background = True
            continue
        if raw.startswith("-"):
            continue

        if low.startswith(("http://", "https://", "lumen://", "file://", "about:", "data:")):
            urls.append(raw)
            continue

        # Local file path opened via shell association (e.g. double-clicking a .html or .pdf file)
        try:
            p = Path(raw)
            if p.is_file() and (p.suffix.lower() in _LOCAL_OPEN_EXTS or p.suffix):
                urls.append(p.resolve().as_uri())
                continue
        except Exception:
            pass

        # Bare domain fallback
        if "." in raw and " " not in raw:
            urls.append("https://" + raw)

    return {"urls": urls, "new_window": new_window, "background": background}


def _lock_file_path(data_dir: Path | None = None) -> Path:
    base = data_dir or get_data_dir()
    base.mkdir(parents=True, exist_ok=True)
    return base / "instance.json"


def _send_ipc_payload(port: int, payload: dict[str, Any], timeout: float = 1.5) -> dict[str, Any] | None:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout) as sock:
            sock.settimeout(timeout)
            raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            sock.sendall(raw)
            buf = b""
            while b"\n" not in buf and len(buf) < 65536:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf += chunk
            if not buf:
                return None
            return json.loads(buf.split(b"\n", 1)[0].decode("utf-8", errors="ignore"))
    except Exception:
        return None


def try_forward_to_running_instance(
    argv: list[str],
    data_dir: Path | None = None,
) -> bool:
    """If another Lumen Browser instance owns this profile, forward URLs/focus to it and return True."""
    lock_path = _lock_file_path(data_dir)
    if not lock_path.is_file():
        return False
    try:
        info = json.loads(lock_path.read_text(encoding="utf-8"))
        pid = int(info.get("pid") or 0)
        port = int(info.get("port") or 0)
        token = str(info.get("token") or "")
    except Exception:
        return False

    if not pid or not port or not token or pid == os.getpid() or not is_pid_alive(pid):
        try:
            lock_path.unlink(missing_ok=True)
        except Exception:
            pass
        return False

    parsed = parse_launch_argv(argv)
    resp = _send_ipc_payload(
        port,
        {
            "token": token,
            "action": "open_urls",
            "urls": parsed["urls"],
            "new_window": parsed["new_window"],
        },
    )
    return bool(resp and resp.get("ok"))


class SingleInstanceServer:
    """Lightweight authenticated localhost IPC listener for the primary browser process."""

    def __init__(
        self,
        on_message: Callable[[dict[str, Any]], dict[str, Any] | None],
        data_dir: Path | None = None,
    ) -> None:
        self._on_message = on_message
        self._lock_path = _lock_file_path(data_dir)
        self._token = secrets.token_hex(16)
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop_evt = threading.Event()
        self.port: int = 0

    def start(self) -> int:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(8)
        srv.settimeout(0.5)
        self._sock = srv
        self.port = int(srv.getsockname()[1])

        payload = {
            "pid": os.getpid(),
            "port": self.port,
            "token": self._token,
        }
        try:
            self._lock_path.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            logger.exception("Failed writing single-instance lock file")

        self._thread = threading.Thread(target=self._serve_loop, name="LumenSingleInstanceIPC", daemon=True)
        self._thread.start()
        return self.port

    def _serve_loop(self) -> None:
        while not self._stop_evt.is_set() and self._sock is not None:
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(2.0)
            buf = b""
            while b"\n" not in buf and len(buf) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
            if not buf:
                return
            msg = json.loads(buf.split(b"\n", 1)[0].decode("utf-8", errors="ignore"))
            if not isinstance(msg, dict) or msg.get("token") != self._token:
                conn.sendall(b'{"ok":false,"error":"unauthorized"}\n')
                return
            res = self._on_message(msg) or {"ok": True}
            conn.sendall((json.dumps(res, ensure_ascii=False) + "\n").encode("utf-8"))
        except Exception:
            try:
                conn.sendall(b'{"ok":false}\n')
            except Exception:
                pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def stop(self) -> None:
        self._stop_evt.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        try:
            if self._lock_path.is_file():
                info = json.loads(self._lock_path.read_text(encoding="utf-8"))
                if int(info.get("pid") or 0) == os.getpid():
                    self._lock_path.unlink(missing_ok=True)
        except Exception:
            pass
