"""Every running window's own pipe: its name, finding them, sending one command to each."""

import os
import secrets
import socket
import sys
import threading
from typing import List

from io_modules.project_claim import encode_claim_command, resolve_pipe_folder, resolve_pipe_path

WINDOW_NAME_PREFIX = "spectra-window-"
WINDOW_RELOAD_DSP_PARAMETERS = "reload_dsp_parameters"

CONNECT_TIMEOUT_S = 0.3


def build_window_name() -> str:
    """A name no other window takes: this process and a random part (two windows of one process, tests)."""
    return f"{WINDOW_NAME_PREFIX}{os.getpid()}-{secrets.token_hex(4)}"


def find_running_windows() -> List[str]:
    """
    The names of the window pipes in the pipe folder. On Unix a window that
    crashed leaves its socket file behind; a send to it is refused and skipped.
    """
    try:
        names = os.listdir(resolve_pipe_folder())
    except OSError:
        return []
    return sorted(name for name in names if name.startswith(WINDOW_NAME_PREFIX))


def send_window_command(command: str) -> int:
    """
    Sends `command` to every running window and returns to how many it went.
    Does not wait for a window to read it: on Unix the socket buffers the
    command, so it is sent here and a socket a crashed window left behind is
    refused, skipped and not counted; on Windows Qt's pipe has no buffer and a
    write returns once the window reads it, so each goes from a daemon thread of
    its own and every pipe found counts (a pipe there ends with its process).
    """
    data = encode_claim_command(command)
    names = find_running_windows()
    if sys.platform != "win32":
        return sum(_send_unix(resolve_pipe_path(name), data) for name in names)
    for name in names:
        threading.Thread(target=_send_windows, args=(resolve_pipe_path(name), data),
                         name=f"window command {name}", daemon=True).start()
    return len(names)


def _send_unix(path: str, data: bytes) -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(CONNECT_TIMEOUT_S)
        try:
            client.connect(path)
            client.sendall(data)
        except OSError:
            return False  # gone meanwhile, crashed, or another user's: nothing to tell
    return True


def _send_windows(path: str, data: bytes) -> None:
    try:
        with open(path, "r+b", buffering=0) as pipe:
            pipe.write(data)
    except OSError:
        pass  # gone meanwhile, or another user's: nothing to tell
