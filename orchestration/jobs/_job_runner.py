# =====================================================================
# FILE: orchestration/jobs/_job_runner.py
# =====================================================================
"""
The port an orchestration use case submits background work through, and the
one implementation that needs no threads.

`JobRunner` is deliberately narrower than `QtJobRunner`: it is the part of the
queue an orchestration use case is allowed to reach for, not the whole queue.
`SynchronousJobRunner` runs the same submissions on the calling thread, which
is what lets a use case be tested -- and later driven from a CLI -- without a
QApplication.

All internal documentation strings and variable labels are standardly written
in English.
"""

from typing import Callable, List, Optional, Protocol, runtime_checkable

from core.jobs import JobRecord, JobState
from orchestration.jobs._job_lifecycle import JobLifecycle
from orchestration.jobs._job_step import StepOutcomeKind, run_job_step


@runtime_checkable
class JobRunner(Protocol):
    """
    "Run these steps in the background and tell me about each one."

    Structural on purpose (a Protocol, not an ABC): `QtJobRunner` is a QObject,
    and a class inheriting both a Shiboken metaclass and ABCMeta cannot be
    built (§1.70). QtJobRunner satisfies the protocol by keeping its signature.

    The contract both implementations honour:

    1. `on_step(payload, index)`, `on_error(message, index)` and
       `on_done(record)` run on the thread that called `submit`, and never
       concurrently. For QtJobRunner that is the GUI thread; for the
       synchronous runner it is whoever called.
    2. **`on_done` may arrive before `submit` returns** -- always for the
       synchronous runner, and for QtJobRunner whenever `steps` is empty.
       So a use case has to have the whole run state (its state dict, the
       identity of the run) ready *before* it calls `submit`, and `submit`
       has to be the last statement that touches that state.
    3. With `max_parallel > 1` steps may report out of order. Use `index`,
       never arrival order, to decide which step a payload belongs to.
    4. An exception raised *by* a result, error or completion callback does
       not interrupt the job. It is appended to `record.errors` and the queue drains. (Raising instead was
       rejected: a use case is written against both implementations, and a
       test on the synchronous runner would then be exercising behaviour the
       application does not have.)
    5. A step raising `JobCancelled` counts as cancelled, not as a failure --
       it adds nothing to `record.errors`. Terminal states are `DONE`,
       `FAILED`, `CANCELLED`, `SUPERSEDED` and `INTERRUPTED`.
    6. Step bodies receive data only (§1.54): no Qt objects, no widgets, no
       AppContext. They may take a `CancelToken` and a `progress_fn` under the
       keyword names given to `submit`.

    7. `cancel(job_id)` stops the job `submit` returned that id for: nothing
       further of it starts, and it ends CANCELLED once no step is in flight.
       A human pressing Cancel does it from gui/; an Agent's `job cancel`
       does it from orchestration/ (mcp-server §1.359 b.8). `record(job_id)`
       is the job's live `JobRecord` -- what its progress reads.
    8. The runner holds no slots: whether a newer job replaces an older one
       is its Job owner's to decide (background-work §1.412), which stops the
       older one through `cancel(job_id, state=SUPERSEDED)`.
    9. `on_submitted(job_id)` runs once, before any step or `on_done` of the
       job: whoever submits knows the id before the synchronous runner has
       run anything, so a step that starts a newer run can stop this one.
    """

    def submit(self, label: str, steps: List[tuple], *,
               lane: str = "batch",
               max_parallel: Optional[int] = None, quiet: bool = False,
               cancel_token_keyword: Optional[str] = None,
               progress_keyword: Optional[str] = None,
               step_sizes: Optional[List[int]] = None,
               delay_ms: int = 0,
               on_step: Optional[Callable[[object, int], None]] = None,
               on_error: Optional[Callable[[str, int], None]] = None,
               on_done: Optional[Callable[[JobRecord], None]] = None,
               on_submitted: Optional[Callable[[int], None]] = None) -> int:
        """
        Queues `steps` -- (step_label, fn, args, kwargs) 4-tuples, built with
        `job_step()` -- under one visible job and returns its id.

        `lane`, `quiet` and `max_parallel` are hints about the work, not about
        the GUI: an ingest wants one folder at a time and no status-bar noise,
        a batch wants the batch lane. An implementation without threads may
        ignore all three without changing the result.

        `delay_ms` holds the job back that long before its first step starts,
        so a burst of runs of one replacing kind (a user typing) runs only the
        last one: its Job owner cancels the waiting one and the pause starts
        again. It changes when the result lands, never what
        it is, so an implementation without threads may ignore it too.

        `step_sizes` makes the job count units instead of steps: step `i` is
        worth `step_sizes[i]` (its channels), and its `progress_fn(done, total)`
        reports how many of them are done. `record.total` is then the sum.
        """
        ...

    def cancel(self, job_id: int, state: JobState = JobState.CANCELLED) -> None:
        """
        Stops the job `job_id`; it ends `state` (contract 7) -- CANCELLED, or
        SUPERSEDED / INTERRUPTED when a use case says why it stopped its own.
        """
        ...

    def record(self, job_id: int) -> Optional[JobRecord]:
        """The `JobRecord` of the job `job_id`, live or finished; None for an unknown id."""
        ...


