# =====================================================================
# FILE: gui/workspace/workspace.py
# =====================================================================
"""
Workspace -- the holder of the central tabs: which docks are open, opening
and refreshing them, and closing them. Its public interface is listed in the
class docstring; the tab strip's own behaviour
(menu, rename, MRU, tab list) is `gui.workspace.tab_strip.TabStrip`.
"""

from typing import Any, Callable, Dict, List, Optional, Union
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QTabBar, QTabWidget, QWidget

from gui.workspace.plot_title import set_plot_title
from gui.workspace.graph_dock import GraphDock
from gui.workspace.spectrogram_dock import SpectrogramDock
from gui.workspace.tab_strip import TabStrip
from gui.workspace.workspace_dock import WorkspaceDock
from gui.handlers.companion_curves import CompanionCurvesHandler
from gui.handlers.dock_tab_label import resolve_dock_tab_label, update_dock_tab_label
from io_modules.tab_cache import write_tab_cache_file
from orchestration import tab_cache
from orchestration.channel_drop import build_channel_descriptors, resolve_dropped_channels
from orchestration.dock_tasks import PURPOSE_TAB_CACHE, DockTasks
from core.evaluation import EvaluationConfig
from core.legend_config import LegendConfig
from gui.workspace.open_tabs import OpenTabs
from signal_processing.result_blocks import TrackingScratch
from view_models.plot import MovedRuns, resolve_moved_run
from view_models.tab_label import TabLabel, build_tab_label, build_tab_source
from view_models.analysis_kinds import (
    ANALYSIS_MODE_PROJECT, ANALYSIS_ORDERS, ANALYSIS_OVERALL_LEVEL, ANALYSIS_SPECTROGRAM, ANALYSIS_SPECTRUM,
    SKIP_IMPORTED, resolve_open_plan,
    resolve_analysis_kind, resolve_analysis_mode,
)

HOME_TAB_TITLE = "Home Workspace"

def build_dock_tasks(job_runner, tab_widget) -> DockTasks:
    """
    The one `DockTasks` of the docks in `tab_widget`: a result is
    wanted while its dock is still a tab there. A module-level function, like
    `find_dock_by_id`, so the composition root can build it before Workspace
    and hand the same one to `ResultContentHandler` -- a result-set read is a
    task of its dock too (#1057).
    """
    return DockTasks(job_runner, is_open=lambda dock_id: find_dock_by_id(tab_widget, dock_id) is not None)


def find_dock_by_id(tab_widget, dock_id: str):
    """
    Locates the dock that requested a computation, wherever it sits now.

    Results come back seconds after the request, so the tab the user is
    looking at is not necessarily the one that asked. Returns None when the
    dock has been closed in the meantime, in which case the result is simply
    dropped rather than drawn somewhere it does not belong.

    A module-level function (rather than only a Workspace method) so
    gui.handlers.result_content.ResultContentHandler can be handed a
    dock-lookup callable bound to `main_window.workspace_tabs` before
    Workspace itself exists -- the tab
    widget is created and never replaced well before Workspace is.
    """
    if not dock_id:
        return None

    for idx in range(tab_widget.count()):
        widget = tab_widget.widget(idx)
        if isinstance(widget, WorkspaceDock) and widget.dock_id == dock_id:
            return widget
        # Docks nested inside a container tab still have to be reachable.
        for child in widget.findChildren(QWidget):
            if isinstance(child, WorkspaceDock) and child.dock_id == dock_id:
                return child
    return None


