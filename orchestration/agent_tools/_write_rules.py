"""
The write rules every call over the open project goes through (mcp-project
§1.355, mcp-gui-host §1.360 b.5): before the call the host says who holds
the project and re-reads it when it changed on disk; a read beside a window
that holds it gets a note, a write is refused; after a write the host keeps
it, and every write leaves its line in the server log.
"""

from typing import Any, Callable, Dict

from view_models.agent_tools import (
    WINDOW_HOLDS_WARNING,
    build_unsaved_write_error,
    build_window_holds_refusal,
    build_write_entry,
)

from ._agent_host import AgentHost, ProjectAccess, WriteKeeping
from ._project_opening import check_opening
from ._tool_call import ToolCall, ToolError
from ._tool_path import resolve_project

ToolRun = Callable[[ToolCall, AgentHost, Dict[str, Any]], None]


def run_over_project(call: ToolCall, host: AgentHost, tool: str, arguments: Dict[str, Any],
                     run: ToolRun, *, writes: bool) -> None:
    """
    Runs the tool `run` over the project `arguments["project"]` names, once
    the host has prepared the call: a project that is not the open one is
    `no_project` before anything is asked, one that changed on disk is read
    again, and one a Spectra window holds is read with a note and not written.
    """
    written = arguments["project"]
    resolve_project(host, written)

    def ready(access: ProjectAccess) -> None:
        if access.reopened is not None:
            check_opening(written, access.reopened)
        if access.window_holds:
            if writes:
                raise ToolError(build_window_holds_refusal(tool, written))
            call.warn(WINDOW_HOLDS_WARNING)
        run(call, host, arguments)

    host.prepare_project_call(call.guarded(ready))


def run_write(call: ToolCall, host: AgentHost, tool: str, written: str, done: str,
              answer: Callable[[], None]) -> None:
    """
    Keeps a write `tool` just made to the open project in memory -- `done`
    says what, in the log's and the error's words -- and calls `answer` once
    the host kept it. A write the host could not keep is the `failed` error
    of mcp-tools §1.354 b.9.
    """
    path = host.session.path or written

    def kept(keeping: WriteKeeping) -> None:
        call.log(build_write_entry(tool, done, path, keeping.unsaved))
        if keeping.unsaved is not None:
            reverted = keeping.reopened is not None and keeping.reopened.opened
            raise ToolError(build_unsaved_write_error(written, done, keeping.unsaved, reverted))
        answer()

    host.keep_write(call.guarded(kept))
