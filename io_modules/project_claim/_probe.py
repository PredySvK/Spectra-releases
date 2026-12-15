"""
"Does a window hold this project?" without Qt (#1166).

Qt's `QLocalServer.listen(name)` binds `\\\\.\\pipe\\<name>` on Windows and
`<QDir::tempPath()>/<name>` elsewhere (TMPDIR, else /tmp). Connecting and
closing without a byte is a question the holder answers with nothing: it acts
only on a command line (`decode_claim_command`). A short local pipe, so it is
fine on whichever thread asks.
"""
import os
import socket
import sys

from ._claim_name import build_claim_name

CONNECT_TIMEOUT_S = 0.3


def is_project_claimed(project_path: str) -> bool:
    """Whether a running window holds the claim on `project_path`."""
    path = resolve_pipe_path(build_claim_name(project_path))
    if sys.platform == "win32":
        return _windows_pipe_is_held(path)
    return _unix_socket_is_held(path)


def resolve_pipe_folder() -> str:
    """Where `QLocalServer.listen` puts every name: the pipe namespace, else the temp folder."""
    if sys.platform == "win32":
        return "\\\\.\\pipe"
    return os.environ.get("TMPDIR") or "/tmp"


def resolve_pipe_path(name: str) -> str:
    """The path a client connects to for the local server `name`, as Qt names it."""
    if sys.platform == "win32":
        return resolve_pipe_folder() + "\\" + name
    return os.path.join(resolve_pipe_folder(), name)


def _windows_pipe_is_held(pipe_path: str) -> bool:
    try:
        with open(pipe_path, "r+b", buffering=0):
            return True
    except FileNotFoundError:
        return False
    except OSError:
        # Held, just not open to this connection: another user's pipe (access denied) or every
        # instance mid-handshake (pipe busy, which the C runtime reports as a bare EINVAL).
        return True


def _unix_socket_is_held(socket_path: str) -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(CONNECT_TIMEOUT_S)
        try:
            client.connect(socket_path)
        except (FileNotFoundError, ConnectionRefusedError):
            return False  # nobody, or a socket file a crashed holder left behind
        except PermissionError:
            return True  # held by another user; this user must not write either
        except (TimeoutError, BlockingIOError):
            return True  # the holder's backlog is full; it is there
        return True
