# =====================================================================
# FILE: gui/handlers/selection_drop.py
# =====================================================================
"""
Draws a Selection (#465): a double click on it in the Selections tab or a drop
on a graph / the Home Workspace.

The Selection is expanded once, on the job runner, into the same channel drop
descriptors a Data Pool drag carries; they then go through the one drop router
(`Workspace.route_channel_drop`) or open a new tab, so mixed types are settled
where they always were. Nothing here keeps a link to the Selection: editing it
later leaves the graph as it is.

Each draw is a request of its own Job owner (background-work §1.412): below
the tab it was dropped on, so a tab closed meanwhile gets nothing of it
(AS05/S08-1); below the project as opened for a new tab from the Home
Workspace, so a New or Open meanwhile drops it. Two draws never cancel each
other (S08-2).
"""
from PySide6.QtWidgets import QMessageBox

from core.jobs import job_step
from orchestration.channel_drop import resolve_dropped_channels
from orchestration.job_owner import REQUEST_FINISHED, JobOwnerLevel, WorkKind
from selection.measurement_selection import build_channel_drop_descriptors, resolve
from selection.source_facets import all_pool_sources

__all__ = ["SelectionDropHandler", "CONFIRM_CHANNEL_COUNT"]

# More channels than this ask before anything is drawn.
CONFIRM_CHANNEL_COUNT = 50

# Expanding a Selection for one draw: a second draw is another request, never
# a newer version of the first.
EXPAND_SELECTION = WorkKind("expand_selection", replaces=False)


def _expand(selection, sources, schema, session, runs) -> list:
    """The Selection's channels as drop descriptors, off the GUI thread."""
    location = session.source_location
    files = {}
    for run in runs:
        entry = location.entry_for_run(run)
        if entry is not None:
            files[entry.id] = (run.file_path, run.file_name)
    return build_channel_drop_descriptors(resolve(selection, sources, schema), files)


class SelectionDropHandler:
    """
    `project_jobs` (`ProjectJobOwner`) owns a draw on the Home Workspace,
    `dock_tasks` (`DockTasks`) the tab a draw on a graph is a request of.
    """

    def __init__(self, app_context, project_jobs, dock_tasks, workspace, confirm=None):
        self._context = app_context
        self._project_jobs = project_jobs
        self._dock_tasks = dock_tasks
        self._workspace = workspace
        self._confirm = confirm or self._ask

    def draw(self, name: str, dock=None) -> None:
        """Expand Selection `name` and draw it on `dock`, or open a new tab when `dock` is None."""
        context = self._context
        session = context.project_session
        selection = session.find_selection(name)
        if selection is None:
            return
        label = f"Expand Selection '{name}'"
        if dock is None:
            request = self._project_jobs.current.open(JobOwnerLevel.REQUEST, label)
        else:
            request = self._dock_tasks.open_request(dock.dock_id, label)
        if request is None:
            return
        asking = []     # the "Draw them all?" this request still waits to ask
        request.run(
            EXPAND_SELECTION, label,
            [job_step("Expand", _expand, selection, all_pool_sources(session.project),
                      context.pool.schema().master, session, list(context.pool.loaded_runs))],
            lane="interactive", quiet=True,
            on_step=lambda descriptors, _index: self._land(request, name, dock, descriptors, asking),
            # A request still asking "Draw them all?" ends with its answer.
            on_done=lambda _record: None if asking else request.end(REQUEST_FINISHED),
        )

    def _land(self, request, name: str, dock, descriptors: list, asking: list) -> None:
        context = self._context
        if not descriptors:
            context.log(f"WARNING: Selection '{name}' has no channel in the Data Pool to draw.")
            return
        if len(descriptors) > CONFIRM_CHANNEL_COUNT:
            # Asked through the request's owner, not from the callback: never
            # under another dialog, and not at all once the target is gone
            # (background-work §1.412 b.9).
            asking.append(request)
            request.when_no_dialog(lambda: self._ask_then_draw(request, name, dock, descriptors))
            return
        self._draw(name, dock, descriptors)

    def _ask_then_draw(self, request, name: str, dock, descriptors: list) -> None:
        try:
            if not self._confirm(name, len(descriptors)):
                return
            # The question's own event loop may have closed the target tab or
            # replaced the project meanwhile (background-work §1.412 b.5).
            if request.is_ended:
                return
            self._draw(name, dock, descriptors)
        finally:
            request.end(REQUEST_FINISHED)

    def _draw(self, name: str, dock, descriptors: list) -> None:
        context = self._context
        if dock is None:
            channels = resolve_dropped_channels(descriptors, context.pool.run_lookup, context.log)
            self._workspace.open_channels_tab(
                [channel.row for channel in channels], what=f"Selection '{name}'")
        else:
            self._workspace.route_channel_drop(
                dock, descriptors, what=f"Selection '{name}'")

    @staticmethod
    def _ask(name: str, count: int) -> bool:
        return QMessageBox.question(
            None, "Draw Selection", f"Selection '{name}' has {count} channels. Draw them all?",
        ) == QMessageBox.Yes
