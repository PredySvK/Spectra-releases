# =====================================================================
# FILE: orchestration/dock_tasks/_dock_tasks.py
# =====================================================================
"""
`DockTasks`: runs a dock's background work on the `JobRunner` port and
delivers the result only while it is still wanted.
"""

import dataclasses
import itertools
from typing import Callable, Dict, FrozenSet, Hashable, Iterable, List, Optional, Sequence, Set, Tuple

from core.jobs import JobState, job_step
from orchestration.jobs import JobRunner

@dataclasses.dataclass(frozen=True)
class DockTaskPurpose:
    """
    What a dock task is for. Two tasks on one dock supersede each other only
    when they share a purpose, so the purposes are the answer to "which of a
    dock's tasks may cancel which".

    `additive` -- its tasks add to the dock rather than replace what it
    shows: each task gets a slot of its own and only closing the dock stops
    it (#286). `settling` -- it changes which curves a dock shows: while one
    of its tasks is in flight the dock is not settled (`watch_settled`).
    """

    name: str
    additive: bool
    settling: bool

    def __str__(self) -> str:
        return self.name


# Computing the curves of channels on the dock: a drop, a Refresh, Refresh
# Last N, Auto Refresh, a re-drop. A second drop is more curves, not a newer
# version of the first, so no task supersedes another; a newer compute of a
# channel supersedes the older one's result for that channel (`run_channels`, #1058).
PURPOSE_CURVES = DockTaskPurpose("curves", additive=True, settling=True)
# The Evaluation card's table over the dock's curves; it follows the curves
# rather than changes them.
PURPOSE_EVALUATION = DockTaskPurpose("evaluation", additive=False, settling=False)
# Writing a landed curve to its Tab cache file: one file per
# curve, so a later write never makes an earlier one stale.
PURPOSE_TAB_CACHE = DockTaskPurpose("tab_cache", additive=True, settling=False)
# Reading result sets onto the dock: one job, a step per set in plan order
#; never superseded, a second load queues behind the first (§1.31).
PURPOSE_RESULT_SETS = DockTaskPurpose("result_sets", additive=True, settling=True)
_PURPOSES = (PURPOSE_CURVES, PURPOSE_EVALUATION, PURPOSE_TAB_CACHE, PURPOSE_RESULT_SETS)


@dataclasses.dataclass(frozen=True)
class DockSettled:
    """
    The report that every curve task and result-set read of an open dock
    has landed. `failed` says one of them failed meanwhile, if only in part:
    a job that errored, or one that landed but reported a failure of its own
    (`DockTasks.note_failure` -- one channel of a drop).
    """

    dock_id: str
    failed: bool = False


def _slot_key(dock_id: str, purpose: DockTaskPurpose) -> str:
    return f"dock:{purpose}:{dock_id}"


class _DockTask:
    """
    One dock task's two moments of ending. `land()` -- as a result or an
    error is delivered, or as the job ends without one -- frees an additive
    slot and takes the task out of its channels' order of computes, before
    any callback of the task runs; it returns which of its channels a newer
    task computes. `settle()` -- once the job has ended and its callbacks
    have run -- lets the dock settle when it was the last task holding it.
    Both may be called more than once; only the first call counts.
    """

    def __init__(self, slot_key: str, *, release: Callable[[], None],
                 leave_order: Callable[[], FrozenSet[Hashable]], settle: Callable[[], None]):
        self.slot_key = slot_key
        self._release = release
        self._leave_order = leave_order
        self.settle = settle
        self._superseded: Optional[FrozenSet[Hashable]] = None

    def land(self) -> FrozenSet[Hashable]:
        if self._superseded is None:
            self._release()
            self._superseded = self._leave_order()
        return self._superseded


