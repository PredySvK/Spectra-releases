"""
`JobOwner`: the owner tree, the runs it starts and the one delivery check.
"""

import threading
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import IntEnum
from typing import Callable, Dict, List, Optional, Protocol, Tuple

from core.jobs import JobRecord, JobState
from orchestration.jobs import JobRunner

# Why a dialog's owner ended: the window closed, its work is no longer wanted.
DIALOG_CLOSED = "dialog closed"
# Why a request's owner ended: its work is done, it has nothing more to land.
REQUEST_FINISHED = "request finished"


class DialogPort(Protocol):
    """
    What the window tells the Job owner about its modal dialogs (background-work
    §1.412 b.9): whether one is open, and when they have closed. A window
    without one (headless, a test frame) has none open: `NO_DIALOGS`.
    """

    def is_open(self) -> bool:
        """Whether a modal dialog is open -- or the window is otherwise blocked for one."""
        ...

    def when_closed(self, callback: Callable[[], None]) -> None:
        """Calls `callback` once, from a fresh event-loop turn, when no modal dialog is open."""
        ...


class _NoDialogs:
    """A window that never shows a dialog: nothing ever waits."""

    def is_open(self) -> bool:
        """Never: there is no window to open one in."""
        return False

    def when_closed(self, callback: Callable[[], None]) -> None:
        """At once: nothing could be open."""
        callback()


NO_DIALOGS: DialogPort = _NoDialogs()


# How deep the calling thread is in callbacks a Job owner delivers. A callback
# never opens a dialog itself -- it goes through `when_no_dialog`; the test
# suite reads this to fail one that does (background-work §1.412 b.9).
_delivery = threading.local()


def is_delivering() -> bool:
    """Whether the calling thread is inside a callback a Job owner delivers."""
    return getattr(_delivery, "depth", 0) > 0


@contextmanager
def _delivery_depth(depth: int):
    before = getattr(_delivery, "depth", 0)
    _delivery.depth = depth
    try:
        yield
    finally:
        _delivery.depth = before


def _delivering():
    """One level deeper into a delivered callback."""
    return _delivery_depth(getattr(_delivery, "depth", 0) + 1)


def _outside_delivery():
    """Past every delivery: what `when_no_dialog` runs."""
    return _delivery_depth(0)


class JobOwnerLevel(IntEnum):
    """How long an owner lives; a child is always on a lower level (a higher number)."""

    APPLICATION = 0
    PROJECT = 1           # a project as opened: every New or Open is a new one
    TAB = 2               # an open tab, or a window such as a dialog
    REQUEST = 3           # one request: a drop, an export, an Agent job


@dataclass(frozen=True)
class WorkKind:
    """
    What a piece of work is, decided once where the kind is defined.

    `replaces`: a newer run of this kind on the same owner supersedes the older
    one (a recount, a preview). Otherwise it adds: independent requests never
    cancel each other. `requested`: results the user or the Agent asked for
    that are not written anywhere yet (a Batch run, the copy of a Save As) --
    ending their owner has to ask first. `settles`: the work holds something
    on disk until its `on_done` lets it go (a Result set draft), so its
    `on_done` still runs once its owner ended -- told CANCELLED, so nothing
    of it is kept.
    """

    name: str           # identifies the kind on an owner: two kinds never share a name
    replaces: bool
    requested: bool = False
    settles: bool = False

    def __post_init__(self) -> None:
        # A superseded run delivers nothing, its `on_done` included, so it
        # could never let go of what it holds: such a kind stops its older
        # run itself and adds (as the Batch run does).
        if self.replaces and self.settles:
            raise ValueError(f"work kind {self.name!r} cannot both replace and settle")


