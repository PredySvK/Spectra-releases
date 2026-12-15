"""
Whether the result sets the open tabs miss are back on disk, looked at on a
worker, and bringing back those that are (dock §1.413 b.4).

A result set's file belongs to the project, not to the Data Pool, so no scan
says it came back: the check is started when it may have -- the window is
active again (the file was put back outside the application), the Data Pool
let files in or found Missing measurements on disk again (a disk is back), a
Batch run finished (an overwrite wrote the set's folder again).
"""

from __future__ import annotations

from typing import Callable, Dict, Iterable, Mapping, Sequence, Set

from core.jobs import job_step
from io_modules.result_cache import find_missing_result_set_files
from orchestration.dock_tasks import DockTasks
from orchestration.job_owner import REQUEST_FINISHED, JobOwner, WorkKind

MISSING_RESULT_SET_CHECK = WorkKind("Missing result set check", replaces=True)


class MissingResultSetCheck:
    """
    Looks, on a worker, whether the files of the result sets each open tab
    misses are on disk again, and brings back those that are, as a request
    of the tab (`DockTasks.open_request`): a tab closed meanwhile gets
    nothing. A start while a tab is looked for begins its look again -- the
    file may have come back since the older look stat'ed it --, unless it is
    reading the sets already.

    Bringing back reads the sets and may ask the curve-limit question, so it
    waits until no modal dialog is open (`JobOwner.when_no_dialog`,
    background-work §1.412 b.9). A set the user declined there is not
    offered again while it stays missing: the next look would ask the same
    question at every start. A tab closed forgets what it declined
    (`forget`): a reopened tab of the same id asks again.

    Ports: `missing_result_sets()` gives each open tab's missing sets (dock
    id -> ids); `result_set_files(ids)` the file of each of those the
    project knows (a set it does not know is not looked for);
    `bring_back(dock_id, ids)` reads them onto the tab and says False when
    the user declined; `find_missing(paths)` is the I/O floor's stat,
    handed in by tests as a fake disk.
    """

    def __init__(self, dock_tasks: DockTasks, *,
                 missing_result_sets: Callable[[], Mapping[str, Sequence[str]]],
                 result_set_files: Callable[[Iterable[str]], Mapping[str, str]],
                 bring_back: Callable[[str, Sequence[str]], bool],
                 find_missing: Callable[[Iterable[str]], Iterable[str]] = find_missing_result_set_files):
        self._dock_tasks = dock_tasks
        self._missing_result_sets = missing_result_sets
        self._result_set_files = result_set_files
        self._bring_back = bring_back
        self._find_missing = find_missing
        # dock id -> the request looking for its sets now.
        self._looking: Dict[str, JobOwner] = {}
        # Tabs whose sets are being read back now (the question may be open).
        self._bringing: Set[str] = set()
        # dock id -> sets the user declined to read back, while still missing.
        self._declined: Dict[str, Set[str]] = {}

    def start(self) -> None:
        """Looks for the files of what each open tab misses now."""
        missing = {dock_id: tuple(ids) for dock_id, ids in self._missing_result_sets().items() if ids}
        self._declined = {dock_id: declined & set(missing[dock_id])
                          for dock_id, declined in self._declined.items() if dock_id in missing}
        for dock_id, ids in missing.items():
            if dock_id in self._bringing:
                continue
            looking = self._looking.pop(dock_id, None)
            if looking is not None:
                looking.end(REQUEST_FINISHED)
            offered = [ref_id for ref_id in ids if ref_id not in self._declined.get(dock_id, ())]
            files = self._result_set_files(offered)
            if files:
                self._look(dock_id, dict(files))

    def forget(self, dock_id: str) -> None:
        """The tab ``dock_id`` closed: what it declined and looked for goes."""
        self._declined.pop(dock_id, None)
        looking = self._looking.pop(dock_id, None)
        if looking is not None:
            looking.end(REQUEST_FINISHED)

    def _look(self, dock_id: str, files: Dict[str, str]) -> None:
        request = self._dock_tasks.open_request(dock_id, "Missing result sets")
        if request is None:
            return
        self._looking[dock_id] = request
        back: list = []

        def _found(gone, _index) -> None:
            gone = set(gone)
            back.extend(ref_id for ref_id, path in files.items() if path not in gone)

        def _done(_record) -> None:
            if not back:
                request.end(REQUEST_FINISHED)
                if self._looking.get(dock_id) is request:
                    del self._looking[dock_id]
                return
            request.when_no_dialog(lambda: self._bring(request, dock_id, list(back)))

        request.run(MISSING_RESULT_SET_CHECK, "Looking for missing result sets",
                    [job_step("result set files", self._find_missing, tuple(files.values()))],
                    lane="interactive", quiet=True, on_step=_found, on_done=_done)

    def _bring(self, request: JobOwner, dock_id: str, ids: Sequence[str]) -> None:
        self._bringing.add(dock_id)
        try:
            if not self._bring_back(dock_id, ids):
                self._declined.setdefault(dock_id, set()).update(ids)
        finally:
            self._bringing.discard(dock_id)
            request.end(REQUEST_FINISHED)
            if self._looking.get(dock_id) is request:
                del self._looking[dock_id]
