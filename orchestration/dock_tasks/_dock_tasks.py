# =====================================================================
# FILE: orchestration/dock_tasks/_dock_tasks.py
# =====================================================================
"""
`DockTasks`: the tab level of the Job owner tree -- runs an open tab's
background work through the tab's owner and keeps the tab's own bookkeeping
(which channel compute is the newest, when the tab is settled).
"""

import dataclasses
import itertools
from typing import Callable, Dict, FrozenSet, Hashable, Iterable, List, Optional, Sequence, Set

from core.jobs import JobState, job_step
from orchestration.job_owner import REQUEST_FINISHED, JobOwner, JobOwnerLevel, ProjectJobOwner, WorkKind

TAB_CLOSED = "tab closed"


@dataclasses.dataclass(frozen=True)
class DockTaskPurpose:
    """
    What a dock task is for: a kind of the tab's work (background-work
    §1.412 b.4). `kind` says whether a newer task of the purpose replaces the
    older one on the same tab or adds to it -- independent tasks never cancel
    each other (#286). `settling` -- it changes which curves a tab
    shows: while one of its tasks is in flight the tab is not settled
    (`watch_settled`).
    """

    kind: WorkKind
    settling: bool

    @property
    def name(self) -> str:
        """The purpose's name, its kind's."""
        return self.kind.name

    @property
    def additive(self) -> bool:
        """Whether a task of this purpose adds to the tab rather than replaces the older one."""
        return not self.kind.replaces

    def __str__(self) -> str:
        return self.name


# Computing the curves of channels on the tab: a drop, a Refresh, Refresh
# Last N, Auto Refresh, a re-drop. A second drop is more curves, not a newer
# version of the first, so no task replaces another; a newer compute of a
# channel supersedes the older one's result for that channel (`run_channels`, #1058).
PURPOSE_CURVES = DockTaskPurpose(WorkKind("curves", replaces=False), settling=True)
# The Evaluation card's table over the tab's curves; it follows the curves
# rather than changes them.
PURPOSE_EVALUATION = DockTaskPurpose(WorkKind("evaluation", replaces=True), settling=False)
# Writing a landed curve to its Tab cache file: one file per
# curve, so a later write never makes an earlier one stale.
PURPOSE_TAB_CACHE = DockTaskPurpose(WorkKind("tab_cache", replaces=False), settling=False)
# Reading result sets onto the tab: one job, a step per set in plan order
#, run as a request of its own (`open_request`); never replaced,
# a second load queues behind the first (§1.31).
PURPOSE_RESULT_SETS = DockTaskPurpose(WorkKind("result_sets", replaces=False), settling=True)
# Reading the Shown spectrogram's values from its location (results §1.379
# b.1): only the one shown now is wanted, so a newer read replaces the older.
PURPOSE_SHOWN_SPECTROGRAM = DockTaskPurpose(WorkKind("shown_spectrogram", replaces=True), settling=True)
_PURPOSES = (PURPOSE_CURVES, PURPOSE_EVALUATION, PURPOSE_TAB_CACHE, PURPOSE_RESULT_SETS,
             PURPOSE_SHOWN_SPECTROGRAM)


@dataclasses.dataclass(frozen=True)
class DockSettled:
    """
    The report that every curve task and result-set read of an open tab
    has landed. `failed` says one of them failed meanwhile, if only in part:
    a job that errored, or one that landed but reported a failure of its own
    (`DockTasks.note_failure` -- one channel of a drop).
    """

    dock_id: str
    failed: bool = False


class _Tab:
    """One open tab: its Job owner and the bookkeeping of its tasks."""

    def __init__(self, owner: JobOwner):
        self.owner = owner
        # Tasks of each additive purpose that have not landed yet.
        self.in_flight: Dict[str, int] = {}
        # Settling tasks still in flight, by number.
        self.settling: Set[int] = set()
        # A replacing settling purpose's newest task: the one that holds the tab.
        self.newest_of_purpose: Dict[str, int] = {}
        # Channel -> the number of the newest `curves` task naming it.
        self.newest: Dict[Hashable, int] = {}
        # The `curves` tasks still in flight that name channels: number -> channels.
        self.channel_tasks: Dict[int, FrozenSet[Hashable]] = {}
        # A settling task failed since the tab last settled.
        self.failed = False


