"""
The one port through which orchestration hands work to a background queue.

This floor decides *what* runs and in what order; the threads are the runners'. The
`JobRunner` protocol is the whole of what a use case may ask of a queue, and
`JobLifecycle` shares transitions and callback handling between the adapters.
`run_job_step` is the one execution of a single step both runners share.
`SynchronousJobRunner` is the implementation that satisfies it without Qt and
without threads, for tests; `BackgroundJobRunner` runs the steps on one
background thread and the callbacks on the owning thread, for the headless
MCP host (mcp-server §1.359 b.8) -- the one runner outside gui/ that owns a
thread.

What does not belong here: the Qt queue, its thread pools and its Qt
signals (gui/jobs/), and the vocabulary of a job -- `CancelToken`,
`JobRecord`, `JobState`, `JobCancelled`, `job_step` -- which is data and lives
in core/jobs.py.
"""

from orchestration.jobs._background_job_runner import BackgroundJobRunner, Post
from orchestration.jobs._job_lifecycle import JobLifecycle
from orchestration.jobs._job_runner import JobRunner, SynchronousJobRunner
from orchestration.jobs._job_step import StepOutcome, StepOutcomeKind, run_job_step

__all__ = [
    "BackgroundJobRunner",
    "JobLifecycle",
    "JobRunner",
    "Post",
    "StepOutcome",
    "StepOutcomeKind",
    "SynchronousJobRunner",
    "run_job_step",
]
