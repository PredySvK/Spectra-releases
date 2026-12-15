"""
One open project, one window across processes (#546).

An open project holds a named local server derived from its path; a second
launch (double-click, File > Open) that finds the name taken sends the holder
`activate` to raise its window instead of opening the same project twice. The
OS drops the name with the process, so a crash leaves no stale lock. The name
comes from the project identity, so Z:\\p.nvhproject and
\\\\server\\share\\p.nvhproject are one claim (#1144).

The pipe carries versioned commands (io_modules/project_claim, mcp-gui-host
§1.360): the window is raised only on `activate` of its own version; a bare
connection -- the headless host asking "does a window hold X?" before every
Agent call -- an unknown command or another version change nothing. Only this
user may connect (`UserAccessOption`).

Short local pipe plus resolving the path of the project being opened --
reachable, since it is about to be read -- so it runs synchronously on the
GUI thread.
"""
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from io_modules.project_claim import (
    CLAIM_ACTIVATE,
    CLAIM_MAX_COMMAND_BYTES,
    build_claim_name,
    decode_claim_command,
    encode_claim_command,
    is_project_claimed,
)

CONNECT_TIMEOUT_MS = 300
COMMAND_TIMEOUT_MS = 1000  # a peer that sends no line by then is dropped


def activate_holder(project_path: str) -> bool:
    """
    Asks the process holding this project to raise its window; False if nobody holds it.
    On Windows the write completes only once the holder reads it, so call it
    from another process than the holder: from the holder's own, even on
    another thread (PySide6 keeps the GIL while waiting), the command is lost (#1189).
    """
    socket = QLocalSocket()
    socket.connectToServer(build_claim_name(project_path))
    if not socket.waitForConnected(CONNECT_TIMEOUT_MS):
        return False
    socket.write(encode_claim_command(CLAIM_ACTIVATE))
    socket.waitForBytesWritten(CONNECT_TIMEOUT_MS)
    socket.disconnectFromServer()
    return True


class ProjectClaim(QObject):
    """This process's claim on the project it has open (at most one)."""

    activation_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._server: QLocalServer | None = None
        self._name: str | None = None

    def owns(self, project_path: str) -> bool:
        return self._name is not None and self._name == build_claim_name(project_path)

    def hold(self, project_path: str | None) -> None:
        """Claims `project_path` (None = nothing open) and drops the previous claim."""
        name = build_claim_name(project_path) if project_path else None
        if name == self._name:
            return
        self.release()
        if name is None:
            return
        if is_project_claimed(project_path):
            return  # another window holds it. On Unix, listen() with an access option would
            # rename its socket over the live one instead of failing, so ask first.
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if server.listen(name):
            CommandListener(server).command_received.connect(self._on_command)
            self._server, self._name = server, name
        else:
            server.deleteLater()  # lost a race for the name; the other window keeps the project

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
        self._server = self._name = None

    def _on_command(self, command: str) -> None:
        if command == CLAIM_ACTIVATE:
            self.activation_requested.emit()


class CommandListener(QObject):
    """
    Reads one command line per connection to `server` in the claim pipe's
    format and emits `command_received` for a well-formed one of this version;
    a bare connection, another version or garbage is dropped, a peer that
    sends no line within COMMAND_TIMEOUT_MS too. The project claim and the
    running window's marker (gui.running_window) listen through it
    (mcp-gui-host §1.360 b.9). Lives and dies with `server`.
    """

    command_received = Signal(str)

    def __init__(self, server: QLocalServer):
        super().__init__(server)
        self._server = server
        server.newConnection.connect(self._on_connection)

    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            socket.disconnected.connect(socket.deleteLater)
            socket.readyRead.connect(lambda s=socket: self._read_command(s))
            QTimer.singleShot(COMMAND_TIMEOUT_MS, socket, socket.abort)
            self._read_command(socket)  # bytes may have arrived with the connection

    def _read_command(self, socket: QLocalSocket) -> None:
        if socket.canReadLine():
            command = decode_claim_command(bytes(socket.readLine().data()))
            socket.readyRead.disconnect()  # one command per connection
            socket.abort()
            if command is not None:
                self.command_received.emit(command)
        elif socket.bytesAvailable() > CLAIM_MAX_COMMAND_BYTES:
            socket.abort()  # no line in sight: not one of ours
