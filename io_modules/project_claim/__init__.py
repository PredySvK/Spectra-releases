"""
The project claim pipe as a wire format, and the window-free question "does a window hold project X?" (#546, #1166).

An open project's window listens on a local pipe named after the project
identity (`build_claim_name`, #1144). Whoever connects writes at most one short
line, a command with the protocol version (`encode_claim_command`); the holder
reads it back with `decode_claim_command` and acts only on a command it knows,
so a bare connection, an unknown command or another version changes nothing
(mcp-gui-host §1.360 b.8, b.9). `is_project_claimed` asks whether anyone holds
the pipe without Qt, a window or an `AppContext`, so the headless host can ask
before every call over a project; it connects and closes without writing.
`resolve_pipe_path` is where a client finds a local server of a given name
(Qt's naming), `resolve_pipe_folder` the folder every such name lies in.

What does not belong here: the window's side of the pipe (gui/project_claim),
which call goes where (the router in orchestration/agent_tools).
"""

from ._claim_name import build_claim_name
from ._command import (
    CLAIM_ACTIVATE,
    CLAIM_MAX_COMMAND_BYTES,
    CLAIM_PROTOCOL_VERSION,
    decode_claim_command,
    encode_claim_command,
)
from ._probe import is_project_claimed, resolve_pipe_folder, resolve_pipe_path

__all__ = [
    "CLAIM_ACTIVATE",
    "CLAIM_MAX_COMMAND_BYTES",
    "CLAIM_PROTOCOL_VERSION",
    "build_claim_name",
    "decode_claim_command",
    "encode_claim_command",
    "is_project_claimed",
    "resolve_pipe_folder",
    "resolve_pipe_path",
]