class JobOwner:
    """
    One owner of background work: runs work on the runner, ends it, says why.

    Built with `for_application(runner)`, then `open(level, label)` for each
    owner below. A component is handed its owner, never the runner.
    """

    def __init__(self, runner: JobRunner, level: JobOwnerLevel, label: str,
                 parent: Optional["JobOwner"], dialogs: DialogPort = NO_DIALOGS):
        self._runner = runner
        self._dialogs = dialogs
        self.level = level
        self.label = label
        self._parent = parent
        self._children: List["JobOwner"] = []
        self._live: Dict[int, WorkKind] = {}        # job_id -> its kind, until it ends
        self._newest: Dict[str, object] = {}        # replacing kind's name -> its newest run
        self._end_watchers: List[Callable[[str], None]] = []
        self._latest_job_id: Optional[int] = None  # newest run of this owner or one below it
        self.end_reason: Optional[str] = None

    @classmethod
    def for_application(cls, runner: JobRunner, dialogs: DialogPort = NO_DIALOGS) -> "JobOwner":
        """
        The root owner: lives as long as the application, holds the runner and
        the window's `dialogs`, which every owner below shares.
        """
        return cls(runner, JobOwnerLevel.APPLICATION, "application", None, dialogs)

    # ---- the tree ---------------------------------------------------------

    def open(self, level: JobOwnerLevel, label: str,
             runner: Optional[JobRunner] = None) -> "JobOwner":
        """
        A new owner below this one. Opened from an ended owner it is born
        ended, with the same reason: nothing it runs could land anyway. Whoever
        opens an owner ends it -- a request too, once its work is done; until
        then its parent keeps it.

        `runner`: where the new owner's work runs instead of this one's -- an
        Agent job's work on the host's job runner, off the owning thread,
        below a project whose own work runs on the calling thread.
        """
        if level <= self.level:
            raise ValueError(f"a {level.name} owner cannot live under a {self.level.name} owner")
        child = JobOwner(runner if runner is not None else self._runner, level, label, self,
                         self._dialogs)
        if self.is_ended:
            child.end_reason = self.end_reason
        else:
            self._children.append(child)
        return child

    @property
    def children(self) -> Tuple["JobOwner", ...]:
        """The owners below this one that have not ended."""
        return tuple(self._children)

    @property
    def is_ended(self) -> bool:
        """Whether this owner has ended; nothing of its work lands any more."""
        return self.end_reason is not None

    def end(self, reason: str) -> None:
        """
        Ends this owner and every owner below it: their jobs are cancelled and
        nothing of them lands. `reason` ("tab closed", "project replaced") is
        what a waiter reads; a second end keeps the first reason.
        """
        if self.is_ended:
            return
        self.end_reason = reason
        for child in list(self._children):
            child.end(reason)
        for job_id in list(self._live):
            self._runner.cancel(job_id)
        if self._parent is not None and self in self._parent._children:
            self._parent._children.remove(self)
        watchers, self._end_watchers = self._end_watchers, []
        for watcher in watchers:
            watcher(reason)

    def watch_end(self, watcher: Callable[[str], None]) -> None:
        """Calls `watcher(reason)` when this owner ends -- at once if it already has."""
        if self.is_ended:
            watcher(self.end_reason)
        else:
            self._end_watchers.append(watcher)

    def has_requested_work(self) -> bool:
        """Whether this owner or one below it runs work of a `requested` kind."""
        return (any(kind.requested for kind in self._live.values())
                or any(child.has_requested_work() for child in self._children))

    # ---- questions and deferred actions ------------------------------------

    def when_no_dialog(self, action: Callable[[], None]) -> None:
        """
        Runs `action` once no modal dialog is open, and only while this owner
        lives (background-work §1.412 b.9): a question a job's callback asks,
        or an action deferred by Wait. Never from inside another dialog's
        loop -- a dialog that closes onto another one waits for that one too
        -- and an ended owner's action is dropped without a word.
        """
        def _attempt() -> None:
            if self.is_ended:
                return
            if self._dialogs.is_open():
                self._dialogs.when_closed(_attempt)
                return
            # Without a window `when_closed` runs this inside the callback
            # that asked: the action is past that delivery all the same.
            with _outside_delivery():
                action()

        self._dialogs.when_closed(_attempt)

    # ---- running work -----------------------------------------------------

    def cancel(self, kind: WorkKind, state: JobState = JobState.CANCELLED) -> None:
        """
        Stops this owner's running work of `kind`, as the user's Cancel does:
        the owner lives on, so each run's `on_done` still lands, ending
        `state` -- CANCELLED, or how a use case stops its own (a Batch run
        SUPERSEDED or INTERRUPTED, #1294).
        """
        for job_id, live_kind in list(self._live.items()):
            if live_kind.name == kind.name:
                self._runner.cancel(job_id, state=state)

    def cancel_all(self) -> None:
        """
        Stops all running work of this owner and of the owners below it, as
        the user's Cancel does: they live on, so each run's `on_done` still
        lands, CANCELLED -- whoever waits hears when the work has stopped.
        """
        for job_id in list(self._live):
            self._runner.cancel(job_id)
        for child in list(self._children):
            child.cancel_all()

    def cancel_job(self, job_id: int) -> None:
        """Stops this owner's running job `job_id` as `cancel` does; another owner's job is left alone."""
        if job_id in self._live:
            self._runner.cancel(job_id)

    def record(self, job_id: int) -> Optional[JobRecord]:
        """The live or finished record of the job `job_id`, as the runner keeps it."""
        return self._runner.record(job_id)

    def latest_record(self) -> Optional[JobRecord]:
        """The record of the newest job this owner ran -- what its progress reads; None before any."""
        return None if self._latest_job_id is None else self.record(self._latest_job_id)

    def run(self, kind: WorkKind, label: str, steps: List[tuple], *,
            lane: str = "batch", max_parallel: Optional[int] = None, quiet: bool = False,
            cancel_token_keyword: Optional[str] = None,
            progress_keyword: Optional[str] = None,
            step_sizes: Optional[List[int]] = None, delay_ms: int = 0,
            on_step: Optional[Callable[[object, int], None]] = None,
            on_error: Optional[Callable[[str, int], None]] = None,
            on_done: Optional[Callable[[JobRecord], None]] = None) -> Optional[int]:
        """
        Runs `steps` on the runner as this owner's work of `kind` and returns
        the job id; None when the owner has ended (nothing is started).

        The options and callbacks are the `JobRunner.submit` ones. Each
        callback is called only while this owner lives -- that check is made
        here, once, so the callbacks need none of their own. An ended owner's
        `on_done` is not called either -- unless its kind `settles`: then it
        is, told CANCELLED -- a waiter that must answer (an Agent job's
        `cancelled`) listens with `watch_end`. A run of a replacing kind
        delivers nothing more once a newer one has started, its SUPERSEDED end
        included: the newer run owns the answer.
        """
        if self.is_ended:
            return None
        submitted: List[int] = []
        finished_early: List[bool] = []
        this_run = object()
        if kind.replaces:
            self._newest[kind.name] = this_run      # before submit: it may deliver at once
            # The older runs of the kind are stopped SUPERSEDED before this
            # one is submitted: nothing more of them starts (a step in flight
            # still returns), and what they still deliver is dropped (`_wanted`).
            self.cancel(kind, state=JobState.SUPERSEDED)

        def _wanted() -> bool:
            return not self.is_ended and (not kind.replaces or self._newest.get(kind.name) is this_run)

        def _deliver(callback):
            if callback is None:
                return None

            def _delivered(*args):
                if _wanted():
                    with _delivering():
                        callback(*args)
            return _delivered

        done_delivered = _deliver(on_done)

        def _submitted(job_id: int) -> None:
            # Before any step runs: a step that starts a newer run of a
            # replacing kind finds this one live and stops it.
            if submitted:
                return
            submitted.append(job_id)
            if not finished_early:
                self._live[job_id] = kind

        def _done(record: JobRecord) -> None:
            if submitted:
                self._live.pop(submitted[0], None)
            else:
                finished_early.append(True)     # a runner that never said `on_submitted`
            if done_delivered is None:
                return
            if kind.settles and self.is_ended:
                # What it holds is let go; CANCELLED, so nothing of it is kept.
                with _delivering():
                    on_done(replace(record, state=JobState.CANCELLED))
                return
            done_delivered(record)

        job_id = self._runner.submit(
            label, steps, lane=lane, max_parallel=max_parallel,
            quiet=quiet, cancel_token_keyword=cancel_token_keyword,
            progress_keyword=progress_keyword, step_sizes=step_sizes, delay_ms=delay_ms,
            on_step=_deliver(on_step), on_error=_deliver(on_error), on_done=_done,
            on_submitted=_submitted)
        _submitted(job_id)
        self._latest_job_id = job_id
        return job_id

