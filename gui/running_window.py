"""
The "Spectra is running" marker of this window (mcp-project §1.358 b.6,
mcp-gui-host §1.360 b.9).

Every window, Untitled included, listens on a local pipe of its own
(`io_modules.running_window.build_window_name`) for as long as it lives and
reads one command per connection in the claim pipe's format
(`gui.project_claim.CommandListener`). `reload_dsp_parameters` -- sent by the
headless host after the Agent changed the Current DSP parameters -- emits
`dsp_parameters_reload_requested`; anything else changes nothing. Only this
user may connect (`UserAccessOption`).

A short local pipe, so it runs on the GUI thread.
"""
from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer

from gui.project_claim import CommandListener
from io_modules.running_window import WINDOW_RELOAD_DSP_PARAMETERS, build_window_name


class RunningWindow(QObject):
    """This window's marker; `start` announces it, `stop` (or the parent's end) drops it."""

    dsp_parameters_reload_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._server: QLocalServer | None = None

    @property
    def name(self) -> str | None:
        """The pipe this window listens on; None while it does not."""
        return self._server.serverName() if self._server is not None else None

    def start(self) -> bool:
        """Announces this window; False when the pipe could not be opened (no marker, no reload)."""
        if self._server is not None:
            return True
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not server.listen(build_window_name()):
            server.deleteLater()
            return False
        CommandListener(server).command_received.connect(self._on_command)
        self._server = server
        return True

    def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
        self._server = None

    def _on_command(self, command: str) -> None:
        if command == WINDOW_RELOAD_DSP_PARAMETERS:
            self.dsp_parameters_reload_requested.emit()
