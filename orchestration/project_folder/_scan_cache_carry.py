"""The first save of an Untitled project: its scan caches move in on a background job."""

from typing import Callable, Sequence

from core.jobs import job_step
from core.project_model import DataRoot
from io_modules.project_store import adopt_untitled_scan_caches
from orchestration.job_owner import JobOwner, WorkKind

# Moving the scan caches in: each carry adds, none replaces another.
SCAN_CACHE_CARRY = WorkKind("scan cache carry", replaces=False)


def run_untitled_scan_cache_carry(owner: JobOwner, project_path: str,
                                  data_roots: Sequence[DataRoot], *,
                                  on_warning: Callable[[str], None]) -> int:
    """
    Moves the scan caches built while the project was Untitled into its own
    `cache/scan/`, off the GUI thread, under `owner` -- the application's:
    the move outlives the project it was made for; returns the job id.

    Never part of the save: a scan cache is rebuilt by the next scan, so one
    that cannot be moved costs time, not data -- `on_warning` gets one line
    for the log, on the thread that called this.
    """
    def carry() -> str:
        try:
            adopt_untitled_scan_caches(project_path, list(data_roots))
        except OSError as error:
            return f"WARNING: {error}"
        return ""

    def reported(warning: str, _index: int) -> None:
        if warning:
            on_warning(warning)

    return owner.run(SCAN_CACHE_CARRY, "Carry scan caches into the project folder",
                     [job_step("Carry scan caches", carry)],
                     lane="interactive", quiet=True, on_step=reported)
