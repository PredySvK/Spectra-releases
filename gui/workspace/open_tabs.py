"""
The open-tabs lifecycle: capturing the tab set for a Save and rebuilding it on
Open.

`OpenTabs` is owned by `Workspace`, which keeps the public names callers know
(`capture_open_tabs_spec`, `restore_open_tabs`) as thin delegates. The capture
is handed to `ProjectSession.set_open_tabs_capture`, so every write -- not only
an explicit Save -- stores the tabs as they are now.

A tab -- a spectrogram's too (#1063) -- is reopened the way one is opened
(#1062): an empty tab (`Workspace.open_empty_graph_tab`), then a channel drop
of its saved channels with their recipes, Tab cache files, places, pens and
the tacho the user dropped onto one, then a read of its saved result sets
(`Workspace.fill_new_tab`). A channel that cannot be brought back is left out
with a line in the log; a tab left with nothing is not opened.

One fact about a dock lives here instead of as an attribute written onto the
widget, the *restored spec*: the whole saved `TabSpec` the tab was rebuilt from,
kept while the tab is still landing -- so a Save made meanwhile writes what
has not landed yet too.

The names of the Tab cache files a tab's channels save are not kept here:
`capture` takes them from the workspace's `tab_cache.TabCacheFiles`; a channel
brings its name back with its drop.
"""

import weakref
from typing import Any, Dict, List, Optional

from gui.workspace.graph_dock import GraphDock
from gui.workspace.spectrogram_dock import SpectrogramDock
from orchestration.open_tabs import build_channel_drop_descriptor, build_channel_trace_specs, build_tab_spec
from session.open_tabs import RestoreTab, TabSpec, TraceSpec, build_restore_plan
from view_models.tab_label import build_tab_source


# Held in the Filter panel's store for the whole synchronous reopen loop: a
# tab's first focus draws a round before its id is known to hold.
_REOPENING = "__reopening__"


