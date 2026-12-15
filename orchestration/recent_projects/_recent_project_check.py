"""The background existence check behind both recent lists."""

from __future__ import annotations

from typing import Callable, Iterable, TYPE_CHECKING

from core.jobs import job_step
from io_modules.recent_projects import read_project_exists

if TYPE_CHECKING:
    from orchestration.job_owner import JobOwner, WorkKind


def run_recent_project_check(owner: JobOwner, kind: WorkKind, paths: Iterable[str], *,
                             on_checked: Callable[[str, bool], None]) -> None:
    """
    Checks each path off the GUI thread as `owner`'s work of `kind`;
    `on_checked(path, exists)` runs per path.

    `kind` belongs to the caller: a newer check of the same list replaces the
    one still running, while the two lists never cancel each other.
    """
    steps = [job_step(f"Check recent project {path}", read_project_exists, path) for path in paths]
    if not steps:
        return
    owner.run(
        kind, "Check recent projects exist", steps,
        lane="interactive",
        quiet=True,
        on_step=lambda payload, _index: on_checked(*payload),
    )
