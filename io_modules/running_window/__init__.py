"""
The "Spectra is running" marker as a wire format: every running Spectra
window, Untitled included, announces itself and takes a short command
(mcp-project §1.358 b.6, mcp-gui-host §1.360 b.9).

Each window listens on a local pipe of its own, named by `build_window_name`
(`spectra-window-<pid>-<random>`), and reads at most one command line per
connection in the claim pipe's format (`io_modules.project_claim`), so a bare
connection, an unknown command or another version change nothing.
`find_running_windows` lists the names of the windows of this machine that
answer; `send_window_command` sends one command to each of them and returns
how many it found -- the headless host tells every window to reload the
Current DSP parameters (`WINDOW_RELOAD_DSP_PARAMETERS`) after the Agent
changed them. Sending never waits for a window: each command goes from a
daemon thread of its own, so a window busy on its GUI thread reads it later.
`run_spectra_window` starts a new window on a project (`build_window_command`:
Spectra.exe beside spectra-mcp.exe, from the sources main.py) for
open_project(show_in_spectra) (mcp-gui-host §1.360 b.7).

What does not belong here: the window's side of the pipe
(gui/running_window), what a window does on a command, or the project claim.
"""

from ._window_pipe import (
    WINDOW_NAME_PREFIX,
    WINDOW_RELOAD_DSP_PARAMETERS,
    build_window_name,
    find_running_windows,
    send_window_command,
)
from ._window_process import build_window_command, run_spectra_window

__all__ = [
    "WINDOW_NAME_PREFIX",
    "WINDOW_RELOAD_DSP_PARAMETERS",
    "build_window_command",
    "build_window_name",
    "find_running_windows",
    "run_spectra_window",
    "send_window_command",
]
