"""The one order of a Save As: settle, read, plan, ask, copy, save."""

from typing import Callable, Optional, Protocol

from core.jobs import STOPPED_STATES, JobRecord, JobState, job_step
from io_modules.project_folder import ProjectFolderListing, read_project_folder_listing
from io_modules.result_cache import copy_result_sets, remove_result_sets
from orchestration.job_owner import JobOwner, WorkKind
from session.project import ProjectSession
from session.project_folder import ProjectFolderCopy, ProjectFolderListingRequest

from ._copy import ProjectFolderCopyOutcome, run_project_folder_copy

# Reading what lies in the folders; its `on_done` closes the progress even
# once its owner ended.
PROJECT_FOLDER_LISTING = WorkKind("Save As listing", replaces=False, settles=True)

_CANCELLED = "PROJECT: Save As cancelled; the project was not saved."
_PROJECT_CHANGED = ("PROJECT: Save As stopped -- another project was opened while it waited; "
                    "nothing was saved.")


class SaveAsSteps(Protocol):
    """What a Save As needs from the window; the GUI handler implements it."""

    def finish_tab_cache_writes(self) -> bool:
        """
        Lets Tab cache writes still running land, so the copy sees them (ADR
        §1.178), with the window blocked as a Save does (§1.137). False when
        the project open at the click is no longer the open one (NEW-3).
        """

    def show_listing_progress(self, job_id: int) -> None:
        """Modal progress while the folders are read; its Cancel cancels `job_id`."""

    def close_listing_progress(self) -> None: ...

    def when_no_dialog(self, action: Callable[[], None]) -> None:
        """
        Runs `action` -- what the listing's end asks or reports -- once no
        modal dialog is open, while the project of the click is open
        (background-work §1.412 b.9).
        """

    def ask_keep_result_sets(self, copy: ProjectFolderCopy) -> Optional[bool]:
        """True to copy the result sets, False to leave them out, None to cancel."""

    def show_copy_progress(self, job_id: int) -> None:
        """Modal progress for a copy still running; its Cancel cancels `job_id`."""

    def close_copy_progress(self) -> None: ...

    def report_save_failure(self, error) -> None: ...

    def log(self, message: str) -> None: ...


def run_save_as(steps: SaveAsSteps, session: ProjectSession, owner: JobOwner,
                project_path: str) -> bool:
    """
    Saves the open project under `project_path`, taking its Project folder
    along when that is another folder. Returns True when the project was
    saved by the time this returns; a Save As still reading or copying
    returns False and ends through the steps.

    All or nothing: a refused folder, a cancelled question, a failed or
    cancelled read or copy leave the session on the project it started from
    and no project file in the destination. Into another folder, what lies
    in the folders is read on a background job first -- sizing the result
    sets grows with the project (§1.253) -- and the large copies (result
    sets, scan caches, Tab cache) run on another; with only the workbooks to
    copy they are copied on the calling thread -- two small files (§1.137).
    Both jobs run under `owner`, the project's as it was at the click.
    Whatever fails before the project file is written counts, not just a disk
    error; whatever fails after it is a warning in the log (§1.251).
    """
    if not steps.finish_tab_cache_writes():
        steps.log(_PROJECT_CHANGED)
        return False
    try:
        request = session.build_project_folder_listing_request(project_path)
        if not request.moves_folder:
            copy = session.build_project_folder_copy(request)
            _copy_workbooks_and_save(session, copy)
    except Exception as error:      # noqa: BLE001 -- any failure before the write (§1.251)
        steps.report_save_failure(error)
        return False

    if not request.moves_folder:
        _report_saved(steps, copy)
        return True

    saved = []
    ended = []      # the listing is over: its progress is not shown any more

    def listed(listing: Optional[ProjectFolderListing], record: JobRecord) -> None:
        ended.append(True)
        steps.close_listing_progress()
        steps.when_no_dialog(lambda: _after_listing(listing, record))

    def _after_listing(listing: Optional[ProjectFolderListing], record: JobRecord) -> None:
        if listing is None:
            if record.state in STOPPED_STATES:
                steps.log(_CANCELLED)
            else:
                steps.report_save_failure(
                    "; ".join(str(error) for error in record.errors)
                    or "The project folder could not be read.")
            saved.append(False)
            return
        saved.append(_save_as_from_listing(steps, session, owner, request, listing))

    job_id = _run_project_folder_listing(owner, request, on_done=listed)
    if not ended:
        steps.show_listing_progress(job_id)
    return bool(saved and saved[0])


def _run_project_folder_listing(
        owner: JobOwner, request: ProjectFolderListingRequest, *,
        on_done: Callable[[Optional[ProjectFolderListing], JobRecord], None]) -> int:
    """Reads the `ProjectFolderListing` on a background job; `on_done` gets None unless it was read."""
    listings = []

    def finished(record: JobRecord) -> None:
        listing = listings[0] if record.state is JobState.DONE and listings else None
        on_done(listing, record)

    return owner.run(
        PROJECT_FOLDER_LISTING, "Save As: read project folder",
        [job_step("Reading the project folder", read_project_folder_listing,
                  request.source_path, request.project_path, request.result_set_files)],
        lane="interactive",
        max_parallel=1,
        cancel_token_keyword="cancel_token",
        on_step=lambda listing, _index: listings.append(listing),
        on_done=finished,
    )


def _save_as_from_listing(steps: SaveAsSteps, session: ProjectSession, owner: JobOwner,
                          request: ProjectFolderListingRequest,
                          listing: ProjectFolderListing) -> bool:
    """Plan, ask, copy, save -- once the folders are read. True when saved by the time it returns."""
    try:
        copy = session.build_project_folder_copy(request, listing)
        if copy.relabels:
            keep = steps.ask_keep_result_sets(copy)
            if keep is None:
                return False
            if not keep:
                copy = session.build_project_folder_copy(request, listing, keep_result_sets=False)
        if not copy.copies:
            _copy_workbooks_and_save(session, copy)
    except Exception as error:      # noqa: BLE001 -- any failure before the write (§1.251)
        steps.report_save_failure(error)
        return False

    if not copy.copies:
        _report_saved(steps, copy)
        return True

    outcome = []

    def done(result: ProjectFolderCopyOutcome):
        outcome.append(result)
        steps.close_copy_progress()
        if result.saved:
            _report_saved(steps, copy)
        elif result.cancelled:
            steps.log(_CANCELLED)
        else:
            steps.report_save_failure(result.error or "The results could not be copied.")

    job_id = run_project_folder_copy(owner, session, copy, on_done=done)
    if not outcome:
        steps.show_copy_progress(job_id)
    return bool(outcome and outcome[0].saved)


def _copy_workbooks_and_save(session: ProjectSession, copy: ProjectFolderCopy) -> None:
    created = copy_result_sets(list(copy.workbook_copies))
    try:
        session.save_as(copy.project_path, folder_copy=copy)
    except Exception:
        remove_result_sets(created)
        raise


def _report_saved(steps: SaveAsSteps, copy: ProjectFolderCopy) -> None:
    for path in copy.kept_workbooks:
        steps.log(f"WARNING: {path} was already in the new folder and was kept; "
                  "the project's own copy was not taken along.")
    steps.log(f"PROJECT: Saved {copy.project_path}")
