# =====================================================================
# FILE: spectra_mcp.py
# =====================================================================
"""
Spectra's MCP server: an Agent in a Client (Claude Code, Codex, Cursor,
Claude desktop) opens and reads Spectra projects through it (mcp-server
§1.350, §1.351, mcp-gui-host §1.361). Packaged as spectra-mcp.exe beside
Spectra.exe (packaging/spectra.spec); from the sources a Client registers
`python spectra_mcp.py`. How to register it is in the Help "AI agents (MCP)".

Like main.py this module only assembles: the tool list and the SDK binding,
the threads, and on the first tool call the headless host. The main thread
owns the work -- the host and Qt for export's PNGs -- and runs it through an
`AgentLoop` (orchestration/agent_loop/): the tool calls one at a time, what
the background job runner posts back and the host's timers; the SDK's event
loop runs on a side thread and stays free for ping and cancellation (§1.351
b.4). A computation runs on the job runner's thread, so `job` is answered
while it runs (§1.359).

Nothing of Spectra's floors but `view_models.agent_tools`, the binding, the
server log and the light `orchestration.agent_loop` is imported before the
first tool call, so initialize and tools/list answer fast (§1.361 b.3); Qt
itself starts only at the first PNG (`_OffscreenPng`), off screen, so a server
that draws none never loads it. Stdout carries only the protocol (b.2); what
happens goes to this start's server log (b.7), never to stderr.
"""

import functools
import os
import sys
import threading
import traceback
from typing import TYPE_CHECKING, Protocol

from core.app_metadata import APP_VERSION
from io_modules.mcp_binding import (
    ToolConfirmation,
    ToolSubmit,
    build_mcp_server,
    serve_stdio,
)
from io_modules.server_log import open_server_log
from orchestration.agent_loop import AgentLoop
from view_models.agent_tools import (
    CONFIRM_ARGUMENT,
    SERVER_INSTRUCTIONS,
    SERVER_NAME,
    build_call_entry,
    build_declined,
    build_internal_error,
    build_tool_list,
    resolve_confirmation,
)

if TYPE_CHECKING:
    from orchestration.agent_tools import AgentToolCore


class ServerLogLines(Protocol):
    """What the server needs of its log: `ServerLog`, or a list in a test."""

    path: str

    def write(self, line: str) -> None: ...


def build_server(submit: ToolSubmit, log: ServerLogLines):
    """
    The MCP server of the Agent tools, handing every call to `submit` and
    naming its Client in `log`; a deletion or a replacement is asked through
    Elicitation where the Client has it (mcp-project §1.355 b.4).
    """
    return build_mcp_server(SERVER_NAME, SERVER_INSTRUCTIONS, build_tool_list(), submit,
                            functools.partial(_answer_unexpected, log),
                            on_client=lambda client: log.write(f"Client: {client}"),
                            confirmation=ToolConfirmation(resolve_confirmation, CONFIRM_ARGUMENT,
                                                          functools.partial(_answer_declined, log)),
                            version=APP_VERSION)


def _answer_declined(log: ServerLogLines, name: str, arguments):
    """The user said no in the Client's question: nothing ran, the log has its line."""
    result = build_declined(name, arguments)
    log.write(build_call_entry(name, arguments, result, False, 0.0))
    return result


def _answer_unexpected(log: ServerLogLines, error: Exception, during: str):
    """An exception outside the tool core: an `internal` error, its traceback in the log."""
    result, entry = build_internal_error(error, log_path=log.path, during=during)
    log.write(entry)
    return result


class _OffscreenPng:
    """
    The headless host's PNG renderer (mcp-tools §1.353 b.6): the app's own
    graph drawing off screen. The first PNG starts the `QApplication` on
    the calling thread -- the owning thread, the main thread here -- on the
    `offscreen` platform; every PNG is drawn in the Theme and Graph theme
    the Settings store holds then.
    """

    def __init__(self, settings_store):
        self._store = settings_store
        self._app = None

    def render_graph(self, content, prefs, *, width: int, height: int, look=None) -> bytes:
        render = self._start()
        return render.render_graph_png(content, prefs, width=width, height=height, look=look)

    def _start(self):
        if self._app is None:
            os.environ["QT_QPA_PLATFORM"] = "offscreen"
            if sys.platform == "win32":
                # Offscreen Qt looks for fonts only in QT_QPA_FONTDIR; without it every label is a box.
                os.environ.setdefault(
                    "QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
            from PySide6.QtWidgets import QApplication

            self._app = QApplication.instance() or QApplication([sys.argv[0]])
        from gui import appearance
        from gui.workspace import graph_render

        appearance.set_appearance(self._store.value("theme"), self._store.value("graph_theme"))
        return graph_render


def _start_host(log: ServerLogLines, loop: AgentLoop) -> "AgentToolCore":
    """
    The headless host and its tool core, on the first tool call: the one
    deferred import of Spectra's floors (§1.361 b.3).
    """
    from gui.settings_storage import build_dsp_parameters
    from orchestration.agent_tools import AgentToolCore, HeadlessHost
    from orchestration.jobs import BackgroundJobRunner

    parameters = build_dsp_parameters(log=log.write)
    # Computations on a background thread, so the owning thread answers
    # job(status | wait | cancel) while one runs (§1.359 b.8).
    host = HeadlessHost(parameters, log=log.write, log_path=log.path, after=loop.after,
                        job_runner=BackgroundJobRunner(loop.post),
                        png_renderer=_OffscreenPng(parameters.settings_store))
    # The tools' registers of jobs and confirm tokens, for as long as the host lives.
    return AgentToolCore(host)


def main() -> int:
    log = open_server_log()
    log.write(f"Spectra {APP_VERSION} MCP server started, PID {os.getpid()}, "
              f"Python {sys.version.split()[0]}")
    # The owning thread runs the tool calls, what the job runner posts back
    # and the clock's callbacks, in order; the host starts on the first call.
    loop = AgentLoop(functools.partial(_start_host, log), log.write, log.path)
    server = build_server(loop.submit, log)

    def serve() -> None:
        try:
            serve_stdio(server)
        except Exception:                   # noqa: BLE001 -- the owning thread must still end
            log.write("The MCP connection failed:\n" + traceback.format_exc().rstrip())
        finally:
            loop.post(None)

    # A daemon: a Client that is killed leaves no thread behind to wait on.
    threading.Thread(target=serve, name="mcp-event-loop", daemon=True).start()

    try:
        loop.run()
    finally:
        log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
