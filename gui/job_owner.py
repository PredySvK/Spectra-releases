"""
The window's side of the Job owner: its `DialogPort` (background-work §1.412 b.9).

`QtDialogPort` tells the Job owner whether a modal dialog is open and calls
back once none is, so an action deferred by Wait and a question a job's
callback asks never run inside another dialog's loop. `hold()` blocks the
same way for a wait that is not a dialog (Save As waiting for the Tab cache).

`end_when_destroyed` ends a dialog's Job owner with the dialog itself: `done()`
ends it on every close the user makes, this on a deletion that skips it (#1294).

A progress dialog of work that a project swap simply stops -- the Data Pool
read -- is marked with `mark_stoppable_progress` and does not count: its own
questions must not wait for it, and stopping it costs nothing.
"""
from contextlib import contextmanager
from typing import Callable, Iterator, List

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication, QWidget

# How often a waiter looks again while a dialog is open; only runs while someone waits.
_POLL_MS = 100
_STOPPABLE = "spectra_stoppable_progress"


def end_when_destroyed(dialog: QObject, end: Callable[[], None]) -> None:
    """
    Calls `end` -- the end of the dialog's Job owner -- once `dialog` is
    destroyed, whether or not its `done()` ran. `end` must not hold the
    dialog: by then its C++ object is gone. A second end is a no-op.
    """
    dialog.destroyed.connect(lambda *_args: end())


def mark_stoppable_progress(dialog: QWidget) -> None:
    """Marks a progress dialog that does not hold back questions or deferred actions."""
    dialog.setProperty(_STOPPABLE, True)


class QtDialogPort(QObject):
    """The `DialogPort` of the window: Qt's modal widgets, plus `hold()`."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._waiting: List[Callable[[], None]] = []
        self._holds = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._release)

    def is_open(self) -> bool:
        """A visible modal widget that is not stoppable progress, or a `hold()`."""
        if self._holds:
            return True
        application = QApplication.instance()
        if application is None:
            return False
        return any(widget.isVisible() and widget.isModal() and not widget.property(_STOPPABLE)
                   for widget in application.topLevelWidgets())

    def when_closed(self, callback: Callable[[], None]) -> None:
        """Calls `callback` from a timer -- a fresh turn -- once nothing is open."""
        self._waiting.append(callback)
        if not self._timer.isActive():
            self._timer.start(_POLL_MS if self.is_open() else 0)

    @contextmanager
    def hold(self) -> Iterator[None]:
        """Counts as an open dialog while the block runs: a blocking wait that is not one."""
        self._holds += 1
        try:
            yield
        finally:
            self._holds -= 1

    def _release(self) -> None:
        if self.is_open():
            self._timer.start(_POLL_MS)
            return
        waiting, self._waiting = self._waiting, []
        try:
            while waiting:
                waiting.pop(0)()
        finally:
            # One that raised does not drop the ones after it.
            if waiting:
                self._waiting[:0] = waiting
                self._timer.start(0)