class OpenTabs:
    def __init__(self, workspace):
        self._ws = workspace
        # Weak, so a closed dock takes its state with it.
        self._restored_specs: "weakref.WeakKeyDictionary[Any, TabSpec]" = weakref.WeakKeyDictionary()

    def restored_spec(self, dock) -> Optional[TabSpec]:
        return self._restored_specs.get(dock)

    def forget_restored(self, dock) -> bool:
        """A reopened tab has landed everything it was given back, or closed:
        from now on a Save writes what it holds, and the Filter panel's rounds
        for it decide again. True when `dock` was still landing."""
        if self._restored_specs.pop(dock, None) is None:
            return False
        store = self._filter_store()
        if store is not None:
            store.release_landed(dock.dock_id)
        return True

    def _filter_store(self):
        panel = self._ws.filter_panel
        return panel.selection_store if panel is not None else None

    # ---- capture ---------------------------------------------------------
    def _traces(self, dock) -> List[TraceSpec]:
        """The live channels of `dock` in legend order, each with its recipe,
        Tab cache file and pens (#1062) -- a graph's curves and a spectrogram's
        channels alike, the tacho the user dropped onto one included (#1063)."""
        holder = dock.curves if isinstance(dock, GraphDock) else dock.spectrogram
        context = self._ws.app_context
        return build_channel_trace_specs(holder, context.pool.loaded_runs,
                                         context.project_session.source_location,
                                         self._ws.tab_cache_files.dropped_channel_names(dock.dock_id))

    def capture(self) -> List[Dict[str, Any]]:
        """
        The workspace's tabs -> one `TabSpec` dict per live analytical dock, in
        tab order. The startup placeholder is excluded on purpose (session
        persistence plan, "out of scope"); so is a tab that holds no channel
        and no result set.
        """
        ws = self._ws
        placeholder = ws.placeholder_graph
        panel = ws.filter_panel
        specs: List[Dict[str, Any]] = []
        for idx in range(ws.tabs.count()):
            dock = ws.tabs.widget(idx)
            if dock is placeholder:
                continue
            if not isinstance(dock, (GraphDock, SpectrogramDock)):
                continue
            is_graph = isinstance(dock, GraphDock)
            restored = self.restored_spec(dock)
            spec = build_tab_spec(
                analysis_kind=dock.analysis_kind,
                dock_id=dock.dock_id,
                traces=self._traces(dock),
                restored=restored,
                # Until a reopened tab has landed, its saved channels and
                # result sets are not all on the dock (#384).
                awaiting=restored is not None,
                # A set whose read is still queued is saved too -- a Refresh
                # puts every loaded set back in that state for a moment (#427).
                loaded_result_set_ids=(
                    sorted(dock.curves.loaded_or_pending_result_set_ids) if is_graph else []
                ),
                filter_selections=(
                    panel.selection_store.export_local_selections_for_dock(dock.dock_id)
                    if panel is not None else {}
                ),
                evaluation_config=dock.evaluation_config,
                custom_label=dock.custom_tab_label,
                legend_config=dock.curves.legend_config if is_graph else None,
                auto_refresh_quiet=dock.auto_refresh_quiet,
            )
            if spec is not None:
                specs.append(spec.to_dict())
        return specs

    # ---- restore ---------------------------------------------------------
    def restore(self) -> None:
        """
        Rebuilds every dock the project's `open_tabs` (S5) recorded. Every tab
        goes up first, synchronously, so the tab strip is complete the moment
        the project opens.

        A tab is opened the way a new one is (#1062), a spectrogram too
        (#1063): its saved channels are dropped on it at once -- a drop's work
        already runs on the bounded interactive lane, so eight reopened tabs
        do not read eight files in the same instant -- and its result sets are
        read once they have settled. Each channel lands at its saved place with
        its saved pens, whatever order the computes land in, and is computed
        with its saved recipe -- a spectrogram's against the tacho the user
        dropped onto it, when one was saved --, or shown from its Tab cache
        file; none of it marks the project changed.

        Call once, right after the pool is populated -- `session.data_pool` needs `app_context.pool.loaded_runs` filled in, which
        `restore_pool_from_project` already does synchronously from the
        project's own stored snapshot before this can run (see
        ProjectDocumentHandler.load_project_pool). Same call site as
        `FilterRoutingHandler.restore_filter_state`
        (orchestration.project_swap).
        """
        ws = self._ws
        raw_specs = ws.app_context.project_session.project.open_tabs
        if not raw_specs:
            return

        restore_plan = build_restore_plan(raw_specs, ws.app_context.pool.loaded_runs,
                                          ws.app_context.project_session.source_location)
        for notice in restore_plan.notices:
            if hasattr(ws.app_context, "log"):
                ws.app_context.log(f"WARNING: {notice}")
        store = self._filter_store()
        if store is not None:
            store.hold_while_landing(_REOPENING)
        try:
            for restored_tab in restore_plan.tabs:
                self._reopen_tab(restored_tab)
        finally:
            if store is not None:
                store.release_landed(_REOPENING)

    def _reopen_tab(self, restored_tab: RestoreTab) -> None:
        """An empty tab, its saved filter, then its channels and result sets."""
        ws, spec = self._ws, restored_tab.spec
        dock = ws.open_empty_graph_tab(
            spec.analysis_kind,
            [build_tab_source(c.run_index.file_name, c.channel_meta.name) for c in restored_tab.channels],
            dock_id=spec.dock_id,
            evaluation_config=restored_tab.evaluation_config,
            custom_tab_label=spec.custom_label,
            legend_config=spec.legend_config,
            auto_refresh_quiet=spec.auto_refresh_quiet,
        )
        # What `capture` writes for whatever has not landed yet (#384).
        self._restored_specs[dock] = spec
        store = self._filter_store()
        if store is not None:
            store.hold_while_landing(dock.dock_id)
        self._import_filter(dock, spec)
        ws.fill_new_tab(dock, [build_channel_drop_descriptor(c) for c in restored_tab.channels],
                        result_set_ids=spec.loaded_result_set_ids)

    def _import_filter(self, dock, spec: TabSpec) -> None:
        """The tab's saved Local filter content, applied before anything lands
        on it: the shell applied the active filter against a still-empty
        (profile, dock) selection (T5)."""
        ws, panel = self._ws, self._ws.filter_panel
        if not spec.filter_selections or panel is None:
            return
        panel.selection_store.import_local_selections_for_dock(dock.dock_id, spec.filter_selections)
        if ws.filter_routing is not None:
            ws.filter_routing.apply_active_filter_to_dock(dock)
