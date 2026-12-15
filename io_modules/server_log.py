"""
The MCP server's log (mcp-gui-host §1.361 b.7): one file per start in the
`logs` folder of Spectra's per-user data, never set by the user.

`open_server_log()` tidies the folder -- server logs older than 30 days go,
at most 50 stay with the new one -- and opens
`spectra-mcp_<yyyymmdd-hhmmss>_<pid>.log`. `ServerLog.write(line)` puts a
time in front of every line and may be called from any thread; a log that
cannot be written stays quiet, the server keeps answering.

Several servers may run at once, so each has its own file and none rotates
a shared one. Only `spectra-mcp_*.log` files are tidied: the folder is
named generally so the app's own log can join it one day.

What does NOT belong here: what a line says (view_models/agent_tools and
spectra_mcp.py). Imports only the standard library and core.asset_paths:
the log opens before tools/list (§1.361 b.3).
"""

import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, TextIO

from core.asset_paths import user_data_dir

LOG_PREFIX = "spectra-mcp_"
LOG_SUFFIX = ".log"
MAX_LOG_AGE = timedelta(days=30)
MAX_LOG_FILES = 50


def build_log_folder() -> Path:
    """The `logs` folder of Spectra's per-user data (on Windows `%LOCALAPPDATA%\\Spectra\\logs`)."""
    return user_data_dir() / "logs"


class ServerLog:
    """One start's log file. `path` is where it lies, also when it could not be opened."""

    def __init__(self, path: Path, stream: Optional[TextIO]):
        self.path = str(path)
        self._stream = stream
        self._lock = threading.Lock()

    def write(self, line: str) -> None:
        """Writes `line` (it may span lines) after the time, and flushes: a killed server loses nothing."""
        stamp = datetime.now().isoformat(sep=" ", timespec="milliseconds")
        with self._lock:
            if self._stream is None:
                return
            try:
                self._stream.write(f"{stamp} {line}\n")
                self._stream.flush()
            except (OSError, ValueError):   # disk full, or written after close
                pass

    def close(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def open_server_log(folder: Optional[Path] = None, *, now: Optional[datetime] = None,
                    pid: Optional[int] = None) -> ServerLog:
    """
    Tidies `folder` (by default `build_log_folder()`) and opens this start's
    log in it. Never raises: a folder that cannot be written gives a log that
    writes nothing.
    """
    folder = build_log_folder() if folder is None else Path(folder)
    now = datetime.now() if now is None else now
    pid = os.getpid() if pid is None else pid
    path = folder / f"{LOG_PREFIX}{now:%Y%m%d-%H%M%S}_{pid}{LOG_SUFFIX}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        _remove_old_logs(folder, now)
        stream: Optional[TextIO] = open(path, "a", encoding="utf-8")   # noqa: SIM115 -- lives as long as the server
    except OSError:
        stream = None
    return ServerLog(path, stream)


def _remove_old_logs(folder: Path, now: datetime) -> None:
    """Removes server logs older than MAX_LOG_AGE, then all but the newest MAX_LOG_FILES - 1."""
    logs = []
    for path in folder.glob(f"{LOG_PREFIX}*{LOG_SUFFIX}"):
        try:
            logs.append((path.stat().st_mtime, path))
        except OSError:
            continue
    oldest_kept = (now - MAX_LOG_AGE).timestamp()
    logs.sort(reverse=True)
    for index, (modified, path) in enumerate(logs):
        if modified < oldest_kept or index >= MAX_LOG_FILES - 1:
            try:
                path.unlink()
            except OSError:   # another server still writes it (Windows)
                pass
