"""
open_project(show_in_spectra): the host starts a Spectra window on the open
project, and the call answers only once that window holds the project's
claim, so the next call reliably goes the window's way -- in v1, reads only
(mcp-gui-host §1.360 b.1, b.7). No window within SHOW_WAIT_S is `refused`.
Nothing here blocks: the claim is looked at on the host's clock.
"""

from typing import Any, Dict

from view_models.agent_tools import build_shown_in_spectra, build_window_not_shown, build_window_not_started

from ._agent_host import AgentHost, window_holds_open_project
from ._tool_call import ToolCall, ToolError

# How long a window has to take the project (b.7: "about 30 s"), and how often it is looked at.
SHOW_WAIT_S = 30.0
SHOW_LOOK_EVERY_S = 0.5


def run_show_in_spectra(call: ToolCall, host: AgentHost, opened: Dict[str, Any]) -> None:
    """
    Starts a Spectra window on the open project and answers `call` with
    `opened` -- open_project's answer -- once the window holds the project.
    """
    written = opened["project"]
    path = host.session.path
    if path is None:
        raise ValueError("no project is open")
    try:
        host.windows.start(path)
    except OSError as error:
        raise ToolError(build_window_not_started(written, error)) from error
    call.log(f"show_in_spectra: started Spectra on {path}")
    looks = int(SHOW_WAIT_S / SHOW_LOOK_EVERY_S)

    def look(left: int) -> None:
        # Another open_project meanwhile: the window is looked for on this project only.
        if host.session.path == path and window_holds_open_project(host):
            call.succeed(build_shown_in_spectra(opened))
            return
        if left <= 0:
            call.fail(build_window_not_shown(written, SHOW_WAIT_S))
            return
        host.after(SHOW_LOOK_EVERY_S, call.guarded(lambda: look(left - 1)))

    look(looks)
