# =====================================================================
# FILE: gui/workspace/workspace.py
# =====================================================================
"""
Workspace -- the holder of the central tabs and their lifecycle: which docks
are open, opening and filling a tab, wiring it, its label, and closing it.
Its public interface is listed in the class docstring.
The jobs beside the lifecycle have modules of their own and keep their
Workspace names as one-line delegates (#1302): the tab strip
(`tab_strip.TabStrip`), save and restore of the tab set
(`open_tabs.OpenTabs`), Refresh (`tab_refresh.TabRefresh`), the Tools tab
switches (`tool_switches.ToolSwitches`), a change every open graph hears
(`open_graphs.OpenGraphs`) and the wait for the Tab cache (`tab_cache_wait`).

Where things are, in file order:

- `open_docks` -- module-level so the composition root can bind it to the
  tab widget before Workspace exists.
- `Workspace.__init__` -- collaborators and the Home tab drop.
- `bind_*` -- collaborators handed over after construction: Selection drops,
  Evaluation card, dock layout; `draw_selection`.
- Asking about the docks -- `find_dock_by_id`, `open_dock_ids`,
  `route_channel_drop` (the one channel-drop entry).
- Opening a tab -- `show_home_tab`, `open_channels_tab`,
  `open_channels_in_new_tab`, then the two halves `open_empty_graph_tab` and
  `fill_new_tab`, and how a fill settles (`_settle_opening`, the order kept
  by `orchestration.open_tabs.TabOpening`, `_finish_filling`, `_close_unopened`).
- Wiring a dock -- `_connect_dock_signals` and the slots it binds
  (Evaluation card, Local filter re-apply, Shown spectrogram read), `_add_dock_tab`.
- Session -- `capture_open_tabs_spec`, `restore_open_tabs` (both via `OpenTabs`).
- Labels and closing -- `close_all_tabs`, `set_tab_custom_label`,
  `reset_tab_label`, `close_specific_tab`, `close_dock` (the one way a tab ends).
- Delegates -- the public names of the jobs beside the lifecycle.
"""
import functools
from typing import Any, Callable, Dict, List, Optional
from PySide6.QtWidgets import QTabBar, QTabWidget, QWidget

from gui.workspace.plot_title import LOADING_TITLE, set_plot_title
from gui.workspace.graph_dock import GraphDock
from gui.workspace.tab_strip import TabStrip
from gui.workspace.tab_list_popup import holds_tab
from gui.workspace.open_graphs import OpenGraphs
from gui.workspace.tab_cache_wait import wait_for_tab_cache_writes
from gui.workspace.tab_refresh import TabRefresh
from gui.workspace.tool_switches import ToolSwitches
from gui.handlers.companion_curves import CompanionCurvesHandler
from gui.handlers.dock_tab_label import resolve_dock_tab_label, update_dock_tab_label
from io_modules.tab_cache import write_tab_cache_file
from orchestration import tab_cache
from orchestration.channel_drop import build_channel_descriptors, resolve_dropped_channels
from orchestration.dock_tasks import PURPOSE_SHOWN_SPECTROGRAM, PURPOSE_TAB_CACHE, DockTasks
from orchestration.tab_channels import OpenTabChannels, TabChannels
from orchestration.open_tabs import MissingResultSetCheck, TabOpening
from orchestration.result_sets import resolve_result_set_files
from core.evaluation import EvaluationConfig
from core.legend_config import LegendConfig
from gui.workspace.open_tabs import OpenTabs
from signal_processing.result_blocks import TrackingScratch
from view_models.tab_label import TabLabel, build_tab_label, build_tab_source
from view_models.analysis_kinds import (
    ANALYSIS_MODE_PROJECT, SKIP_IMPORTED, resolve_analysis_kind, resolve_analysis_mode, resolve_open_plan,
)

HOME_TAB_TITLE = "Home Workspace"