class SynchronousJobRunner:
    """
    Runs every step in order on the calling thread, with no Qt and no threads.

    It fills `JobRecord` the way QtJobRunner does -- `done`, `sub_done` /
    `sub_total` from `progress_fn`, `errors`, `state` -- but leaves
    `started_at` and `finished_at` at None: a test that ran through here would
    otherwise depend on a clock, and nothing it is used for measures duration.

    A test can simulate the user pressing Cancel halfway through a batch by
    calling `cancel(job_id)` from `on_step`. Beyond the port it offers
    `callback_errors`, so a test can assert that none of its callbacks blew up --
    under the port's contract those are only swallowed into `record.errors`,
    among the failures of the work itself.
    """

    def __init__(self):
        self._next_id = 0
        self._records = {}     # job_id -> JobRecord (live and finished)
        self._live = {}        # job_id -> JobLifecycle
        self.callback_errors: List[str] = []

    # ---- the port -----------------------------------------------------

    def submit(self, label: str, steps: List[tuple], *,
               lane: str = "batch",
               max_parallel: Optional[int] = None, quiet: bool = False,
               cancel_token_keyword: Optional[str] = None,
               progress_keyword: Optional[str] = None,
               step_sizes: Optional[List[int]] = None, delay_ms: int = 0,
               on_step=None, on_error=None, on_done=None, on_submitted=None) -> int:
        # `delay_ms` is ignored: the job runs now, as if the pause had passed.
        self._next_id += 1
        job_id = self._next_id
        record = JobRecord(job_id=job_id, label=label, total=len(steps),
                           lane=lane, quiet=quiet)
        job = JobLifecycle(record, on_step=on_step, on_error=on_error,
                           on_done=on_done, callback_errors=self.callback_errors,
                           step_sizes=step_sizes)
        self._records[job_id] = record
        self._live[job_id] = job
        if on_submitted is not None:
            on_submitted(job_id)

        # An empty job is finished the moment it is submitted, like QtJobRunner:
        # "nothing matched the selection" is a real outcome and the caller gets
        # its on_done rather than a job sitting at 0/0.
        if not steps:
            self._finish(job, JobState.DONE)
            return job_id

        record.state = JobState.RUNNING
        for index, step in enumerate(steps):
            if job.cancel_token.is_cancelled:
                break
            self._run_step(job, index, step, cancel_token_keyword,
                           progress_keyword)

        state = (job.stopped_state if job.cancel_token.is_cancelled
                 else JobState.DONE)
        self._finish(job, state)
        return job_id

    def cancel(self, job_id: int, state: JobState = JobState.CANCELLED) -> None:
        """
        Abandons a job, ending it `state`: no further step is started. Called re-entrantly from a
        callback -- the only moment a job of this runner is live -- it ends the
        job there and then, exactly as QtJobRunner does when nothing is in
        flight, and `submit` then leaves the loop with nothing left to do.
        """
        job = self._live.get(job_id)
        if job is None:
            return
        job.cancel(stopped_as=state)
        if job.in_flight == 0:
            self._finish(job, job.stopped_state)

    def record(self, job_id: int) -> Optional[JobRecord]:
        return self._records.get(job_id)

    # ---- internals ----------------------------------------------------

    def _run_step(self, job: JobLifecycle, index: int, step: tuple,
                  cancel_token_keyword, progress_keyword) -> None:
        step_label, fn, args, kwargs = step

        def start():
            job.start_step(step_label)
            job.in_flight = 1

        outcome = run_job_step(
            step_label, fn, args, kwargs, job.cancel_token,
            token_keyword=cancel_token_keyword,
            progress_keyword=progress_keyword,
            report_progress=lambda done, total: job.report_progress(
                index, done, total),
            on_start=start)

        job.release_step(index)
        if outcome.kind is StepOutcomeKind.CANCELLED:
            return
        if outcome.kind is StepOutcomeKind.FAILED:
            job.deliver_error(outcome.message, index)
        else:
            job.deliver_result(outcome.payload, index)

    def _finish(self, job: JobLifecycle, state: JobState) -> None:
        if not job.finish(state):
            return
        self._live.pop(job.record.job_id, None)
        job.notify_done()
