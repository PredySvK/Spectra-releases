# =====================================================================
# FILE: gui/handlers/result_content.py
# =====================================================================
"""
Reads checked h5 result sets into an ordinary dock's content -- the one path
by which computed results get onto a graph that is not the Filter panel's
mask (that stays gui.handlers.filter_routing.apply_active_filter_to_dock).

ARCHITECTURE_DECISIONS §1.30 / §1.31: a dock's h5 curves, its dropped channels
and its live computations all live side by side in the same PlotModel; loading
more result sets never narrows what is already there. Removing a set again goes
through unload_result_sets_from_dock, which drops exactly the traces carrying
that set's id (Trace.result_set_id) and leaves everything else alone. Membership
is Trace.result_set_id plus the dock's GraphResultSets.loaded_ids
(view_models.plot), not a second dict in the Result Pool panel.

All internal documentation strings and variable labels are standardly written
in English.
"""
from typing import Callable, Iterable, Optional

from PySide6.QtWidgets import QWidget

from orchestration.dock_tasks import DockTasks
from view_models.plot import build_stored_curve_arguments
from orchestration.result_sets import plan_result_set_load, run_result_set_load


def _append_curve_to_dock(dock, curve) -> None:
    """
    One loaded curve becomes one Trace on `dock` via dock.add_curve (#276).
    `curve` is finished: run_result_set_load already filled in where its
    measurement sits now.
    """
    dock.add_curve(**build_stored_curve_arguments(curve))


class ResultContentHandler:
    """
    Coordinates loading result sets into docks.
    """

    def __init__(self, app_context, dock_tasks: DockTasks,
                 parent_widget: Optional[QWidget] = None, *,
                 open_docks: Optional[Callable[[], Iterable]] = None,
                 refresh_and_apply_for_focused_dock: Optional[Callable[[], None]] = None):
        self.app_context = app_context
        # The workspace's: a dock's result-set read is one of its tasks (#1057).
        self.dock_tasks = dock_tasks
        self.parent_widget = parent_widget
        # Every dock open as a tab (`gui.workspace.workspace.open_docks`, bound
        # to the tab widget): a deleted set leaves all of them. None in tests
        # that never delete.
        self.open_docks = open_docks
        # FilterRoutingHandler's, late-bound by the composition root like the
        # Result Pool's (#234): a deleted set leaves the Filter panel's facets.
        self._refresh_and_apply_for_focused_dock = refresh_and_apply_for_focused_dock

    def delete_result_set(self, ref_id: str):
        """
        Deletes a result set (#1149) the way the Result Pool does after the
        user said yes: off every open graph's Graph recipe, off the project
        and the disk, saved -- the saved tabs no longer name it --, then its
        curves off every open graph -- a pending read of it included --
        exactly as if each graph had unticked it, and the Filter panel's
        facets rebuilt, since the set was one of their values. Every other
        curve stays. The one entry for both the click and an agent's delete.

        A deletion the session refuses (OSError -- a held file, a failed
        save -- or ValueError) raises with every graph and Graph recipe as
        it was. Returns the removed `ResultSetRef`.
        """
        from gui.workspace.graph_dock import GraphDock

        holders = [dock for dock in (self.open_docks() if self.open_docks is not None else ())
                   if isinstance(dock, GraphDock) and ref_id in dock.graph_recipe.result_set_ids]
        # The deletion saves the open tabs: the set leaves their Graph recipes first.
        put_back = [dock.graph_recipe.take_result_sets([ref_id]) for dock in holders]
        try:
            removed = self.app_context.project_session.remove_result_set(ref_id)
        except BaseException:
            for undo in put_back:
                undo()
            raise
        for dock in holders:
            unload_result_sets_from_dock(dock, [ref_id])
        self.app_context.log(f"RESULT SET: '{removed.label}' deleted.")
        if self._refresh_and_apply_for_focused_dock is not None:
            self._refresh_and_apply_for_focused_dock()
        return removed

    def load_into_dock(self, dock, ref_ids: Iterable[str]) -> bool:
        """
        Reads the given result sets' curves onto `dock`, alongside whatever it
        already shows.

        Resolution (which files/channels to read) is delegated to the pure
        orchestration plan from the in-memory project -- no filter selection is
        involved, since narrowing what is shown is the Local mask's job now
        (apply_active_filter_to_dock), not this file's. Over the curve-count
        limit this asks first; the confirmed plan then goes to
        orchestration.result_sets.run_result_set_load, which owns the whole
        background run -- pending bookkeeping, plan order, error and Cancel
        cleanup, adoption of live curves (#116) and the summary line. This
        handler only draws each finished curve on the dock (#781).

        A result set already loaded onto this dock, or already queued from an
        earlier call whose read has not landed yet, is skipped -- calling this
        twice in a row with the same ids before the first read lands must not
        submit a second job or duplicate curves.

        False when the user declined the curve-limit question, True otherwise.
        """
        context = self.app_context
        session = context.project_session

        already_accounted = set(dock.content.result_sets.loaded_or_pending_ids)
        limit = context.result_content_curve_limit
        plan = plan_result_set_load(session.project, session.path, ref_ids, already_accounted, limit,
                                    analysis_kind=dock.analysis_kind)
        for message in plan.messages:
            context.log(message)
        if not plan.read_plan:
            return True

        if plan.over_limit:
            from PySide6.QtWidgets import QMessageBox

            choice = QMessageBox.question(
                self.parent_widget, "Load many curves?",
                f"This will read up to {plan.estimated_curves} curve(s), more than the configured "
                f"limit of {limit}.\n\nLoad anyway?",
            )
            if choice != QMessageBox.StandardButton.Yes:
                context.log("SYSTEM: Load Result Sets cancelled -- over the curve-count limit.")
                return False

        # The user's decision: the tab's Graph recipe holds the sets now (dock §1.413).
        dock.graph_recipe.add_result_sets(item.result_set_id for item in plan.read_plan)
        run_result_set_load(
            plan, session, self.dock_tasks, dock_id=dock.dock_id,
            result_sets=dock.content.result_sets,
            # The run calls back only while the dock's tab is open.
            draw_curve=lambda curve: _append_curve_to_dock(dock, curve),
            on_message=context.log,
        )
        return True


def unload_result_sets_from_dock(dock, ref_ids: Iterable[str]) -> None:
    """
    Removes every curve read from the given result sets off `dock` -- the one
    path h5 content leaves a dock by, the mirror of ResultContentHandler.load_into_dock.

    Unloads `ref_ids` from the dock's GraphResultSets (GraphResultSets.unload),
    which drops the traces whose result_set_id is in `ref_ids` off GraphContent
    and recomputes the pen slots,
    the plotted descriptors and the Local mask from scratch. If nothing is
    left, the canvas is emptied outright (dock.clear_plot()) rather than
    rendered half-drawn -- GraphContent itself has no notion of "clear the
    canvas", only of holding curves or not. A curve with no result_set_id --
    a dropped channel, a live compute, a curve off a measurement -- is
    never touched. Pens are not reassigned: a pen is fixed when its curve is
    built and removing other curves does not recolour what stays
   .

    Any of `ref_ids` still queued for a read (ResultContentHandler.load_into_dock
    submitted a job but it has not landed) is dropped from the pending set too,
    so that read's landing in run_result_set_load sees it as no longer pending
    and discards the curves instead of adding them back after the user already
    unticked it.
    """
    ref_ids = list(ref_ids)
    dock.graph_recipe.remove_result_sets(ref_ids)
    if dock.content.result_sets.unload(ref_ids):
        dock.clear_plot()
