"""
The Job owner: what a piece of background work belongs to and ends with, and
the one way to the job runner (background-work §1.412).

Levels nest application > project as opened > tab or window > request; ending
an owner ends every owner below it. Work runs through an owner with a
`WorkKind`, which says once whether it replaces older work of the same kind
on the same owner or adds to it, and whether it is results the user asked
for and has not got written yet. When an owner ends its jobs are cancelled,
and one place at delivery drops every callback of a job whose owner has
ended. The owner keeps why it ended, for whoever waits on it (an Agent job
answers `cancelled` with it).

Bookkeeping only: it runs on the thread that owns the runner (the GUI thread
in the window), and the work itself stays on the runner's threads.

`ProjectJobOwner` holds the owner of the project as opened for what outlives
one project (the Data Pool handler, the Explorer, the recent lists): a
project swap ends it and opens the next one.

Questions a job's callback asks and actions deferred by Wait go through
`when_no_dialog`: the window's `DialogPort` says whether a modal dialog is
open, so nothing runs or asks under one. `is_delivering` says whether the
calling thread is inside a delivered callback -- the test suite fails a
dialog opened there.

What does not belong here: the queue and its threads (orchestration/jobs/,
gui/jobs/), what the work computes, and asking the user before an end.
"""

from orchestration.job_owner._job_owner import (
    DIALOG_CLOSED, NO_DIALOGS, REQUEST_FINISHED, DialogPort, JobOwner, JobOwnerLevel, WorkKind, is_delivering,
)
from orchestration.job_owner._project_job_owner import ProjectJobOwner

__all__ = ["DIALOG_CLOSED", "NO_DIALOGS", "DialogPort", "JobOwner", "JobOwnerLevel", "ProjectJobOwner", "REQUEST_FINISHED", "WorkKind", "is_delivering"]