class DockTasks:
    """
    "Run this for that dock, and hand me the result if it still matters."

    Two things make the answer "it does not": a newer task with the same
    purpose was started for the same dock (the runner supersedes the older
    job through its slot and drops its result -- except for an additive
    purpose, where every task is delivered), or the dock is no longer open
    (`is_open(dock_id)` is false when the result lands). In either case
    neither `on_success` nor `on_error` is called. Nor are they when the
    user cancelled the job; `on_cancelled` is, so an owner holding state
    for the task (a Pending drop) can let it go. However its job ends, the
    task ends with it -- one lifecycle for every dock task (#1097).

    A `curves` task that names the channels it computes (`run_channels`):
    a newer task naming a channel supersedes the older task's result for
    that channel, and the callbacks are told which of its channels that
    happened to, so their result is dropped and the newer one's stands.

    `on_success` / `on_error` run on the thread that called `run` -- the GUI
    thread in the application -- so they may draw and log; `fn` runs on the
    runner's thread and must take and return data only (§1.54).
    """

    def __init__(self, runner: JobRunner, is_open: Callable[[str], bool]):
        self._runner = runner
        self._is_open = is_open
        self._task_numbers = itertools.count()
        # Slots of additive tasks still in flight, per dock -- what `cancel`
        # has to reach once they no longer share one slot.
        self._additive_slots: Dict[str, Set[str]] = {}
        # Settling tasks still in flight, per dock: slot -> the number of the
        # task now holding it, so a superseded task never clears the slot of
        # the one that replaced it.
        self._settling: Dict[str, Dict[str, int]] = {}
        # Per dock, channel -> the number of the newest `curves` task naming it.
        self._newest: Dict[str, Dict[Hashable, int]] = {}
        # Per dock, the `curves` tasks still in flight that name channels:
        # task number -> (its slot, its channels).
        self._channel_tasks: Dict[str, Dict[int, Tuple[str, FrozenSet[Hashable]]]] = {}
        # Docks a settling task failed on since they last settled.
        self._failed: Set[str] = set()
        self._settled_watchers: List[Callable[[DockSettled], None]] = []

    def watch_settled(self, watcher: Callable[[DockSettled], None]) -> Callable[[], None]:
        """
        Call `watcher(DockSettled)` each time the last curve task and
        result-set read of an open dock lands or fails (or a dock whose work
        failed is closed meanwhile, see `cancel`) -- a Refresh is
        finished then, added curves and result sets its landing re-reads
        included, since a landing's own `on_success` runs before its task
        counts as landed. A task the user cancelled is never delivered but
        ends as one that landed: it no longer holds the dock, and it is no
        failure (#1097). A `curves` task whose every channel a newer task
        computes does not hold the dock -- it waits for those instead
        (#1058). The returned callable stops the watching.
        """
        self._settled_watchers.append(watcher)
        return lambda: self._settled_watchers.remove(watcher)

    def note_failure(self, dock_id: str) -> None:
        """
        Part of what a task of `dock_id` did failed although the task itself
        landed (one channel of a drop): the dock's next `DockSettled` says so. Called from that task's
        callback, while the dock is still unsettled; with nothing of the dock
        in flight there is no report for it to go into, and it is ignored.
        """
        if dock_id in self._settling:
            self._failed.add(dock_id)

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
        cache write). `on_cancelled()` is called, while the dock is open,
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
        those channels had is no failure of the dock's.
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
        task = self._claim(dock_id, purpose, channels)
        # The job ends without a result or an error only when it was stopped.
        delivered = []

        def _delivered(payload, _index):
            delivered.append(True)
            superseded = task.land()
            if on_success is not None and self._is_open(dock_id):
                on_success(payload, superseded)

        def _failed(message, _index):
            delivered.append(True)
            superseded = task.land()
            if not channels or superseded != channels:
                self._note_failed_task(dock_id, purpose)
            if self._is_open(dock_id):
                on_error(message, superseded)

        def _done(record):
            if (on_cancelled is not None and not delivered
                    and record.state is JobState.CANCELLED and self._is_open(dock_id)):
                on_cancelled()

        # Quiet and on the interactive lane: a dock read is a click's worth of
        # work, not a batch -- it must not queue behind one (§1.13) and must
        # not put a status-bar line up for every tab switch.
        bulk = progress_units > 1
        self._start(task, job_label or f"Dock {purpose}",
                    [job_step(f"{purpose} {dock_id}", fn, *args, **kwargs)],
                    on_step=_delivered, on_error=_failed, on_done=_done,
                    lane="interactive", quiet=not bulk,
                    **({"progress_keyword": "progress_fn", "step_sizes": [progress_units]}
                       if bulk else {}))

    def run_job(self, dock_id: str, label: str, steps: Sequence[tuple], *, purpose: DockTaskPurpose,
                on_step: Callable[[object, int], None],
                on_error: Callable[[str, int], None],
                on_done: Optional[Callable[[object], None]] = None,
                **submit_kwargs) -> int:
        """
        A dock task of several steps under one job (a result-set load: a step
        per set) with the `JobRunner.submit` callbacks: `on_step` / `on_error`
        are delivered only while the dock is open, `on_done(record)` always --
        it is how the caller cleans up. The task counts as landed once the
        whole job has, and as failed when a step failed. `submit_kwargs` go
        to the runner (`lane`, ...). Returns the job id.
        """
        task = self._claim(dock_id, purpose, frozenset())

        def _delivered(payload, index):
            if self._is_open(dock_id):
                on_step(payload, index)

        def _failed(message, index):
            self._note_failed_task(dock_id, purpose)
            if self._is_open(dock_id):
                on_error(message, index)

        return self._start(task, label, list(steps), on_step=_delivered, on_error=_failed,
                           on_done=on_done, **submit_kwargs)

    def _start(self, task: _DockTask, label: str, steps: List[tuple], *,
               on_step: Callable[[object, int], None], on_error: Callable[[str, int], None],
               on_done: Optional[Callable[[object], None]], **submit_kwargs) -> int:
        """The one end of every dock task. Whatever state its job ends in --
        done, failed, Cancelled or Superseded -- the job's `on_done` lands
        the task if no step did, runs the caller's `on_done(record)`, and
        then lets the dock settle (#1097). Whether a result is delivered is
        the step callbacks' business; that the task ends is this one's."""

        def _done(record):
            task.land()
            try:
                if on_done is not None:
                    on_done(record)
            finally:
                task.settle()

        return self._runner.submit(label, steps, slot_key=task.slot_key,
                                   on_step=on_step, on_error=on_error, on_done=_done,
                                   **submit_kwargs)

    def count_in_flight(self, purpose: DockTaskPurpose) -> int:
        """How many tasks of an additive `purpose` (curves, Tab cache write)
        have not landed yet, over every dock (#731)."""
        prefix = f"dock:{purpose}:"
        return sum(1 for slots in self._additive_slots.values()
                   for slot_key in slots if slot_key.startswith(prefix))

    def cancel(self, dock_id: str) -> None:
        """Stops every task still running for a dock that is being closed --
        its result-set reads included. A dock closed while unsettled never
        settles, except one whose work already failed: a failed open closes
        its own tab, and that is the last word on it -- its failed
        `DockSettled` is reported now, so a Benchmark still counts it."""
        for purpose in _PURPOSES:
            if not purpose.additive:
                self._runner.cancel_slot(_slot_key(dock_id, purpose))
        for slot_key in self._additive_slots.pop(dock_id, set()):
            self._runner.cancel_slot(slot_key)
        self._settling.pop(dock_id, None)
        self._newest.pop(dock_id, None)
        self._channel_tasks.pop(dock_id, None)
        if dock_id in self._failed:
            self._failed.discard(dock_id)
            self._report(DockSettled(dock_id, failed=True))

    # ---- one task's slot --------------------------------------------------
    def _claim(self, dock_id: str, purpose: DockTaskPurpose,
               channels: FrozenSet[Hashable]) -> _DockTask:
        """A new task of `purpose` on `dock_id` computing `channels`: the slot
        it runs in, its place in each channel's order of computes, and the
        two moments of its end (`_DockTask`)."""
        if purpose not in _PURPOSES:
            raise ValueError(f"unknown dock task purpose {purpose!r}; expected one of "
                             f"{[str(known) for known in _PURPOSES]}")

        slot_key = _slot_key(dock_id, purpose)
        task_number = next(self._task_numbers)
        if purpose.additive:
            slot_key = f"{slot_key}:{task_number}"
            self._additive_slots.setdefault(dock_id, set()).add(slot_key)
        if purpose.settling:
            self._settling.setdefault(dock_id, {})[slot_key] = task_number
        leave_order = self._order_channels(dock_id, task_number, slot_key, channels)

        def release():
            slots = self._additive_slots.get(dock_id)
            if slots is not None:
                slots.discard(slot_key)
                if not slots:
                    del self._additive_slots[dock_id]

        return _DockTask(slot_key, release=release, leave_order=leave_order,
                         settle=lambda: self._settle_slot(dock_id, slot_key, task_number))

    def _settle_slot(self, dock_id: str, slot_key: str, task_number: int) -> None:
        """The task `task_number` no longer holds `dock_id` unsettled; the
        dock settles when it was the last one."""
        settling = self._settling.get(dock_id)
        if settling is None or settling.get(slot_key) != task_number:
            return
        del settling[slot_key]
        if settling:
            return
        del self._settling[dock_id]
        failed = dock_id in self._failed
        self._failed.discard(dock_id)
        if self._is_open(dock_id):
            self._report(DockSettled(dock_id, failed=failed))

    # ---- the order of a channel's computes ---------------------------------
    def _order_channels(self, dock_id: str, task_number: int, slot_key: str,
                        channels: FrozenSet[Hashable]) -> Callable[[], FrozenSet[Hashable]]:
        """Make task `task_number` the newest compute of each of `channels`
        on `dock_id`; an older task every channel of which a newer one now
        computes stops holding the dock unsettled. Returns what the task asks
        as it lands: which of its channels a newer task computes -- after
        which it is out of the order."""
        if not channels:
            return frozenset
        newest = self._newest.setdefault(dock_id, {})
        for channel in channels:
            newest[channel] = task_number
        tasks = self._channel_tasks.setdefault(dock_id, {})
        tasks[task_number] = (slot_key, channels)
        for older_number, (older_slot, older_channels) in list(tasks.items()):
            if older_number != task_number and all(newest.get(c) != older_number for c in older_channels):
                self._settle_slot(dock_id, older_slot, older_number)

        def leave_order() -> FrozenSet[Hashable]:
            newest_now = self._newest.get(dock_id, {})
            superseded = frozenset(c for c in channels if newest_now.get(c) != task_number)
            for channel in channels - superseded:
                del newest_now[channel]
            in_flight = self._channel_tasks.get(dock_id)
            if in_flight is not None:
                in_flight.pop(task_number, None)
            return superseded

        return leave_order

    def _report(self, settled: DockSettled) -> None:
        for watcher in list(self._settled_watchers):
            watcher(settled)

    def _note_failed_task(self, dock_id: str, purpose: DockTaskPurpose) -> None:
        if purpose.settling:
            self.note_failure(dock_id)
