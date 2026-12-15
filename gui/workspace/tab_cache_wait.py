"""
The wait for the Tab cache writes still in flight, before the application
closes and before Save As lists the files to copy: the
window stays painted but takes no input, as for a Save (§1.137).

`Workspace.finish_tab_cache_writes` is the one caller; it hands in its Tab
cache's question and its job runner's `job_finished`.
"""

from typing import Callable, Optional

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication


def wait_for_tab_cache_writes(writing: Callable[[], bool], job_finished, *,
                              show_note: Optional[Callable[[Optional[str]], None]] = None,
                              timeout_ms: int = 60000) -> bool:
    """
    Waits, keeping the window painted but taking no input, until `writing()`
    says no Tab cache write is in flight any more -- closing the application
    calls this before it cancels the job queue, or a result the user just
    waited for would compute again on the next open, and Save As before it
    lists the files to copy. `job_finished` is the job runner's signal: every
    write is a job of its own. `show_note(text)` puts a line on the status
    strip for the wait and `show_note(None)` takes it down. Returns False when
    `timeout_ms` ran out first.
    """
    if not writing():
        return True
    if show_note is not None:
        show_note("Saving tab cache before closing…")
    loop = QEventLoop()

    def landed(_job_id) -> None:
        if not writing():
            loop.quit()

    # Every write is a job of its own: each finished job is the moment
    # to look again. Nothing runs between the check above and exec(),
    # so the last write cannot finish unseen.
    job_finished.connect(landed)
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    deadline.start(timeout_ms)
    # The window is blocked as for a Save (§1.137): no click or key lands
    # in the nested loop, so nothing can open another project meanwhile
    # (NEW-3); the wait cursor says why.
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
    finally:
        QApplication.restoreOverrideCursor()
    deadline.stop()
    job_finished.disconnect(landed)
    if show_note is not None:
        show_note(None)
    return not writing()
