"""The background channel_pairing.xlsx read behind project open and the schema editor."""

from __future__ import annotations

from typing import Callable, TYPE_CHECKING

from core.jobs import job_step
from io_modules.channel_pairing import read_project_channel_pairing
from orchestration.job_owner import WorkKind

if TYPE_CHECKING:
    from orchestration.job_owner import JobOwner

# One read of channel_pairing.xlsx per purpose: a newer read for the same
# purpose replaces the older, the other purpose's stays.
_PAIRING_READS = {
    "open": WorkKind("channel pairing read for open", replaces=True),
    "editor": WorkKind("channel pairing read for the Metadata Editor", replaces=True),
}


def run_channel_pairing_read(session, owner: JobOwner, purpose: str,
                             on_read: Callable[[list, list], None]) -> None:
    """Read the open project's channel_pairing.xlsx as `owner`'s work (#513).

    `owner` is the Job owner of the project as opened: `on_read(pairs,
    warnings)` runs on the GUI thread only while that project is still the
    open one -- a New or an Open meanwhile, of the same file too, drops it (AS06).
    """
    owner.run(
        _PAIRING_READS[purpose], "Read channel pairing",
        [job_step("Read", read_project_channel_pairing, session.path)],
        lane="interactive", quiet=True, on_step=lambda result, _index: on_read(*result),
    )
