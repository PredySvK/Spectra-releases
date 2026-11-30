"""
Background work for one open dock, and the one rule for whether its result
is still wanted when it lands.

A dock task is keyed by the dock *and* what it is for: a newer task with the
same purpose on the same dock supersedes the older one (an Evaluation table),
a task with another purpose does not -- an Evaluation recompute leaves a
Refresh in flight alone. Curve tasks and result-set loads never supersede each other
as tasks, since one task serves several channels; instead a newer compute of
the same *channel* supersedes the older one's result for that channel, and
different channels never touch each other (#1058). A result for a dock that
has since closed is dropped, and closing a dock stops all of its work.

A dock is settled once every curve task and result-set read it was
given has landed or been cancelled -- a curve task whose every channel a newer one computes
does not count; the one `DockSettled` report says so, and whether any of
that work failed meanwhile, if only in part (#1057). Auto Refresh and the
Benchmark read only that report.

What does not belong here: the threads and the queue (gui/jobs/, behind the
`JobRunner` port), what a task reads or computes (live_compute and friends),
and drawing the result (gui/).
"""

from orchestration.dock_tasks._dock_tasks import (
    PURPOSE_CURVES,
    PURPOSE_EVALUATION,
    PURPOSE_RESULT_SETS,
    PURPOSE_TAB_CACHE,
    DockSettled,
    DockTaskPurpose,
    DockTasks,
)

__all__ = [
    "DockSettled",
    "DockTaskPurpose",
    "DockTasks",
    "PURPOSE_CURVES",
    "PURPOSE_EVALUATION",
    "PURPOSE_RESULT_SETS",
    "PURPOSE_TAB_CACHE",
]
