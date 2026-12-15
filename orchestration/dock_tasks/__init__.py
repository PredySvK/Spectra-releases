"""
The tab level of the Job owner tree (background-work §1.412, ADR §1.84):
background work for one open tab, and the tab's own bookkeeping of it.

Each open tab is a Job owner under the project as opened (`open_tab`,
`close_tab`): closing the tab or replacing the project ends it, its work
stops and nothing of it lands -- not in a tab that opens later with the same
id either. A purpose is a kind of the tab's work that either replaces the
older task of the same purpose on the same tab (an Evaluation table, the
Shown spectrogram read) or adds to it (curves, Tab cache writes, result-set
loads). Curve tasks never replace each other as tasks, since one task serves
several channels; instead a newer compute of the same *channel* supersedes
the older one's result for that channel, and different channels never touch
each other (#1058). A result-set load is a request of its own below the tab
(`open_request`), so a newer load of the same set is told from an older one (AS09).

A tab is settled once every curve task and result-set read it was
given has landed or been cancelled -- a curve task whose every channel a newer one computes
does not count; the one `DockSettled` report says so, and whether any of
that work failed meanwhile, if only in part (#1057). Auto Refresh and the
Benchmark read only that report.

What does not belong here: the threads and the queue (gui/jobs/, behind the
Job owner), what a task reads or computes (live_compute and friends),
and drawing the result (gui/).
"""

from orchestration.dock_tasks._dock_tasks import (
    PURPOSE_CURVES,
    PURPOSE_EVALUATION,
    PURPOSE_RESULT_SETS,
    PURPOSE_SHOWN_SPECTROGRAM,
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
    "PURPOSE_SHOWN_SPECTROGRAM",
    "PURPOSE_TAB_CACHE",
]