def open_docks(tab_widget) -> List[GraphDock]:
    """
    Every dock open as a tab in `tab_widget`, in tab order -- the one walk
    every broadcast to the docks goes through (#899). Module-level so
    `ResultContentHandler`, built before Workspace, can take it bound to the
    tab widget (#1149).
    """
    docks = []
    for idx in range(tab_widget.count()):
        widget = tab_widget.widget(idx)
        if isinstance(widget, GraphDock):
            docks.append(widget)
    return docks


class Workspace:
    """
    The central tab area as one object: which analysis docks are open, what
    each of them is computing, and where a result that arrives seconds later
    is allowed to land.

    Public interface (#251). Every other method of this class is internal: callers outside, tests included, drive the names
    below. What a Save writes for a tab is its Graph recipe
    (`GraphDock.graph_recipe`, dock §1.413), never what has landed on it.

    Lifecycle
        The composition root builds this after the tab widget and the
        handlers it routes to, then hands over the two collaborators that
        cannot come by constructor because they are built *from* this object:
        `bind_evaluation_card`, `bind_workspace_layout` (§1.79). Both
        are optional -- a window without them leaves the matching calls
        no-ops -- but neither may be bound twice. `bind_selection_drops`
        hands over the Selection drop handler the same way; `draw_selection`
        goes through it.

    Open a dock
        `open_channels_tab` opens the tab a Data Pool selection gets, through
        `open_channels_in_new_tab`: an empty dock that takes its channels by
        channel drop, one channel or several; its two
        halves `open_empty_graph_tab` and `fill_new_tab` are also what
        `OpenTabs` reopens a saved tab through.
        `show_home_tab` puts the placeholder back when no tab is open.

    Ask about the docks
        `find_dock_by_id`, `open_dock_ids`, `route_channel_drop`.

    Session
        `capture_open_tabs_spec`, `restore_open_tabs` (S6/S7),
        `close_all_tabs`, `close_specific_tab`, `close_dock`.

    Delegated (#1302)
        The names at the end of the class, each one line to the collaborator
        that owns its job: Refresh of the tab in front and what Auto Refresh
        hears (`TabRefresh`); the Tools tab switches and the cursor settings
        dialogs, their state the Settings store's, ADR §1.164
        (`ToolSwitches`); a change every open graph hears -- units, X axis
        unit, graph performance, Band RMS, opacities, Curve metadata -- and
        the display rebuild of the graph in front (`OpenGraphs`);
        `finish_tab_cache_writes` (`tab_cache_wait`).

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
        because its tab is the Job owner the drop's work runs under; its first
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
                 # The window's, over its project Job owner and shared with
                 # its ResultContentHandler -- never one of the workspace's
                 # own, which would not end with a project swap (#1297).
                 dock_tasks: DockTasks,
                 result_content_handler=None,
                 # gui.handlers.filter_routing.FilterRoutingHandler
                 # (#234, ARCHITECTURE_DECISIONS §1.79), built by the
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
        # Every dock's background read goes through here: each
        # open tab is a Job owner, opened in `_add_dock_tab` and ended in
        # `close_dock` (background-work §1.412).
        self.dock_tasks = dock_tasks
        # A dock already in the tab widget handed over is an open tab too.
        for dock in open_docks(self.tabs):
            if dock is not placeholder_graph:
                self.dock_tasks.open_tab(dock.dock_id)
        # The Tab cache of every curve of every open tab: names, writes, and
        # what an Untitled project holds until its first Save.
        self.tab_cache_files = tab_cache.TabCacheFiles(
            start_write=self._dock_task_port(PURPOSE_TAB_CACHE),
            writes_in_flight=lambda: self.dock_tasks.count_in_flight(PURPOSE_TAB_CACHE),
            project_path=self._project_path,
            saved_open_tabs=self._saved_open_tabs,
            mark_view_changed=self._mark_view_changed,
            log=lambda text: self.app_context.log(text),
            is_open=lambda dock_id: self.find_dock_by_id(dock_id) is not None,
            write_file=tab_cache_write)
        # The open tabs' channels together, for what reaches all of them at
        # once: a file of the project that moved, one
        # that came back (dock §1.413 b.4).
        self.open_tab_channels = OpenTabChannels(
            open_tabs=self._open_tab_channels, tab_cache_files=self.tab_cache_files,
            bring_back=lambda paths: self.open_tabs.bring_back(paths))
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
        # The result sets the open tabs miss come back by themselves once
        # their files are back (dock §1.413 b.4); started by the window.
        self.missing_result_set_check = MissingResultSetCheck(
            self.dock_tasks, missing_result_sets=self.open_tabs.missing_result_sets,
            result_set_files=self._result_set_files, bring_back=self.open_tabs.bring_back_result_sets)
        # Bound after construction rather than by constructor: both are built
        # from this manager (EvaluationCard takes it, WorkspaceLayout takes
        # that panel), so neither can exist yet -- see bind_evaluation_card
        # and bind_workspace_layout.
        self.evaluation_card = None
        self.workspace_layout = None
        self.tool_switches = ToolSwitches(app_context, open_docks=self._open_docks,
                                          parent_window=lambda: self.tabs.window())
        self.open_graphs = OpenGraphs(app_context, open_docks=self._open_docks,
                                      current_tab=lambda: self.tabs.currentWidget(),
                                      evaluation_card=lambda: self.evaluation_card)
        # The tab strip's own behaviour (menu, rename, MRU, tab list) -- only
        # over a real QTabWidget; a stand-in tab widget in a test gets none.
        self.tab_strip = TabStrip(
            self.tabs, placeholder=placeholder_graph, close_dock=self.close_dock,
            set_label=self.set_tab_custom_label, reset_label=self.reset_tab_label,
        ) if isinstance(self.tabs, QTabWidget) else None

        self.selection_drops = None
        # Tabs being filled: channels first, then result sets (fill_new_tab).
        self.tab_opening = TabOpening(load_result_sets=self._load_opening_sets,
                                      finish=self._finish_filling)
        self.dock_tasks.watch_settled(self._settle_opening)
        self.tab_refresh = TabRefresh(
            current_tab=lambda: self.tabs.currentWidget(), find_dock_by_id=self.find_dock_by_id,
            route_channel_drop=lambda dock, descriptors: self.route_channel_drop(dock, descriptors),
            mark_view_changed=self._mark_view_changed, log=lambda text: self.app_context.log(text))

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

    def find_dock_by_id(self, dock_id: str):
        """
        The open dock `dock_id`, wherever it sits now (also nested inside a
        container tab), or None once it is closed. Work for a dock never
        needs it at delivery -- the tab's Job owner ends with the tab
        (`DockTasks`); this answers questions about a dock by its identity.
        """
        if not dock_id:
            return None

        for idx in range(self.tabs.count()):
            widget = self.tabs.widget(idx)
            if isinstance(widget, GraphDock) and widget.dock_id == dock_id:
                return widget
            # Docks nested inside a container tab still have to be reachable.
            for child in widget.findChildren(QWidget):
                if isinstance(child, GraphDock) and child.dock_id == dock_id:
                    return child
        return None

    def _open_docks(self) -> List[GraphDock]:
        """Delegates to the module-level `open_docks`, bound to this instance's own tab widget."""
        return open_docks(self.tabs)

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
    ) -> GraphDock:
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
        dock = GraphDock(app_context=self.app_context, analysis_kind=analysis_kind)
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
        set_plot_title(dock.plot_widget, LOADING_TITLE)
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
        if legend_config is not None:
            dock.content.set_legend_config(legend_config)    # else the Default it started with

    def fill_new_tab(self, dock: GraphDock, descriptors: list, what=None, *,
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
        self.tab_opening.begin(dock.dock_id, result_set_ids)
        if not descriptors or not self.route_channel_drop(dock, descriptors, what=what):
            self._apply_opening_settled(dock)

    def _close_unopened(self, dock) -> None:
        """Closes a tab whose open brought it no curve, with the reason in the log."""
        kind = resolve_analysis_kind(dock.analysis_kind)
        self.app_context.log(f"WARN: No channel could be loaded into the {kind.display_name} tab; tab closed.")
        self.close_dock(dock, mark_work_changed=False)

    def _settle_opening(self, settled) -> None:
        """A tab has settled: a tab being filled takes its next step
        (`TabOpening`); then a newly checked result set of its Graph recipe
        neither loaded, being read nor waiting for the tab's channels failed
        and leaves the recipe, one it held before stays as missing (dock
        §1.413 b.4–b.5), and the tab shows what is missing."""
        dock = self.find_dock_by_id(settled.dock_id)
        if isinstance(dock, GraphDock):
            self._apply_opening_settled(dock)
        else:
            self.tab_opening.forget(settled.dock_id)
        if isinstance(dock, GraphDock) and self.find_dock_by_id(dock.dock_id) is dock:
            result_sets = dock.content.result_sets
            dock.graph_recipe.settle_result_sets(
                result_sets.loaded_ids,
                result_sets.pending_ids | set(self.tab_opening.waiting_result_sets(dock.dock_id)))

    def _apply_opening_settled(self, dock: GraphDock) -> None:
        # Landing is the Graph recipe minus what landed (dock §1.413 b.3): a set
        # unchecked meanwhile is not read.
        self.tab_opening.apply_channels_settled(
            dock.dock_id, dock.graph_recipe.result_set_ids, dock.content.result_sets.loaded_or_pending_ids)

    def _load_opening_sets(self, dock_id: str, result_set_ids: tuple) -> bool:
        """Reads the result sets a tab being filled waited for; whether a read
        is still running."""
        dock = self.find_dock_by_id(dock_id)
        if not isinstance(dock, GraphDock):
            return False
        if self.result_content_handler is not None:
            self.result_content_handler.load_into_dock(dock, list(result_set_ids))
        return bool(dock.content.result_sets.pending_ids)

    def _finish_filling(self, dock_id: str) -> None:
        """A tab being filled has nothing left to read: it stays if its Graph
        recipe holds anything -- landed or missing (dock §1.413 b.4); one that
        holds nothing -- every channel of a new drop failed (b.5) -- would say
        "Loading" forever, so it closes."""
        dock = self.find_dock_by_id(dock_id)
        if not isinstance(dock, GraphDock):
            return
        if self.open_tabs.settle_reopened(dock) and self.filter_routing is not None:
            # The rounds drawn while it landed decided nothing:
            # this one does, against everything the tab holds now.
            self.filter_routing.refresh_and_apply_for_focused_dock()
        if dock.graph_recipe.is_empty:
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

    def _connect_dock_signals(self, dock_instance: GraphDock):
        """Binds every GraphDock signal to the Workspace step that answers it."""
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
        dock_instance.sig_missing_removed.connect(self._mark_project_dirty)
        # Order-curve partners are looked up among a graph's curves.
        if isinstance(dock_instance, GraphDock):
            dock_instance.sig_content_or_mask_changed.connect(
                lambda d=dock_instance: self.companion_curves.handle_curves_added(d)
            )
        dock_instance.sig_content_or_mask_changed.connect(
            lambda d=dock_instance: self._notify_evaluation_card(d)
        )
        dock_instance.sig_content_or_mask_changed.connect(
            lambda d=dock_instance: self._read_shown_spectrogram(d)
        )

    def _read_shown_spectrogram(self, dock) -> None:
        """A Shown spectrogram without its values has them read in the
        background (results §1.379 b.1); a failed read drops its channel again."""
        dock.tab_channels.run_shown_spectrogram_read(
            functools.partial(self._dock_task_port(PURPOSE_SHOWN_SPECTROGRAM), dock.dock_id),
            lambda descriptors: self.route_channel_drop(dock, descriptors),
            lambda text: self.app_context.log(text))

    def _dock_task_port(self, purpose):
        """`port(dock_id, fn, *args, **callbacks)`: `fn` run as a dock task of
        `purpose` -- what a Qt-free owner is lent to start one."""
        return lambda dock_id, fn, *args, **callbacks: self.dock_tasks.run(
            dock_id, fn, *args, purpose=purpose, **callbacks)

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
        """Puts `dock` up as the current tab, under the label built for it;
        its background work runs under the tab's Job owner from now on."""
        self.dock_tasks.open_tab(dock.dock_id)
        tab_idx = self.tabs.addTab(dock, tab_label.label)
        self.tabs.setTabToolTip(tab_idx, tab_label.tooltip)
        self.tabs.setCurrentIndex(tab_idx)

    def _result_set_files(self, ids) -> Dict[str, str]:
        session = self.app_context.project_session
        return resolve_result_set_files(session.project, session.path, ids)

    def _project_path(self):
        """The project file's path; None while the project is Untitled."""
        return getattr(getattr(self.app_context, "project_session", None), "path", None)

    def capture_open_tabs_spec(self) -> List[Dict[str, Any]]:
        """`self.tabs` -> one `TabSpec` dict per live analytical dock (see `OpenTabs.capture`)."""
        return self.open_tabs.capture()

    def _open_tab_channels(self) -> List[TabChannels]:
        """The `TabChannels` of every open graph."""
        return [dock.tab_channels for dock in self._open_docks()
                if isinstance(dock, GraphDock)]

    def restore_open_tabs(self) -> None:
        """Rebuilds every dock the project's `open_tabs` recorded (see `OpenTabs.restore`)."""
        self.open_tabs.restore()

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
            dock = self.tabs.widget(index)
            if dock is placeholder:
                continue
            self.close_dock(dock, mark_work_changed=False)

    def set_tab_custom_label(self, dock: GraphDock, label: str) -> None:
        """Sets a custom user label on `dock` (#847); a dock no longer open is ignored (AS02)."""
        if not holds_tab(self.tabs, dock) or dock is self.placeholder_graph:
            return
        dock.custom_tab_label = label
        update_dock_tab_label(dock)
        self._mark_project_dirty()

    def reset_tab_label(self, dock: GraphDock) -> None:
        """Resets `dock` to its automatic label (#847); a dock no longer open is ignored (AS02)."""
        if not holds_tab(self.tabs, dock) or dock is self.placeholder_graph:
            return
        dock.custom_tab_label = None
        update_dock_tab_label(dock)
        self._mark_project_dirty()

    def close_specific_tab(self, index: int):
        """The tab's close button: closes the tab at `index` through
        `close_dock` as a close of the user's; an index out of range is ignored."""
        if index < 0 or index >= self.tabs.count():
            return
        target_widget = self.tabs.widget(index)
        if not target_widget:
            return

        self.close_dock(target_widget)

    def close_dock(self, dock, *, mark_work_changed: bool = True) -> None:
        """
        The one way a tab ends, whoever asks: the user, a project swap, or a
        fresh open that failed. Only the user's close is a Work change; the
        other two pass `mark_work_changed=False` (#640, #1061). Looks the tab
        up by its dock, so a stale captured index never removes the wrong one.
        The Home Workspace comes back when this was the last tab, or the
        workspace would accept no drop.
        """
        index = self.tabs.indexOf(dock)
        if index == -1:
            return

        # The Home Workspace is never closed (see show_home_tab); its tab has
        # no close button, and this guards every other way of asking.
        if dock is self.placeholder_graph:
            return

        self.tabs.removeTab(index)
        self.open_tabs.settle_reopened(dock)

        if mark_work_changed and isinstance(dock, GraphDock):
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
                panel.forget_dock(dock.dock_id, is_change=mark_work_changed)

            dock.plot_widget.clear()

        # The dock is gone -- stop its reads and its computation still in
        # flight; their results have nowhere to land.
        if isinstance(dock, GraphDock):
            tag = dock.dock_id
            self.tab_opening.forget(tag)
            self.missing_result_set_check.forget(tag)
            self.dock_tasks.close_tab(tag)
            self.tab_refresh.note_tab_closed(tag)
            self.tab_cache_files.close_tab(tag)

        dock.setParent(None)
        if self.tab_strip is not None:
            self.tab_strip.forget(dock)
        dock.deleteLater()

        if self.tabs.count() == 0:
            self.show_home_tab()

        if self.workspace_layout is not None:
            self.workspace_layout.save_state()

    # --- Delegated: the jobs beside the tab lifecycle (#1302) ---

    def refresh_active_tab(self, analysis_kind: str, *, silent_if_nothing: bool = False) -> Optional[str]:
        """`TabRefresh.refresh_active_tab`."""
        return self.tab_refresh.refresh_active_tab(analysis_kind, silent_if_nothing=silent_if_nothing)

    def refresh_last_n_curves(self, n: int) -> None:
        """`TabRefresh.refresh_last_n_curves`."""
        self.tab_refresh.refresh_last_n_curves(n)

    def watch_refreshes(self, *, started: Callable[[str], None], closed: Callable[[str], None]) -> None:
        """`TabRefresh.watch_refreshes`."""
        self.tab_refresh.watch_refreshes(started=started, closed=closed)

    def set_auto_refresh_quiet(self, dock_id: str) -> None:
        """`TabRefresh.set_auto_refresh_quiet`."""
        self.tab_refresh.set_auto_refresh_quiet(dock_id)

    def bind_tool_switches(self, buttons: Dict[str, Any]) -> None:
        """`ToolSwitches.bind_tool_switches`."""
        self.tool_switches.bind_tool_switches(buttons)

    def toggle_tool_switch(self, key: str) -> None:
        """`ToolSwitches.toggle_tool_switch`."""
        self.tool_switches.toggle_tool_switch(key)

    def apply_tool_switches(self, changed: Dict[str, bool]) -> None:
        """`ToolSwitches.apply_tool_switches`."""
        self.tool_switches.apply_tool_switches(changed)

    def open_cursor_settings(self) -> None:
        """`ToolSwitches.open_cursor_settings`."""
        self.tool_switches.open_cursor_settings()

    def open_track_cursor_settings(self) -> None:
        """`ToolSwitches.open_track_cursor_settings`."""
        self.tool_switches.open_track_cursor_settings()

    def forget_curve_metadata(self) -> None:
        """`OpenGraphs.forget_curve_metadata`."""
        self.open_graphs.forget_curve_metadata()

    def toggle_band_rms_cursors(self, enabled: bool) -> None:
        """`OpenGraphs.toggle_band_rms_cursors`."""
        self.open_graphs.toggle_band_rms_cursors(enabled)

    def apply_highlight_opacity(self) -> None:
        """`OpenGraphs.apply_highlight_opacity`."""
        self.open_graphs.apply_highlight_opacity()

    def apply_track_table_opacity(self) -> None:
        """`OpenGraphs.apply_track_table_opacity`."""
        self.open_graphs.apply_track_table_opacity()

    def apply_graph_performance_settings(self) -> None:
        """`OpenGraphs.apply_graph_performance_settings`."""
        self.open_graphs.apply_graph_performance_settings()

    def replot_time_docks_for_unit_change(self) -> None:
        """`OpenGraphs.replot_time_docks_for_unit_change`."""
        self.open_graphs.replot_time_docks_for_unit_change()

    def replot_docks_for_x_axis_unit_change(self) -> None:
        """`OpenGraphs.replot_docks_for_x_axis_unit_change`."""
        self.open_graphs.replot_docks_for_x_axis_unit_change()

    def rebuild_active_dock_display_settings(self, expected_kind: Optional[str] = None) -> None:
        """`OpenGraphs.rebuild_active_dock_display_settings`."""
        self.open_graphs.rebuild_active_dock_display_settings(expected_kind)

    def finish_tab_cache_writes(self, show_note=None, timeout_ms: int = 60000) -> bool:
        """`tab_cache_wait.wait_for_tab_cache_writes` for this workspace's Tab cache
        -- before the application closes and before Save As."""
        return wait_for_tab_cache_writes(self.tab_cache_files.has_writes_in_flight, self.job_runner.job_finished,
                                         show_note=show_note, timeout_ms=timeout_ms)
