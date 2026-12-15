"""
Which measurements of the Data Pool are Missing measurements, found on a worker.

The pool remembers the answer (`DataPool.missing_paths`) so no redraw of the
Data Pool tree touches the disk; this module decides when the answer is worked
out again and what a run that lands late may still do. One stat
per measurement grows with the pool and with a slow drive, so it is work of
the project's Job owner, never a call on the caller's thread.

Started after a project's pool snapshot is restored and after every ingest
finishes (`PoolIngestUseCase`). Only the newest run writes: the owner delivers
nothing of a replaced run, nor of any run once the project was replaced
(background-work §1.412).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from core.jobs import JobState, job_step
from io_modules.measurement_files import find_missing_files
from orchestration.job_owner import JobOwner, WorkKind

MISSING_CHECK = WorkKind("Missing measurement check", replaces=True)


@dataclass(frozen=True)
class MissingCheckOutcome:
    """What a finished check found, and what the shell should log about it."""

    missing_paths: frozenset
    log_messages: Tuple[str, ...] = ()
    # The measurements that were Missing before this check and are on disk again.
    returned_paths: frozenset = frozenset()


class MissingMeasurementCheck:
    """
    Runs the existence check of the pool's measurements, one run at a time,
    as the work of `owner` -- the project as opened: a project swap builds
    the next check.

    `find_missing(paths) -> paths not on disk` is the I/O floor's function by
    default; tests hand in a fake disk. `on_checked` hears every run that
    wrote its result into the pool, after it did.
    """

    def __init__(self, pool, owner: JobOwner, *,
                 find_missing: Callable = find_missing_files,
                 on_checked: Optional[Callable[[MissingCheckOutcome], None]] = None):
        self._pool = pool
        self._owner = owner
        self._find_missing = find_missing
        self._on_checked = on_checked
        # The project-open warning is owed until a run started after that open
        # finishes; a newer run (an ingest landing first) inherits the debt.
        self._warning_owed = False

    def start(self, *, after_project_open: bool = False) -> Optional[int]:
        """Checks every measurement the pool holds now, on a worker."""
        if after_project_open:
            self._warning_owed = True
        found = {"paths": None}
        paths = tuple(run_index.file_path for run_index in self._pool.loaded_runs)

        def _on_done(record) -> None:
            if record.state is not JobState.DONE or found["paths"] is None:
                # A failed check owes nothing to a later, unrelated scan.
                self._warning_owed = False
                return
            self._finish(found["paths"])

        return self._owner.run(
            MISSING_CHECK, "Checking Data Pool files",
            [job_step("measurement files", self._find_missing, paths)],
            lane="batch", max_parallel=1, quiet=True,
            on_step=lambda missing, _index: found.update(paths=missing),
            on_done=_on_done,
        )

    def _finish(self, missing) -> None:
        before = frozenset(self._pool.missing_paths)
        self._pool.set_missing_paths(missing)
        gone = len(self._pool.missing_paths)
        messages: Tuple[str, ...] = ()
        if self._warning_owed and gone:
            messages = (
                f"WARNING: {gone} measurement(s) are not on disk where the project "
                f"expects them. They are marked in the Data Pool; right-click one to locate it.",
            )
        self._warning_owed = False
        if self._on_checked is not None:
            self._on_checked(MissingCheckOutcome(self._pool.missing_paths, messages,
                                                 before - frozenset(self._pool.missing_paths)))
