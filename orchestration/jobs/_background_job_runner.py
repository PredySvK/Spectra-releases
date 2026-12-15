"""
The headless host's job runner: the steps run on one background thread, the
bookkeeping and every callback on the thread that submitted (mcp-server
§1.359 b.8) -- the owning thread, which `SynchronousJobRunner` would block.

It keeps the `JobRunner` contract the way QtJobRunner does, without Qt: the
owning thread hands one step at a time to the worker and learns how it ended
through `post`, which must run the given callable on the owning thread, in
the order posted. A step in flight is let finish; a cancelled job ends once
it is back (its result dropped), or at once when none is in flight.
"""

import queue
import threading
from typing import Callable, Dict, List, Optional

from core.jobs import JobRecord, JobState
from orchestration.jobs._job_lifecycle import JobLifecycle
from orchestration.jobs._job_step import StepOutcome, StepOutcomeKind, run_job_step

# post(fn): runs `fn` on the owning thread, in the order posted, from any thread.
Post = Callable[[Callable[[], None]], None]


class _Job:
    """One submitted job: its lifecycle, its steps and how they are called."""

    def __init__(self, lifecycle: JobLifecycle, steps: List[tuple], token_keyword: Optional[str],
                 progress_keyword: Optional[str]):
        self.lifecycle = lifecycle
        self.steps = steps
        self.token_keyword = token_keyword
        self.progress_keyword = progress_keyword
        self.next_index = 0


class BackgroundJobRunner:
    """
    A `JobRunner` whose steps run on one daemon thread, one job after the
    other in the order submitted: a later job waits QUEUED, as the window's
    batch lane does. `max_parallel`, `lane`, `quiet` and `delay_ms` change
    nothing here. The thread starts with the first step and dies with the
    process: a job still running then ends with it, unsaved (§1.356 b.6).

    `record(job_id)` and `cancel(job_id)` are the port's; `callback_errors`
    lists what a callback raised, as `SynchronousJobRunner`'s does.
    """

    def __init__(self, post: Post):
        self._post = post
        self._next_id = 0
        self._records: Dict[int, JobRecord] = {}
        self._live: Dict[int, _Job] = {}
        self._waiting: List[_Job] = []      # submitted, not yet running, in order
        self._running: Optional[_Job] = None
        self._steps: "queue.Queue" = queue.Queue()
        self._worker: Optional[threading.Thread] = None
        self.callback_errors: List[str] = []

    # ---- the port (owning thread) -------------------------------------

    def submit(self, label: str, steps: List[tuple], *,
               lane: str = "batch",
               max_parallel: Optional[int] = None, quiet: bool = False,
               cancel_token_keyword: Optional[str] = None,
               progress_keyword: Optional[str] = None,
               step_sizes: Optional[List[int]] = None, delay_ms: int = 0,
               on_step=None, on_error=None, on_done=None, on_submitted=None) -> int:
        self._next_id += 1
        job_id = self._next_id
        record = JobRecord(job_id=job_id, label=label, total=len(steps),
                           lane=lane, quiet=quiet)
        lifecycle = JobLifecycle(record, on_step=on_step, on_error=on_error, on_done=on_done,
                                 callback_errors=self.callback_errors, step_sizes=step_sizes)
        self._records[job_id] = record
        job = _Job(lifecycle, list(steps), cancel_token_keyword, progress_keyword)
        self._live[job_id] = job
        if on_submitted is not None:
            on_submitted(job_id)
        if not steps:
            # "Nothing to do" is an outcome; on_done may come before submit returns.
            self._finish(job, JobState.DONE)
            return job_id
        self._waiting.append(job)
        self._start_next()
        return job_id

    def cancel(self, job_id: int, state: JobState = JobState.CANCELLED) -> None:
        """
        Abandons a job, ending it `state`: nothing further of it starts. With no step in flight
        it ends now; else when that step is back. A step that takes the
        CancelToken may stop mid-way.
        """
        job = self._live.get(job_id)
        if job is None:
            return
        job.lifecycle.cancel(stopped_as=state)
        if job.lifecycle.in_flight == 0:
            self._finish(job, job.lifecycle.stopped_state)

    def record(self, job_id: int) -> Optional[JobRecord]:
        return self._records.get(job_id)

    # ---- owning thread ------------------------------------------------

    def _start_next(self) -> None:
        if self._running is not None:
            return
        while self._waiting:
            job = self._waiting.pop(0)
            if job.lifecycle.record.job_id not in self._live:
                continue                    # cancelled while it waited
            self._running = job
            job.lifecycle.record.state = JobState.RUNNING
            self._dispatch(job)
            return

    def _dispatch(self, job: _Job) -> None:
        """The next step of `job` to the worker, or the job's end when none is left."""
        lifecycle = job.lifecycle
        if lifecycle.cancel_token.is_cancelled or job.next_index >= len(job.steps):
            self._finish(job, lifecycle.stopped_state if lifecycle.cancel_token.is_cancelled
                         else JobState.DONE)
            return
        index = job.next_index
        job.next_index += 1
        lifecycle.in_flight = 1
        self._steps.put((job, index))
        if self._worker is None:
            self._worker = threading.Thread(target=self._work, name="headless-jobs", daemon=True)
            self._worker.start()

    def _step_started(self, job: _Job, label: str) -> None:
        if job.lifecycle.record.job_id in self._live:
            job.lifecycle.start_step(label)

    def _step_back(self, job: _Job, index: int, outcome: StepOutcome) -> None:
        lifecycle = job.lifecycle
        if lifecycle.record.job_id not in self._live:
            return
        lifecycle.release_step(index)
        if outcome.kind is StepOutcomeKind.FAILED:
            lifecycle.deliver_error(outcome.message, index)
        elif outcome.kind is StepOutcomeKind.RESULT:
            lifecycle.deliver_result(outcome.payload, index)
        if lifecycle.record.job_id in self._live:
            self._dispatch(job)

    def _finish(self, job: _Job, state: JobState) -> None:
        if not job.lifecycle.finish(state):
            return
        self._live.pop(job.lifecycle.record.job_id, None)
        if self._running is job:
            self._running = None
        job.lifecycle.notify_done()
        self._start_next()

    # ---- the worker thread --------------------------------------------

    def _work(self) -> None:
        while True:
            job, index = self._steps.get()
            step_label, fn, args, kwargs = job.steps[index]
            try:
                outcome = self._run_step(job, index, step_label, fn, args, kwargs)
            except BaseException as error:  # noqa: BLE001 -- a dead worker would strand every later job
                outcome = StepOutcome(StepOutcomeKind.FAILED,
                                      message=f"{step_label or 'step'}: {type(error).__name__}: {error}")
            self._post(lambda job=job, index=index, outcome=outcome: self._step_back(job, index, outcome))

    def _run_step(self, job: _Job, index: int, step_label: str, fn, args, kwargs) -> StepOutcome:
        lifecycle = job.lifecycle
        return run_job_step(
            step_label, fn, args, kwargs, lifecycle.cancel_token,
            token_keyword=job.token_keyword, progress_keyword=job.progress_keyword,
            report_progress=lambda done, total: self._post(
                lambda: lifecycle.report_progress(index, done, total)),
            on_start=lambda: self._post(lambda: self._step_started(job, step_label)))