class Workspace:
    """
    The central tab area as one object: which analysis docks are open, what
    each of them is computing, and where a result that arrives seconds later
    is allowed to land.

    Public interface (#251). Every other method of this class is internal: callers outside, tests included, drive the names
    below. (What a tab's Save recipe is while it is a "Missing" placeholder is
    kept by `open_tabs`, not on the dock.)

    Lifecycle
        The composition root builds this after the tab widget and the
        handlers it routes to, then hands over the two collaborators that
        cannot come by constructor because they are built *from* this object:
        `bind_evaluation_card`, `bind_workspace_layout` (§1.74/§1.75). Both
        are optional -- a window without them leaves the matching calls
        no-ops -- but neither may be bound twice.

    Open and refresh a dock
        `open_channels_tab` opens the tab a Data Pool selection gets, through
        `open_channels_in_new_tab`: an empty dock that takes its channels by
        channel drop, one channel or several.
        `show_home_tab` puts the placeholder back when no tab is
        open. `refresh_active_tab`, `refresh_last_n_curves` recompute the tab
        in front: every channel the tab holds is dropped on it again.

    Ask about the docks
        `find_dock_by_id`, `open_dock_ids`, `route_channel_drop`.

    Session and settings
        `capture_open_tabs_spec`, `restore_open_tabs`
        (S6/S7), `rebuild_active_dock_display_settings`,
        `apply_graph_performance_settings`, `replot_time_docks_for_unit_change`,
        `toggle_band_rms_cursors`, `close_all_tabs`, `close_specific_tab`,
        `close_dock`. The Tools tab switches (Cursor, Pin, Highlight, Track,
        Track pin; their state is the Settings store's, ADR §1.290):
        `bind_tool_switches`, `toggle_tool_switch` (the shortcuts),
        `apply_tool_switches` (the store's reaction); `open_cursor_settings`,
        `open_track_cursor_settings`.

    Tab labels and the tab strip
        `set_tab_custom_label`, `reset_tab_label` are the one writer of a
        tab's custom label, as `close_dock` is the one way a tab ends.
        `tab_strip` (`gui.workspace.tab_strip.TabStrip`; None over a
        stand-in tab widget) is the strip's own behaviour -- menu, rename,
        MRU switching, tab list -- and goes through those two for both.

    Thread affinity
        Every method here is called on the GUI thread and touches widgets, so
        nothing on this class may be called from a worker. The one hop out is
        `dock_tasks` (`orchestration.dock_tasks.DockTasks` over the
        QtJobRunner): it runs a read on the interactive lane and applies the
        result back on the GUI thread, dropping it if the dock was closed or a
        newer task with the same purpose for the same dock has since started. A
        drop's compute -- cache lookup, read and DSP for each channel -- is one
        such task (`live_compute.run_live_compute`, ADR §1.167).

    Callback ordering
        A fresh open puts the empty dock in the tab widget, then drops its
        channels on it -- the dock exists before anything is computed for it,
        because that is what lets a late result find it by id; its first
        settled report decides whether it stays. A reopened tab goes the same
        way, its saved channels dropped with their recipes (`OpenTabs`).

    Error modes
        These methods do not raise for a condition the user can cause: a
        missing tacho, a saved channel the pool no longer holds, a read that fails, a
        ribbon action on the wrong kind of tab all log through
        `app_context.log` and leave something to look at. A freshly opened tab
        nothing landed on -- the drop accepted nothing, or every channel it
        accepted failed -- closes again with the reason in the log; a failed
        recompute keeps the curve it had (#1058). A `TypeError` from a
        wrong call *is* raised: it is a programming mistake, not a data problem.

    Test seam
        Tests build a real instance through this constructor and drive the
        names above. `tests/workspace_harness.py` is the only place allowed to
        substitute the background hop (see its module docstring).
    """

    def __init__(self, app_context, tab_widget: QTabWidget, *,
                 placeholder_graph=None,
                 filter_panel=None,
                 job_runner,
                 # The window's `build_dock_tasks`, shared with its
                 # ResultContentHandler; a test without one gets its own.
                 dock_tasks: Optional[DockTasks] = None,
                 result_content_handler=None,
                 # gui.handlers.filter_routing.FilterRoutingHandler
                 # (#234, ARCHITECTURE_DECISIONS §1.76), built by the
                 # composition root before this manager so it can be handed
                 # over by constructor. None in a window with no Filter panel
                 # and in tests that do not drive the mask -- both leave the
                 # three call sites below as no-ops.
                 filter_routing=None,
                 # The Tab cache file write; tests hand in a fake.
                 tab_cache_write=write_tab_cache_file):
        self.app_context = app_context
        self.tabs = tab_widget
        # The Home Workspace tab: never an analysis dock, so every loop over
        # `self.tabs` that means "the docks the user opened" skips it. None in
        # tests that build a bare tab widget with no placeholder in it.
        self.placeholder_graph = placeholder_graph
        # gui.filter_panel.filter_panel.FilterPanel. None in a window with no
        # Filter panel and in the routing tests, which never drive the mask --
        # the same reason `filter_routing` below is None-able.
        self.filter_panel = filter_panel
        # gui.jobs.qt_job_runner.QtJobRunner: the workspace restore and every
        # dock task run on it. Always the window's own -- a workspace never
        # builds a queue the Jobs dock cannot see.
        self.job_runner = job_runner
        # Every dock's background read goes through here: one
        # answer to "is this result still wanted?" for the whole workspace.
        self.dock_tasks = dock_tasks if dock_tasks is not None else build_dock_tasks(
            self.job_runner, self.tabs)
        # The Tab cache of every curve of every open tab: names, writes, and
        # what an Untitled project holds until its first Save.
        self.tab_cache_files = tab_cache.TabCacheFiles(
            start_write=lambda dock_id, fn, *args, on_error: self.dock_tasks.run(
                dock_id, fn, *args, purpose=PURPOSE_TAB_CACHE, on_error=on_error),
            writes_in_flight=lambda: self.dock_tasks.count_in_flight(PURPOSE_TAB_CACHE),
            project_path=self._project_path,
            saved_open_tabs=self._saved_open_tabs,
            mark_view_changed=self._mark_view_changed,
            log=lambda text: self.app_context.log(text),
            is_open=lambda dock_id: self.find_dock_by_id(dock_id) is not None,
            write_file=tab_cache_write)
        self.companion_curves = CompanionCurvesHandler(
            app_context, self.dock_tasks, self.route_channel_drop)
        # One TrackingPlan bag for every dock's compute: a click on another
        # channel of the same file (same tacho, same sweep) reuses the plan
        # instead of rebuilding it (#500, ADR §1.133).
        self.tracking_scratch = TrackingScratch()
        self.result_content_handler = result_content_handler
        self.filter_routing = filter_routing
        # Save / restore of the tab set.
        self.open_tabs = OpenTabs(self)
        # Bound after construction rather than by constructor: both are built
        # from this manager (EvaluationCard takes it, WorkspaceLayout takes
        # that panel), so neither can exist yet -- see bind_evaluation_card
        # and bind_workspace_layout.
        self.evaluation_card = None
        self.tool_switch_buttons: Dict[str, Any] = {}
        self.workspace_layout = None
        # The tab strip's own behaviour (menu, rename, MRU, tab list) -- only
        # over a real QTabWidget; a stand-in tab widget in a test gets none.
        self.tab_strip = TabStrip(
            self.tabs, placeholder=placeholder_graph, close_dock=self.close_dock,
            set_label=self.set_tab_custom_label, reset_label=self.reset_tab_label,
        ) if isinstance(self.tabs, QTabWidget) else None

        self.selection_drops = None
        # Tabs being filled that have not settled yet, by dock id, and the
        # result sets each reads once its drop settled (fill_new_tab).
        self._opening: Dict[str, tuple] = {}
        self.dock_tasks.watch_settled(self._settle_opening)
        # Who hears every Refresh that starts and every dock that closes
        # (watch_refreshes; Auto Refresh, #1054).
        self._refresh_watchers: List[Callable[[str], None]] = []
        self._close_watchers: List[Callable[[str], None]] = []

        # The placeholder is a GraphDock, so it accepts a channel drag like any
        # dock -- but it is no place to keep curves (capture_open_tabs_spec
        # skips it). A drop on it opens a tab the way a double click would.
        if placeholder_graph is not None:
            placeholder_graph.sig_channels_dropped.connect(self._open_dropped_on_home_tab)
            placeholder_graph.sig_selection_dropped.connect(lambda name: self.draw_selection(name))

    def bind_selection_drops(self, handler) -> None:
        """Hands over the Selection drop handler, which is made from this manager (#465)."""
        self.selection_drops = handler

    def draw_selection(self, name: str, dock=None) -> None:
        """Draw Selection `name` on `dock`, or in a new tab when `dock` is None."""
        if self.selection_drops is not None:
            self.selection_drops.draw(name, dock)

    def bind_evaluation_card(self, panel) -> None:
        """
        Hands over the Evaluation card once it exists.

        It cannot come by constructor: EvaluationCard takes this manager by
        constructor itself (it runs its reads through `dock_tasks`), so
        the manager is necessarily the older of the two. Same `bind_*` shape
        UnvChannelExplorer.bind_workspace uses for the mirror-image case
        (#241).
        """
        self.evaluation_card = panel

    def bind_workspace_layout(self, layout) -> None:
        """
        Hands over the dock layout once it exists, so closing a tab can save
        the arrangement. Built after this manager for the same reason
        `bind_evaluation_card` exists: WorkspaceLayout is assembled from the
        panels -- the Evaluation card among them -- that are made from this
        manager.
        """
        self.workspace_layout = layout

    def bind_tool_switches(self, buttons: Dict[str, Any]) -> None:
        """Hands over the Tools tab's switch buttons, keyed like the settings they show.

        The Settings store owns each switch; a click writes it there and the button only
        shows what the store holds.
        """
        self.tool_switch_buttons = dict(buttons)
        for key, button in self.tool_switch_buttons.items():
            button.setChecked(bool(self.app_context.settings_store.value(key)))
            button.toggled.connect(
                lambda checked, key=key: self.app_context.settings_store.apply({key: bool(checked)}))

    def toggle_tool_switch(self, key: str) -> None:
        """A switch's shortcut (`C`, `P`, `H`, `T`): flips the switch in the Settings store."""
        store = self.app_context.settings_store
        store.apply({key: not store.value(key)})

    def apply_tool_switches(self, changed: Dict[str, bool]) -> None:
        """A Settings store reaction: show the changed switches on the ribbon and in every open graph.

        Run for a click, a shortcut and Reset All Settings alike.
        """
        for key, value in changed.items():
            button = self.tool_switch_buttons.get(key)
            if button is not None:
                # Signals stay on: a tile restyles and enables its chip from `toggled`.
                # The echo writes the same value back, which the store does not report.
                button.setChecked(bool(value))
        for dock in self._open_docks():
            # Off (or unpinned) hides the boxes, so they reappear at the mouse.
            if any(key in changed and not changed[key] for key in ("cursor_enabled", "cursor_pinned")):
                dock.hide_cursor_box()
            if changed.get("highlight_enabled") is False:
                dock.clear_highlight()
            if "track_cursor_enabled" in changed:
                dock.refresh_track_cursor()
            if "track_cursor_pinned" in changed:
                dock.apply_track_cursor_pin()
            if "track_cursor_highlight_enabled" in changed:
                dock.refresh_track_cursor_highlight()

    def open_cursor_settings(self) -> None:
        """Cursor Settings: the field list is global, so it is saved on OK, not into the project."""
        from gui.dialogs.field_priority_dialog import FieldPriorityDialog
        ctx = self.app_context
        dialog = FieldPriorityDialog(
            ctx.pool.schema().master, ctx.cursor_config, self.tabs.window(),
            settings=getattr(ctx, "settings", None), other_opacity=ctx.highlight_other_opacity)
        try:
            if dialog.exec():
                ctx.set_cursor_config(dialog.result_config())
                for dock in self._open_docks():
                    dock.refresh_cursor_box()
                # The window's settings reactions redraw the graphs.
                ctx.settings_store.apply({"highlight_other_opacity": dialog.result_other_opacity()})
        finally:
            dialog.deleteLater()

    def apply_highlight_opacity(self) -> None:
        """Update already highlighted curves in every open graph."""
        for dock in self._open_docks():
            dock.refresh_highlight()

    def _preview_track_cursor(self, config, table_opacity=None, other_opacity=None) -> None:
        """Track cursor Settings' Auto apply: show the working fields and opacities in every open graph (None ends it)."""
        for dock in self._open_docks():
            dock.set_track_preview(config, table_opacity)
            dock.set_highlight_preview(None if config is None else other_opacity)

    def apply_track_table_opacity(self) -> None:
        """Repaint the Track table's background in every open graph."""
        for dock in self._open_docks():
            dock.refresh_track_cursor()

    def open_track_cursor_settings(self) -> None:
        """Track cursor Settings: the Track table's own global columns, saved on OK."""
        from gui.dialogs.field_priority_dialog import TRACK_CURSOR_SETTINGS, FieldPriorityDialog
        ctx = self.app_context
        dialog = FieldPriorityDialog(
            ctx.pool.schema().master, ctx.track_cursor_config, self.tabs.window(),
            settings=getattr(ctx, "settings", None), spec=TRACK_CURSOR_SETTINGS,
            other_opacity=ctx.highlight_other_opacity, table_opacity=ctx.track_table_opacity,
            on_live_change=self._preview_track_cursor)
        try:
            if dialog.exec():
                ctx.set_track_cursor_config(dialog.result_config())
                # The one "Other curves opacity" Cursor Settings stores too (cursors §1.293).
                ctx.settings_store.apply({"track_table_opacity": dialog.result_table_opacity(),
                                          "highlight_other_opacity": dialog.result_other_opacity()})
            # OK has saved what the preview showed; Cancel goes back to the saved values.
            self._preview_track_cursor(None)
        finally:
            dialog.deleteLater()

    def find_dock_by_id(self, dock_id: str):
        """Delegates to the module-level `find_dock_by_id` (see its docstring),
        bound to this instance's own tab widget."""
        return find_dock_by_id(self.tabs, dock_id)

    def _open_docks(self) -> List[WorkspaceDock]:
        """Every dock open as a tab, in tab order -- the one walk every
        broadcast to the docks goes through (#899)."""
        docks = []
        for idx in range(self.tabs.count()):
            widget = self.tabs.widget(idx)
            if isinstance(widget, WorkspaceDock):
                docks.append(widget)
        return docks

    def open_dock_ids(self) -> set:
        """Every currently open tab's `dock_id` (skipping tabs that have none,
        e.g. the startup placeholder) -- callers that need to reconcile
        dock ids against saved state, like the Filter panel's orphan-card
        prune (§1.37, §1.94)."""
        return {dock.dock_id for dock in self._open_docks() if dock.dock_id}

    def _mark_project_dirty(self) -> None:
        """
        Records that an open tab was added or removed since the last Save.

        getattr guards the lightweight StubContext several dock-routing tests
        substitute for a real AppContext -- those tests care about routing,
        not the project's dirty flag, and never set up a project_session.
        """
        session = getattr(self.app_context, "project_session", None)
        if session is not None:
            session.mark_work_changed()

    def _require_active_dock(self, analysis_kind: str, action_label: str) -> Optional[Union[GraphDock, SpectrogramDock]]:
        """
        Returns the current tab only when it is the kind of analysis this ribbon
        button acts on, and logs a usable reason when it is not.

        The refresh handlers used to accept any GraphDock holding a channel --
        which a spectrum tab and an order tab both do -- so pressing "Extract
        Order Cuts" while a spectrum was in front tried to run order tracking on
        it and failed further downstream on a missing tacho.
        """
        widget = self.tabs.currentWidget()
        actual = widget.analysis_kind if isinstance(widget, WorkspaceDock) else None

        if actual != analysis_kind:
            self.app_context.log(
                f"WARNING: {action_label} needs an active {analysis_kind} tab "
                f"(current tab is '{actual or 'empty'}')."
            )
            return None

        if not isinstance(widget, (GraphDock, SpectrogramDock)):
            self.app_context.log("WARNING: This tab has no source channel to recompute.")
            return None

        return widget

    def route_channel_drop(self, dock_instance, raw_descriptors, what=None) -> bool:
        """
        The one place that knows what `execute_channel_drop_processing` needs.

        A drop that brings the graph a channel it did not hold changes what
        capture_open_tabs_spec writes on the next Save, so it marks the
        project dirty; a recompute of a channel the graph holds -- Refresh,
        Refresh Last N, Auto Refresh, a drop of it again -- does not, and
        obeys the ribbon (#1058). `what` names what the drop draws, e.g.
        "Selection 'X'", in its job label.

        Three of its arguments are collaborators this manager holds and the
        drop router does not (#242); binding them here means a fourth one is
        added in one place rather than at every site that routes a drop --
        the dock's own drop signal, a reopened tab's channels, and a Refresh.
        """
        from gui.workspace.channel_drop import execute_channel_drop_processing
        accepted = execute_channel_drop_processing(
            dock_instance=dock_instance,
            raw_descriptors=raw_descriptors,
            app_context=self.app_context,
            workspace=self,
            what=what,
        )
        if accepted.added:
            self._mark_project_dirty()
        return bool(accepted)

    def show_home_tab(self) -> None:
        """
        Puts the Home Workspace placeholder back when no tab is open.

        An empty tab widget accepts no drop at all, so the workspace is never
        left without it: the window shows it at startup and closing the last
        dock brings it back. It carries no close button -- closing it would
        leave exactly that empty widget behind.
        """
        placeholder = self.placeholder_graph
        if placeholder is None or self.tabs.indexOf(placeholder) != -1:
            return
        index = self.tabs.addTab(placeholder, HOME_TAB_TITLE)
        self.tabs.tabBar().setTabButton(index, QTabBar.ButtonPosition.RightSide, None)
        self.tabs.tabBar().setTabButton(index, QTabBar.ButtonPosition.LeftSide, None)

    def open_channels_tab(self, channels: list, what=None) -> None:
        """
        Opens the tab a set of channels gets from the Data Pool -- a double
        click on its rows or a drop on the Home Workspace.

        `channels` holds `(run_index, channel_meta, label)` rows. They open
        one tab of the active Analysis mode's Analysis kind, whether one
        channel or several (`open_channels_in_new_tab`) -- the Spectrogram
        holds one channel, and its drop takes the first and logs the rest. Imported
        results alone open in the Analysis kind that shows them; mixed with
        other channels they never switch the active mode -- outside their own
        mode they are skipped (#509). `resolve_open_plan` decides.
        """
        if not channels:
            return
        analysis_mode = resolve_analysis_mode(getattr(self.app_context, "current_analysis_mode", ANALYSIS_MODE_PROJECT))
        plan = resolve_open_plan(channels, analysis_mode)
        imported = [row for row, reason in plan.skipped if reason == SKIP_IMPORTED]
        if imported:
            self.app_context.log(f"WARN: {len(imported)} imported result channel(s) skipped; they open only "
                                 f"in the mode that shows them (Order Tracking, Spectrum or Overall Level).")
        if not plan.rows:
            return
        self.open_channels_in_new_tab(plan.rows, what=what, analysis_kind=plan.analysis_kind)

    def open_channels_in_new_tab(self, rows: list, what=None, *, analysis_kind: str) -> None:
        """
        One tab of `analysis_kind` on `rows`, one channel or several: an empty
        dock that takes them through the channel drop, so a tab opened on one
        channel is a tab opened on five with fewer curves.
        `what` names the drawn set in the job label, e.g. "Selection 'X'"
        (#469). A tab the drop accepts nothing into, or that settles without a
        curve -- every channel it accepted failed in the background -- closes
        again with the reason in the log. A Spectrogram is one too (#1063):
        its drop takes as many channels as it holds and logs the rest.
        """
        dock = self.open_empty_graph_tab(analysis_kind, [
            build_tab_source(r[0].file_name if r[0] else "", r[1].name) for r in rows])
        self.fill_new_tab(dock, build_channel_descriptors(rows), what=what)

    def open_empty_graph_tab(
        self, analysis_kind: str, sources, *, dock_id: Optional[str] = None,
        evaluation_config: Optional[EvaluationConfig] = None, custom_tab_label: Optional[str] = None,
        legend_config: Optional[LegendConfig] = None, auto_refresh_quiet: bool = False,
    ) -> Union[GraphDock, SpectrogramDock]:
        """
        The first half of every way into an analysis tab, an open and a reopen
        alike, a spectrogram's too (#1063): an empty
        dock of `analysis_kind` in front, labelled by the `sources`
        (`build_tab_source`) it is about to take, under the active filter. A
        reopen hands back what the tab was saved with: its `dock_id` (taken
        unless an open dock holds it, ADR §1.94), Evaluation, custom label,
        Legend Settings and Auto Refresh choice. `fill_new_tab` is the second half.
        """
        self._drop_home_tab()
        if analysis_kind == ANALYSIS_SPECTROGRAM:
            dock = SpectrogramDock(app_context=self.app_context)
        else:
            dock = GraphDock(app_context=self.app_context)
            dock.analysis_kind = analysis_kind
        self._apply_saved_settings(dock, dock_id=dock_id, evaluation_config=evaluation_config,
                                   custom_tab_label=custom_tab_label, legend_config=legend_config,
                                   auto_refresh_quiet=auto_refresh_quiet)
        self._connect_dock_signals(dock)
        # T4: a freshly opened dock starts under whatever filter is already
        # active -- most visibly a Global one, whose selection is already
        # populated project-wide and does not depend on this dock's own (still
        # empty) traces the way a Local one would. Without this the dock
        # ignored the filter until the user switched tabs away and back.
        if self.filter_routing is not None:
            self.filter_routing.apply_active_filter_to_dock(dock)
        tab_label = build_tab_label(analysis_kind, list(sources))
        if custom_tab_label:
            tab_label = resolve_dock_tab_label(dock)
        self._add_dock_tab(dock, tab_label)
        set_plot_title(dock.plot_widget, "⏳ Loading...")
        return dock

    def _apply_saved_settings(self, dock, *, dock_id, evaluation_config, custom_tab_label,
                              legend_config, auto_refresh_quiet) -> None:
        """What a new dock takes over from the tab it reopens (none for a fresh
        open): its id -- unless an open dock holds it --, Evaluation,
        custom label, Auto Refresh choice and a graph's Legend Settings."""
        if dock_id and self.find_dock_by_id(dock_id) is None:
            dock.dock_id = dock_id
        if evaluation_config is not None:
            dock.evaluation_config = evaluation_config
        dock.custom_tab_label = custom_tab_label
        dock.auto_refresh_quiet = auto_refresh_quiet
        if legend_config is not None and isinstance(dock, GraphDock):
            dock.curves.set_legend_config(legend_config)    # else the Default it started with

    def fill_new_tab(self, dock: Union[GraphDock, SpectrogramDock], descriptors: list, what=None, *,
                     result_set_ids=()) -> None:
        """
        The second half (`open_empty_graph_tab`): `descriptors` go onto the
        new tab by channel drop, then -- once the drop has settled, so the
        channels stand first in the legend -- the result sets
        `result_set_ids` are read onto it (#1062). A tab that ends up holding
        no curve -- the drop accepted nothing, or every channel failed in the
        background, and no result set brought one -- closes again with the
        reason in the log. `what` names the drawn set in the job label, e.g.
        "Selection 'X'" (#469).
        """
        # Before the drop: in a test whose background hop is synchronous the
        # dock settles inside it.
        self._opening[dock.dock_id] = tuple(result_set_ids)
        if not descriptors or not self.route_channel_drop(dock, descriptors, what=what):
            if dock.dock_id in self._opening:
                self._finish_filling(dock)

    def _close_unopened(self, dock) -> None:
        """Closes a tab whose open brought it no curve, with the reason in the log."""
        kind = resolve_analysis_kind(dock.analysis_kind)
        self.app_context.log(f"WARN: No channel could be loaded into the {kind.display_name} tab; tab closed.")
        self.close_dock(dock, mark_work_changed=False)

    def _settle_opening(self, settled) -> None:
        """A tab being filled has settled: the next step of `_finish_filling`."""
        if settled.dock_id not in self._opening:
            return
        dock = self.find_dock_by_id(settled.dock_id)
        if isinstance(dock, (GraphDock, SpectrogramDock)):
            self._finish_filling(dock)
        else:
            del self._opening[settled.dock_id]

    def _finish_filling(self, dock: Union[GraphDock, SpectrogramDock]) -> None:
        """The drop of a tab being filled has settled, or accepted nothing:
        the result sets it waits for are read now, and once nothing is left
        the tab stays if anything landed on it -- an empty tab would say
        "Loading" forever, so it closes instead. A spectrogram reads no result set."""
        result_set_ids = self._opening.pop(dock.dock_id, ())
        if result_set_ids and isinstance(dock, GraphDock):
            self._opening[dock.dock_id] = ()    # read now: nothing left to read
            if self.result_content_handler is not None:
                self.result_content_handler.load_into_dock(dock, list(result_set_ids))
            if dock.dock_id not in self._opening or dock.curves.pending_result_set_ids:
                return    # settled inside already, or its read settles the tab again
            del self._opening[dock.dock_id]
        if self.open_tabs.forget_restored(dock) and self.filter_routing is not None:
            # The rounds drawn while it landed decided nothing:
            # this one does, against everything the tab holds now.
            self.filter_routing.refresh_and_apply_for_focused_dock()
        if _held_channels(dock).is_empty:
            self._close_unopened(dock)

    def _open_dropped_on_home_tab(self, raw_descriptors: list) -> None:
        context = self.app_context
        channels = resolve_dropped_channels(raw_descriptors, context.pool.run_lookup, context.log)
        self.open_channels_tab([channel.row for channel in channels])

    def _drop_home_tab(self):
        """Removes the lone "Home Workspace" placeholder before the first real dock opens."""
        placeholder = self.placeholder_graph
        if placeholder is not None:
            index = self.tabs.indexOf(placeholder)
            if index != -1:
                self.tabs.removeTab(index)
        elif self.tabs.count() == 1 and self.tabs.tabText(0) == HOME_TAB_TITLE:
            self.tabs.removeTab(0)

    def _connect_dock_signals(self, dock_instance: WorkspaceDock):
        """Binds every WorkspaceDock signal to the Workspace step that answers it."""
        dock_instance.sig_channels_dropped.connect(
            lambda payload, d=dock_instance: self.route_channel_drop(d, payload)
        )
        dock_instance.sig_cursor_toggle_requested.connect(lambda: self.toggle_tool_switch("cursor_enabled"))
        dock_instance.sig_cursor_pin_requested.connect(lambda: self.toggle_tool_switch("cursor_pinned"))
        dock_instance.sig_highlight_toggle_requested.connect(lambda: self.toggle_tool_switch("highlight_enabled"))
        dock_instance.sig_track_cursor_toggle_requested.connect(
            lambda: self.toggle_tool_switch("track_cursor_enabled"))
        dock_instance.sig_selection_dropped.connect(
            lambda name, d=dock_instance: self.draw_selection(name, d)
        )
        dock_instance.sig_trace_added.connect(
            lambda d=dock_instance: self._reapply_filter_for_dock(d)
        )
        # Order-curve partners are looked up among a graph's curves; a
        # spectrogram holds none, so its content changes stop at Evaluation.
        if isinstance(dock_instance, GraphDock):
            dock_instance.sig_content_or_mask_changed.connect(
                lambda d=dock_instance: self.companion_curves.handle_curves_added(d)
            )
        dock_instance.sig_content_or_mask_changed.connect(
            lambda d=dock_instance: self._notify_evaluation_card(d)
        )

    def _notify_evaluation_card(self, dock) -> None:
        """
        Consumer of GraphDock.sig_content_or_mask_changed (issue #136): the
        Evaluation card ignores this unless `dock` is the one it is showing
        (EvaluationCard.on_dock_content_changed does that check itself).

        None-guarded the same way `_mark_project_dirty` guards
        `project_session` -- the routing tests build this manager without an
        Evaluation card at all, and they render curves on docks without caring
        about it.
        """
        panel = self.evaluation_card
        if panel is not None:
            panel.on_dock_content_changed(dock)

    def _reapply_filter_for_dock(self, dock) -> None:
        """
        Consumer of GraphDock.sig_trace_added: a Local filter's Channel facet
        is built from the focused dock's own traces
        (FilterRoutingHandler.refresh_filter_panel), which tab open/tab-focus
        already routes through apply_active_filter_to_dock once -- but that
        one pass misses every later moment the trace list grows:

        - a freshly opened dock's model is still None at build/focus time
          (the background read/DSP hasn't landed yet), so the facet came back
          empty and populate_facets' "default to everything on offer"
          heuristic (BUGS.md K1) had nothing to default to, leaving the first
          curve rendered hidden ("Filter hid 1 of 1 curves") the instant real
          data arrived;
        - a second/third channel dropped onto a dock that already has focus
          (add_curve) changes what the Channel facet should
          offer, but nothing was re-running the focus routing for it -- the
          panel stayed stuck on the old trace count until an unrelated
          refresh (Configure Filters' Apply, a tab switch) happened to catch
          it up.

        Re-running the same focus routing now that the trace list has moved
        on gives the heuristic (or an existing selection) a real, current
        facet to work from either way.

        No-op unless this dock still has focus: a dock that lost focus before
        its data arrived, or before the drop landed, gets the same catch-up
        for free the next time it regains focus (dock_focus_changed
        already handles that case).
        """
        if self.tabs.currentWidget() is not dock or self.filter_routing is None:
            return
        self.filter_routing.dock_focus_changed(dock)

    def _add_dock_tab(self, dock, tab_label: TabLabel) -> None:
        """Puts `dock` up as the current tab, under the label built for it."""
        tab_idx = self.tabs.addTab(dock, tab_label.label)
        self.tabs.setTabToolTip(tab_idx, tab_label.tooltip)
        self.tabs.setCurrentIndex(tab_idx)

    def watch_refreshes(self, *, started: Callable[[str], None], closed: Callable[[str], None]) -> None:
        """`started(dock_id)` hears every Refresh that starts (the ribbon's, Refresh
        Last N, Auto Refresh's), `closed(dock_id)` every dock that closes (#1054)."""
        self._refresh_watchers.append(started)
        self._close_watchers.append(closed)

    def set_auto_refresh_quiet(self, dock_id: str) -> None:
        """The user said "Don't show again" to Auto Refresh's question on this
        dock; saved with its tab (#1054)."""
        dock = self.find_dock_by_id(dock_id)
        if isinstance(dock, WorkspaceDock) and not dock.auto_refresh_quiet:
            dock.auto_refresh_quiet = True
            self._mark_view_changed()

    def _note_refresh_started(self, dock_id: str) -> None:
        for watcher in self._refresh_watchers:
            watcher(dock_id)

    def refresh_active_tab(self, analysis_kind: str, *, quiet: bool = False) -> Optional[str]:
        """Recomputes the tab in front, which has to be of `analysis_kind`; the
        id of the dock whose Refresh started, None when none did. `quiet` (Auto
        Refresh, #1054) logs nothing when the tab has no channel to recompute --
        it would on every parameter change."""
        dock = self._require_active_dock(analysis_kind, resolve_analysis_kind(analysis_kind).refresh_action)
        if dock is None:
            return None
        return dock.dock_id if self._refresh_user_channels(dock, quiet=quiet) else None

    def _refresh_user_channels(self, dock, *, last: Optional[int] = None, quiet: bool = False) -> bool:
        """
        Refresh of a tab, a spectrogram's too (#1063): the channels the user
        dropped or opened it on are dropped again -- every one of them, or the
        `last` most recently added (Refresh Last N, #1070). The graph holds
        them, so each is a recompute: it obeys the ribbon, its curves stay
        until the newer ones replace them in their places and pens, and a
        failed one keeps its curve (#1058); a spectrogram's channel keeps the
        tacho the user dropped onto it. A curve only a result set holds is not
        recomputed; an Adopted curve stays as its set's until the channel lands
        (§1.241). A channel whose file has no tacho is refused by the drop, one
        file at a time, and its siblings still go.
        """
        descriptors = _held_channels(dock).user_channel_drop_descriptors()
        if not descriptors:
            if not quiet:
                self.app_context.log("WARNING: This tab shows only result sets; there is no channel to recompute.")
            return False
        if last is not None and last >= 1:
            descriptors = descriptors[-last:]
        self._note_refresh_started(dock.dock_id)
        return self.route_channel_drop(dock, descriptors)

    def refresh_last_n_curves(self, n: int) -> None:
        """
        Ribbon "Refresh Last N" (S8, the session persistence plan): the Refresh
        of the N channels added last to the active spectrum/order/Overall Level
        tab, with the ribbon's current config, every other curve left exactly
        as it is -- "I dropped one more comparison channel, only recompute that
        one". It is `_refresh_user_channels` of those channels, the one way a
        Refresh goes (#1070); N covering every channel is a plain Refresh.
        """
        widget = self.tabs.currentWidget()
        analysis_kind = widget.analysis_kind if isinstance(widget, WorkspaceDock) else None
        if analysis_kind not in (ANALYSIS_SPECTRUM, ANALYSIS_ORDERS, ANALYSIS_OVERALL_LEVEL):
            self.app_context.log(
                f"WARNING: Refresh Last {n} needs an active spectrum, order "
                f"tracking or Overall Level tab (current tab is '{analysis_kind or 'empty'}')."
            )
            return

        dock = self._require_active_dock(analysis_kind, f"Refresh Last {n}")
        if dock is not None:
            self._refresh_user_channels(dock, last=n)

    def _project_path(self):
        """The project file's path; None while the project is Untitled."""
        return getattr(getattr(self.app_context, "project_session", None), "path", None)

    def capture_open_tabs_spec(self) -> List[Dict[str, Any]]:
        """`self.tabs` -> one `TabSpec` dict per live analytical dock (see `OpenTabs.capture`)."""
        return self.open_tabs.capture()

    def apply_moved_runs(self, moved: MovedRuns) -> None:
        """
        Files of the project that moved -- Locate, a rename the index pass
        followed (`IntegrateResult.moved_runs`): every open graph's curves of
        such a file name the run where it sits now, and so do their Tab cache
        files, so a Refresh recomputes them from it and a Save keeps them
        (S63-1). A tacho a tab held of the old path is let go and read again
        by the next Refresh. Nothing is recomputed.
        """
        if not moved:
            return
        for dock in self._open_docks():
            if isinstance(dock, GraphDock):
                dock.curves.apply_moved_runs(moved)
            elif isinstance(dock, SpectrogramDock):
                dock.spectrogram.apply_moved_runs(moved)
            else:
                continue
            dock.held_tachos = {path: tacho for path, tacho in dock.held_tachos.items()
                                if resolve_moved_run(path, moved) is None}
        self.tab_cache_files.apply_moved_runs(moved)

    def restore_open_tabs(self) -> None:
        """Rebuilds every dock the project's `open_tabs` recorded (see `OpenTabs.restore`)."""
        self.open_tabs.restore()

    def toggle_band_rms_cursors(self, enabled: bool) -> None:
        """Band RMS is one app-level flag for every spectrum; a graph that holds
        none has nothing to show and says nothing."""
        self.app_context.band_rms_cursors_enabled = bool(enabled)
        for dock in self._open_docks():
            dock.refresh_band_rms_cursors()

    def rebuild_active_dock_display_settings(self, expected_kind: Optional[str] = None) -> None:
        """
        Instantly re-scales the active dock's display format / amplitude / scale (< 1 ms),
        without background worker jobs or DSP recomputation.

        The dock reads its own settings (`_display_settings`, #833); a ribbon
        tab that changed only says so. A dock whose Block kind has no
        `display_only_params` has nothing to rebuild.
        """
        dock = self.tabs.currentWidget()
        if not isinstance(dock, (GraphDock, SpectrogramDock)):
            return
        if expected_kind is not None and dock.analysis_kind != expected_kind:
            return
        if not resolve_analysis_kind(dock.analysis_kind).display_only_params:
            return
        dock.rebuild_with_display_settings()

    def apply_graph_performance_settings(self) -> None:
        """
        Asks every open dock for the same clip / downsample sweep a resize runs
        (#665 C27). Workspace applies nothing itself: the point-count rule and the
        PlotDataItem calls live in GraphDock.apply_viewport_clipping. Docks without
        that sweep (SpectrogramDock: no 1D curves, no secondary axis) are skipped.
        """
        for dock in self._open_docks():
            dock.apply_viewport_clipping()

    def replot_time_docks_for_unit_change(self) -> None:
        """
        Tells every open dock the global units changed -- each one does its
        own steps (``WorkspaceDock.apply_unit_preferences``: display prefixes,
        the ADR §1.89 rebuild from ``y_raw``, the Cursor Box) -- and the
        Evaluation table with them.

        Lives here so the Settings window no longer walks
        main_window.workspace_tabs and replaces time records itself.
        """
        for dock in self._open_docks():
            dock.apply_unit_preferences()

        panel = self.evaluation_card
        if panel is not None:
            panel.on_units_changed()

    def replot_docks_for_x_axis_unit_change(self) -> None:
        """
        Redraws every open dock -- graphs and spectrograms alike -- for a
        changed global X axis unit (issue #459), and the Evaluation table's
        "at X" with them. A display rescale only: no model is rebuilt, a dock
        opened later simply draws in the new unit from its first curve on.
        """
        for dock in self._open_docks():
            dock.apply_x_axis_unit()

        panel = self.evaluation_card
        if panel is not None:
            panel.on_units_changed()

    def _saved_open_tabs(self):
        """The saved project's open tabs; None without a session."""
        session = self._project_session()
        return session.project.open_tabs if session is not None else None

    def _mark_view_changed(self) -> None:
        session = self._project_session()
        if session is not None:
            session.mark_view_changed()

    def _project_session(self):
        return getattr(self.app_context, "project_session", None)

    def finish_tab_cache_writes(self, show_note=None, timeout_ms: int = 60000) -> bool:
        """
        Waits, keeping the window painted, until every Tab cache write in
        flight has landed -- closing the application calls this before it
        cancels the job queue, or a result the user just waited for would
        compute again on the next open, and Save As before it lists the files
        to copy. `show_note(text)` puts a line on the
        status strip for the wait and `show_note(None)` takes it down.
        Returns False when `timeout_ms` ran out first.
        """
        def writing() -> bool:
            return self.tab_cache_files.has_writes_in_flight()

        if not writing():
            return True
        if show_note is not None:
            show_note("Saving tab cache before closing…")
        loop = QEventLoop()

        def landed(_job_id) -> None:
            if not writing():
                loop.quit()

        # Every write is a job of its own: each finished job is the moment
        # to look again. Nothing runs between the check above and exec(),
        # so the last write cannot finish unseen.
        self.job_runner.job_finished.connect(landed)
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        deadline.start(timeout_ms)
        loop.exec()
        deadline.stop()
        self.job_runner.job_finished.disconnect(landed)
        if show_note is not None:
            show_note(None)
        return not writing()

    def close_all_tabs(self) -> None:
        """
        Drops every open analysis tab, keeping the Home Workspace placeholder.

        Called when the project is swapped (New / Open): the previous project's
        plots otherwise stay on screen against a project that has no channel
        for any of them -- the same trap as a standing pool, one level up.
        See orchestration.project_swap.

        Never marks the project dirty: the tabs closed here belong to the
        outgoing project, never to the one being opened (#640).
        """
        placeholder = self.placeholder_graph
        for index in range(self.tabs.count() - 1, -1, -1):
            if self.tabs.widget(index) is placeholder:
                continue
            self.close_specific_tab(index, mark_work_changed=False)

    def set_tab_custom_label(self, index: int, label: str) -> None:
        """Sets a custom user label on the tab at `index` (#847)."""
        if index < 0 or index >= self.tabs.count():
            return
        dock = self.tabs.widget(index)
        if dock is self.placeholder_graph:
            return
        dock.custom_tab_label = label
        update_dock_tab_label(dock)
        self._mark_project_dirty()

    def reset_tab_label(self, index: int) -> None:
        """Resets the tab at `index` to its automatic label (#847)."""
        if index < 0 or index >= self.tabs.count():
            return
        dock = self.tabs.widget(index)
        if dock is self.placeholder_graph:
            return
        dock.custom_tab_label = None
        update_dock_tab_label(dock)
        self._mark_project_dirty()

    def close_specific_tab(self, index: int, *, mark_work_changed: bool = True):
        if index < 0 or index >= self.tabs.count():
            return
        target_widget = self.tabs.widget(index)
        if not target_widget:
            return

        self.close_dock(target_widget, mark_work_changed=mark_work_changed)

    def close_dock(self, dock, *, mark_work_changed: bool = True) -> None:
        """
        The one way a tab ends, whoever asks: the user, or a fresh open that
        failed. Looks the tab up by its dock, so a stale captured index never
        removes the wrong one. The Home Workspace comes back when this was the
        last tab, or the workspace would accept no drop.
        """
        index = self.tabs.indexOf(dock)
        if index == -1:
            return

        # The Home Workspace is never closed (see show_home_tab); its tab has
        # no close button, and this guards every other way of asking.
        if dock is self.placeholder_graph:
            return

        self.tabs.removeTab(index)
        self.open_tabs.forget_restored(dock)

        if mark_work_changed and isinstance(dock, (GraphDock, SpectrogramDock)):
            # Closing a tab changes what capture_open_tabs_spec would write on
            # the next Save just as much as opening one does -- see
            # route_channel_drop.
            self._mark_project_dirty()

        if isinstance(dock, GraphDock):
            # A custom Local filter card is owned by the dock it was made on
            #; with the dock gone, drop the card and its
            # selections now rather than leave them invisible forever.
            panel = self.filter_panel
            if panel is not None:
                panel.forget_dock(dock.dock_id)

            dock.plot_widget.clear()

        # The dock is gone -- stop its reads and its computation still in
        # flight; their results have nowhere to land.
        if isinstance(dock, WorkspaceDock):
            tag = dock.dock_id
            self._opening.pop(tag, None)
            self.dock_tasks.cancel(tag)
            for watcher in self._close_watchers:
                watcher(tag)
            self.tab_cache_files.close_tab(tag)

        dock.setParent(None)
        if self.tab_strip is not None:
            self.tab_strip.forget(dock)
        dock.deleteLater()

        if self.tabs.count() == 0:
            self.show_home_tab()

        if self.workspace_layout is not None:
            self.workspace_layout.save_state()


def _held_channels(dock: Union[GraphDock, SpectrogramDock]):
    """What `dock` holds as the user's channels -- a graph's curves or a
    spectrogram's channels, read alike (#1063)."""
    return dock.curves if isinstance(dock, GraphDock) else dock.spectrogram