class _DockTask:
    """
    One dock task's two moments of ending. `land()` -- as a result or an
    error is delivered, or as the job ends without one -- takes the task off
    the tab's in-flight count and out of its channels' order of computes,
    before any callback of the task runs; it returns which of its channels a
    newer task computes. `settle()` -- once the job has ended and its
    callbacks have run -- lets the tab settle when it was the last task
    holding it. Both may be called more than once; only the first call counts.
    """

    def __init__(self, *, release: Callable[[], FrozenSet[Hashable]], settle: Callable[[], None]):
        self._release = release
        self.settle = settle
        self._superseded: Optional[FrozenSet[Hashable]] = None

    def land(self) -> FrozenSet[Hashable]:
        if self._superseded is None:
            self._superseded = self._release()
        return self._superseded


class DockTasks:
    """
    "Run this for that tab, and hand me the result if it still matters."

    Each open tab is a Job owner (background-work §1.412) under the project
    as opened: `open_tab` when the tab goes up, `close_tab` when it ends.
    Closing it -- or replacing the project -- ends the owner: its work stops
    and no callback of it is called, `on_done` included, so a tab that opens
    later with the same id gets nothing of it (NEW-4). A tab that is not
    open runs nothing. The owner also answers "is a newer one wanted?": a
    replacing purpose's newer task supersedes the older one, whose callbacks
    are not called either. Nor are `on_success` and `on_error` when the user
    cancelled the job; `on_cancelled` is, so an owner holding state for the
    task (a Pending drop) can let it go. However its job ends, the task ends
    with it -- one lifecycle for every dock task (#1097).

    A `curves` task that names the channels it computes (`run_channels`):
    a newer task naming a channel supersedes the older task's result for
    that channel, and the callbacks are told which of its channels that
    happened to, so their result is dropped and the newer one's stands.

    `on_success` / `on_error` run on the thread that called `run` -- the GUI
    thread in the application -- so they may draw and log; `fn` runs on the
    runner's thread and must take and return data only (§1.54).
    """

    def __init__(self, project_jobs: ProjectJobOwner):
        self._project_jobs = project_jobs
        self._task_numbers = itertools.count()
        self._tabs: Dict[str, _Tab] = {}
        self._settled_watchers: List[Callable[[DockSettled], None]] = []

    # ---- the tab's life ---------------------------------------------------

    def open_tab(self, dock_id: str) -> None:
        """The tab `dock_id` went up: its work runs under a new Job owner of
        the project open now. A tab already open keeps its owner."""
        tab = self._tabs.get(dock_id)
        if tab is not None and not tab.owner.is_ended:
            return
        self._tabs[dock_id] = _Tab(self._project_jobs.current.open(JobOwnerLevel.TAB, f"tab {dock_id}"))

    def close_tab(self, dock_id: str) -> None:
        """Ends the tab `dock_id`: every task of it stops and nothing of it
        lands, its result-set reads included. A tab closed while unsettled
        never settles, except one whose work already failed: a failed open
        closes its own tab, and that is the last word on it -- its failed
        `DockSettled` is reported now, so a Benchmark still counts it."""
        tab = self._tabs.pop(dock_id, None)
        if tab is None:
            return
        tab.owner.end(TAB_CLOSED)
        if tab.failed:
            self._report(DockSettled(dock_id, failed=True))

    def open_request(self, dock_id: str, label: str) -> Optional[JobOwner]:
        """A request of the tab `dock_id` (a result-set load): its own Job
        owner below the tab, whose identity tells its results from a newer
        request's (AS09). `run_job` runs under it and ends it once the job
        has ended. None when the tab is not open."""
        tab = self._live_tab(dock_id)
        if tab is None:
            return None
        return tab.owner.open(JobOwnerLevel.REQUEST, label)

    # ---- the settled report -------------------------------------------------

    def watch_settled(self, watcher: Callable[[DockSettled], None]) -> Callable[[], None]:
        """
        Call `watcher(DockSettled)` each time the last curve task and
        result-set read of an open tab lands or fails (or a tab whose work
        failed is closed meanwhile, see `close_tab`) -- a Refresh is
        finished then, added curves and result sets its landing re-reads
        included, since a landing's own `on_success` runs before its task
        counts as landed. A task the user cancelled is never delivered but
        ends as one that landed: it no longer holds the tab, and it is no
        failure (#1097). A `curves` task whose every channel a newer task
        computes does not hold the tab -- it waits for those instead
        (#1058). The returned callable stops the watching.
        """
        self._settled_watchers.append(watcher)
        return lambda: self._settled_watchers.remove(watcher)

    def note_failure(self, dock_id: str) -> None:
        """
        Part of what a task of `dock_id` did failed although the task itself
        landed (one channel of a drop): the tab's next `DockSettled` says so. Called from that task's
        callback, while the tab is still unsettled; with nothing of the tab
        in flight there is no report for it to go into, and it is ignored.
        """
        tab = self._tabs.get(dock_id)
        if tab is not None and tab.settling:
            tab.failed = True

    # ---- running work -------------------------------------------------------

    def run(self, dock_id: str, fn: Callable, *args, purpose: DockTaskPurpose,
            on_success: Optional[Callable[[object], None]] = None,
            on_error: Callable[[str], None],
            on_cancelled: Optional[Callable[[], None]] = None,
            job_label: Optional[str] = None, progress_units: int = 1,
            **kwargs) -> None:
        """
        `progress_units` > 1 is a bulk task (several channels in one drop): it
        is loud, named `job_label`, and `fn` gets a `progress_fn(done, total)`
        that moves the job's counter channel by channel (#469). Without
        `on_success` the result is not wanted, only that it was made (a Tab
        cache write). `on_cancelled()` is called, while the tab is open,
        when the user cancelled the job before it delivered -- not when a
        newer task superseded it (#1097).
        """
        self._submit(dock_id, fn, args, kwargs, purpose=purpose, channels=frozenset(),
                     on_success=None if on_success is None else (lambda payload, _superseded: on_success(payload)),
                     on_error=lambda message, _superseded: on_error(message),
                     on_cancelled=on_cancelled,
                     job_label=job_label, progress_units=progress_units)

    def run_channels(self, dock_id: str, fn: Callable, *args, channels: Iterable[Hashable],
                     on_success: Callable[[object, FrozenSet[Hashable]], None],
                     on_error: Callable[[str, FrozenSet[Hashable]], None],
                     on_cancelled: Optional[Callable[[], None]] = None,
                     job_label: Optional[str] = None, progress_units: int = 1,
                     **kwargs) -> None:
        """
        A `curves` task computing `channels`, as `run`: it is one in each
        channel's order of computes. The callbacks are called
        `on_success(payload, superseded)` / `on_error(message, superseded)`,
        `superseded` being the frozenset of those channels a newer task
        computes too, whose result here is no longer wanted. A failure only
        those channels had is no failure of the tab's.
        """
        self._submit(dock_id, fn, args, kwargs, purpose=PURPOSE_CURVES, channels=frozenset(channels),
                     on_success=on_success, on_error=on_error, on_cancelled=on_cancelled,
                     job_label=job_label, progress_units=progress_units)

    def _submit(self, dock_id: str, fn: Callable, args: tuple, kwargs: dict, *,
                purpose: DockTaskPurpose, channels: FrozenSet[Hashable],
                on_success: Optional[Callable[[object, FrozenSet[Hashable]], None]],
                on_error: Callable[[str, FrozenSet[Hashable]], None],
                on_cancelled: Optional[Callable[[], None]],
                job_label: Optional[str], progress_units: int) -> None:
        tab = self._live_tab(dock_id)
        if tab is None:
            return
        task = self._claim(dock_id, tab, purpose, channels)
        # The job ends without a result or an error only when it was stopped.
        delivered = []

        def _delivered(payload, _index):
            delivered.append(True)
            superseded = task.land()
            if on_success is not None:
                on_success(payload, superseded)

        def _failed(message, _index):
            delivered.append(True)
            superseded = task.land()
            if not channels or superseded != channels:
                self._note_failed_task(dock_id, purpose)
            on_error(message, superseded)

        def _done(record):
            if on_cancelled is not None and not delivered and record.state is JobState.CANCELLED:
                on_cancelled()

        # Quiet and on the interactive lane: a dock read is a click's worth of
        # work, not a batch -- it must not queue behind one (§1.13) and must
        # not put a status-bar line up for every tab switch.
        bulk = progress_units > 1
        self._start(tab.owner, task, purpose, job_label or f"Dock {purpose}",
                    [job_step(f"{purpose} {dock_id}", fn, *args, **kwargs)],
                    on_step=_delivered, on_error=_failed, on_done=_done,
                    lane="interactive", quiet=not bulk,
                    **({"progress_keyword": "progress_fn", "step_sizes": [progress_units]}
                       if bulk else {}))

    def run_job(self, dock_id: str, label: str, steps: Sequence[tuple], *, purpose: DockTaskPurpose,
                on_step: Callable[[object, int], None],
                on_error: Callable[[str, int], None],
                on_done: Optional[Callable[[object], None]] = None,
                request: Optional[JobOwner] = None,
                **submit_kwargs) -> Optional[int]:
        """
        A dock task of several steps under one job (a result-set load: a step
        per set) with the `JobRunner.submit` callbacks, each called only while
        the tab is open -- `on_done(record)` too, however the job ended, so
        the caller cleans up. Run under `request` (`open_request`) when
        given, which ends with the job. The task counts as landed once the
        whole job has, and as failed when a step failed. `submit_kwargs` go
        to the runner (`lane`, ...). Returns the job id; None when the tab
        (or the request) has ended and nothing runs.
        """
        tab = self._live_tab(dock_id)
        owner = request if request is not None else (tab.owner if tab is not None else None)
        if tab is None or owner is None or owner.is_ended:
            return None
        task = self._claim(dock_id, tab, purpose, frozenset())

        def _failed(message, index):
            self._note_failed_task(dock_id, purpose)
            on_error(message, index)

        def _done(record):
            try:
                if on_done is not None:
                    on_done(record)
            finally:
                if request is not None:
                    request.end(REQUEST_FINISHED)

        return self._start(owner, task, purpose, label, list(steps), on_step=on_step, on_error=_failed,
                           on_done=_done, **submit_kwargs)

    def _start(self, owner: JobOwner, task: _DockTask, purpose: DockTaskPurpose, label: str,
               steps: List[tuple], *,
               on_step: Callable[[object, int], None], on_error: Callable[[str, int], None],
               on_done: Optional[Callable[[object], None]], **submit_kwargs) -> Optional[int]:
        """The one end of every dock task. Whatever state its job ends in --
        done, failed or Cancelled -- the job's `on_done` lands the task if no
        step did, runs the caller's `on_done(record)`, and then lets the tab
        settle (#1097). Whether a result is delivered is the step callbacks'
        business; that the task ends is this one's. A task the owner no
        longer delivers to -- its tab ended, a newer one replaced it -- never
        ends here: `close_tab` forgets the tab, `_claim` the replaced task."""

        def _done(record):
            task.land()
            try:
                if on_done is not None:
                    on_done(record)
            finally:
                task.settle()

        return owner.run(purpose.kind, label, steps, on_step=on_step, on_error=on_error,
                         on_done=_done, **submit_kwargs)

    def count_in_flight(self, purpose: DockTaskPurpose) -> int:
        """How many tasks of an additive `purpose` (curves, Tab cache write)
        have not landed yet, over every open tab (#731)."""
        return sum(tab.in_flight.get(purpose.name, 0) for tab in self._tabs.values())

    # ---- one task's place on its tab ----------------------------------------

    def _live_tab(self, dock_id: str) -> Optional[_Tab]:
        tab = self._tabs.get(dock_id)
        return tab if tab is not None and not tab.owner.is_ended else None

    def _claim(self, dock_id: str, tab: _Tab, purpose: DockTaskPurpose,
               channels: FrozenSet[Hashable]) -> _DockTask:
        """A new task of `purpose` on the tab computing `channels`: its count
        in flight, its place in each channel's order of computes, and the two
        moments of its end (`_DockTask`)."""
        if purpose not in _PURPOSES:
            raise ValueError(f"unknown dock task purpose {purpose!r}; expected one of "
                             f"{[str(known) for known in _PURPOSES]}")

        task_number = next(self._task_numbers)
        if purpose.additive:
            tab.in_flight[purpose.name] = tab.in_flight.get(purpose.name, 0) + 1
        if purpose.settling:
            tab.settling.add(task_number)
            if not purpose.additive:
                # The older task of a replacing purpose is never heard of again.
                older = tab.newest_of_purpose.get(purpose.name)
                tab.newest_of_purpose[purpose.name] = task_number
                if older is not None:
                    self._settle_task(dock_id, tab, older)
        leave_order = self._order_channels(dock_id, tab, task_number, channels)

        def release() -> FrozenSet[Hashable]:
            if purpose.additive:
                left = tab.in_flight.get(purpose.name, 0) - 1
                if left > 0:
                    tab.in_flight[purpose.name] = left
                else:
                    tab.in_flight.pop(purpose.name, None)
            return leave_order()

        return _DockTask(release=release, settle=lambda: self._settle_task(dock_id, tab, task_number))

    def _settle_task(self, dock_id: str, tab: _Tab, task_number: int) -> None:
        """The task `task_number` no longer holds the tab unsettled; the tab
        settles when it was the last one."""
        if task_number not in tab.settling:
            return
        tab.settling.discard(task_number)
        if tab.settling:
            return
        failed, tab.failed = tab.failed, False
        if self._tabs.get(dock_id) is tab and not tab.owner.is_ended:
            self._report(DockSettled(dock_id, failed=failed))

    # ---- the order of a channel's computes ---------------------------------
    def _order_channels(self, dock_id: str, tab: _Tab, task_number: int,
                        channels: FrozenSet[Hashable]) -> Callable[[], FrozenSet[Hashable]]:
        """Make task `task_number` the newest compute of each of `channels`
        on the tab; an older task every channel of which a newer one now
        computes stops holding the tab unsettled. Returns what the task asks
        as it lands: which of its channels a newer task computes -- after
        which it is out of the order."""
        if not channels:
            return frozenset
        newest = tab.newest
        for channel in channels:
            newest[channel] = task_number
        tasks = tab.channel_tasks
        tasks[task_number] = channels
        for older_number, older_channels in list(tasks.items()):
            if older_number != task_number and all(newest.get(c) != older_number for c in older_channels):
                self._settle_task(dock_id, tab, older_number)

        def leave_order() -> FrozenSet[Hashable]:
            superseded = frozenset(c for c in channels if newest.get(c) != task_number)
            for channel in channels - superseded:
                del newest[channel]
            tasks.pop(task_number, None)
            return superseded

        return leave_order

    def _report(self, settled: DockSettled) -> None:
        for watcher in list(self._settled_watchers):
            watcher(settled)

    def _note_failed_task(self, dock_id: str, purpose: DockTaskPurpose) -> None:
        if purpose.settling:
            self.note_failure(dock_id)
