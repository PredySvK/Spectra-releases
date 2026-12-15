"""
OpenGraphs -- a change that reaches every open graph at once: a units or X
axis unit change, the graph performance settings, Band RMS, the Highlight and
Track table opacities, the Data Pool's metadata changing under the curves --
and the display rebuild of the graph in front after its ribbon tab changed.

Each graph does its own steps (`GraphDock`); this only says which graphs
hear the change, and tells the Evaluation table when the units change with
them. The Workspace keeps the public names and delegates here.
"""

from typing import Any, Callable, List, Optional

from gui.workspace.graph_dock import GraphDock
from view_models.analysis_kinds import resolve_analysis_kind


class OpenGraphs:
    """
    The open graphs of one tab widget, for a change every one of them hears.

    Public interface
        `forget_curve_metadata`, `toggle_band_rms_cursors`,
        `apply_highlight_opacity`, `apply_track_table_opacity`,
        `apply_graph_performance_settings`, `replot_time_docks_for_unit_change`,
        `replot_docks_for_x_axis_unit_change`,
        `rebuild_active_dock_display_settings`.

    Takes the application context (the Band RMS flag), the open graphs, the
    tab in front and the Evaluation card -- asked for at each change, since
    the card is bound to the Workspace after it is built (§1.79).
    """

    def __init__(self, app_context, *, open_docks: Callable[[], List[GraphDock]],
                 current_tab: Callable[[], Any], evaluation_card: Callable[[], Any]):
        self._context = app_context
        self._open_docks = open_docks
        self._current_tab = current_tab
        self._evaluation_card = evaluation_card

    def forget_curve_metadata(self) -> None:
        """The Data Pool changed: every open graph reads its curves' metadata anew,
        so a Cursor Box or Track table never shows a value the pool no longer has
        (a Test setup assignment, cursors §1.261 point 9)."""
        for dock in self._open_docks():
            dock.forget_curve_metadata()

    def toggle_band_rms_cursors(self, enabled: bool) -> None:
        """Band RMS is one app-level flag for every spectrum; a graph that holds
        none has nothing to show and says nothing."""
        self._context.band_rms_cursors_enabled = bool(enabled)
        for dock in self._open_docks():
            dock.refresh_band_rms_cursors()

    def apply_highlight_opacity(self) -> None:
        """Update already highlighted curves in every open graph."""
        for dock in self._open_docks():
            dock.refresh_highlight()

    def apply_track_table_opacity(self) -> None:
        """Repaint the Track table's background in every open graph."""
        for dock in self._open_docks():
            dock.refresh_track_cursor()

    def rebuild_active_dock_display_settings(self, expected_kind: Optional[str] = None) -> None:
        """
        Instantly re-scales the active dock's display format / amplitude / scale (< 1 ms),
        without background worker jobs or DSP recomputation.

        The dock reads its own settings (`_display_settings`, #833); a ribbon
        tab that changed only says so. A dock whose Block kind has no
        `display_only_params` has nothing to rebuild.
        """
        dock = self._current_tab()
        if not isinstance(dock, GraphDock):
            return
        if expected_kind is not None and dock.analysis_kind != expected_kind:
            return
        if not resolve_analysis_kind(dock.analysis_kind).display_only_params:
            return
        dock.rebuild_with_display_settings()

    def apply_graph_performance_settings(self) -> None:
        """
        Asks every open dock for the same clip / downsample sweep a resize runs
        (#665 C27). Nothing is applied here: the point-count rule and the
        PlotDataItem calls live in GraphDock.apply_viewport_clipping.
        """
        for dock in self._open_docks():
            dock.apply_viewport_clipping()

    def replot_time_docks_for_unit_change(self) -> None:
        """
        Tells every open dock the global units changed -- each one does its
        own steps (``GraphDock.apply_unit_preferences``: display prefixes,
        the ADR §1.89 rebuild from ``y_raw``, the Cursor Box) -- and the
        Evaluation table with them.

        Lives here so the Settings window no longer walks
        main_window.workspace_tabs and replaces time records itself.
        """
        for dock in self._open_docks():
            dock.apply_unit_preferences()
        self._tell_evaluation_card_units_changed()

    def replot_docks_for_x_axis_unit_change(self) -> None:
        """
        Redraws every open dock -- graphs and spectrograms alike -- for a
        changed global X axis unit (issue #459), and the Evaluation table's
        "at X" with them. A display rescale only: no model is rebuilt, a dock
        opened later simply draws in the new unit from its first curve on.
        """
        for dock in self._open_docks():
            dock.apply_x_axis_unit()
        self._tell_evaluation_card_units_changed()

    def _tell_evaluation_card_units_changed(self) -> None:
        panel = self._evaluation_card()
        if panel is not None:
            panel.on_units_changed()
