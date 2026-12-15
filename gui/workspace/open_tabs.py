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
(`Workspace.fill_new_tab`). A channel or set that cannot be brought back stays
in the tab's Graph recipe as missing, a line in the log says why, and the tab
opens all the same (dock §1.413 b.4).

A Save writes each tab's Graph recipe (`GraphDock.graph_recipe`, dock §1.413),
never what has landed: a reopened tab is a tab whose Graph recipe came from
the file, so a Save while it still lands writes what the user holds now.

The names of the Tab cache files a tab's channels save are not kept here:
`capture` takes them from the workspace's `tab_cache.TabCacheFiles`; a channel
brings its name back with its drop.
"""

import weakref
from typing import Any, Dict, List, Tuple

from gui.workspace.graph_dock import GraphDock
from orchestration.open_tabs import (
    build_channel_drop_descriptor, build_channel_trace_specs, build_returned_channel_drops, build_tab_spec,
)
from session.open_tabs import (
    RestoreTab, TabSpec, TraceSpec, build_recipe_channel, build_restore_plan, build_unresolved_recipe_channel,
)
from view_models.tab_label import build_tab_source


# Held in the Filter panel's store for the whole synchronous reopen loop: a
# tab's first focus draws a round before its id is known to hold.
_REOPENING = "__reopening__"


class OpenTabs:
    def __init__(self, workspace):
        self._ws = workspace
        # Reopened tabs still landing, whose Filter panel rounds decide nothing
        # yet. Weak, so a closed dock leaves it.
        self._landing: "weakref.WeakSet[Any]" = weakref.WeakSet()

    def settle_reopened(self, dock) -> bool:
        """A reopened tab has landed everything it was given back, or closed:
        the Filter panel's rounds for it decide again. True when
        `dock` was still landing."""
        if dock not in self._landing:
            return False
        self._landing.discard(dock)
        store = self._filter_store()
        if store is not None:
            store.release_landed(dock.dock_id)
        return True

    def _filter_store(self):
        panel = self._ws.filter_panel
        return panel.selection_store if panel is not None else None

    # ---- capture ---------------------------------------------------------
    def _traces(self, dock) -> List[TraceSpec]:
        """The channels of `dock`'s Graph recipe in legend order, each with its
        recipe, Tab cache file and pens (#1062) -- a graph's curves and a
        spectrogram's channels alike, the tacho the user dropped onto one
        included (#1063). A channel not landed yet names the Tab cache file
        it was saved with; a landed one the file `TabCacheFiles` names."""
        context, recipe = self._ws.app_context, dock.graph_recipe
        names = {channel.key: channel.tab_cache_file for channel in recipe.channels if channel.tab_cache_file}
        names.update(self._ws.tab_cache_files.dropped_channel_names(dock.dock_id))
        return build_channel_trace_specs(recipe, context.pool.loaded_runs,
                                         context.project_session.source_location, names)

    def capture(self) -> List[Dict[str, Any]]:
        """
        The workspace's tabs -> one `TabSpec` dict per live analytical dock, in
        tab order: its Graph recipe, landed or not (dock §1.413). The startup
        placeholder is excluded on purpose (session persistence plan, "out of
        scope"); so is a tab whose recipe holds no channel and no result set.
        """
        ws = self._ws
        placeholder = ws.placeholder_graph
        panel = ws.filter_panel
        specs: List[Dict[str, Any]] = []
        for idx in range(ws.tabs.count()):
            dock = ws.tabs.widget(idx)
            if dock is placeholder:
                continue
            if not isinstance(dock, GraphDock):
                continue
            spec = build_tab_spec(
                analysis_kind=dock.analysis_kind,
                dock_id=dock.dock_id,
                traces=self._traces(dock),
                loaded_result_set_ids=list(dock.graph_recipe.result_set_ids),
                shown_set_spectrogram=dock.content.result_sets.shown_set_spectrogram,
                filter_selections=(
                    panel.selection_store.export_local_selections_for_dock(dock.dock_id)
                    if panel is not None else {}
                ),
                evaluation_config=dock.evaluation_config,
                custom_label=dock.custom_tab_label,
                legend_config=dock.content.legend_config,
                auto_refresh_quiet=dock.auto_refresh_quiet,
            )
            if spec is not None:
                specs.append(spec.to_dict())
        return specs

    # ---- missing channels come back --------------------------------------
    def bring_back(self, paths) -> None:
        """Files of the Data Pool are readable again: every open graph drops
        the missing channels of its Graph recipe those files hold again, at
        their places and with their recipes, pens and Tab cache files (dock
        §1.413 b.4). Such a drop is a restore: it marks nothing changed, and
        a channel whose compute fails again stays missing. A disk back may
        hold the project's result sets too: the workspace's
        `MissingResultSetCheck` looks for what the tabs miss of them."""
        ws = self._ws
        context = ws.app_context
        for dock in self._graph_docks():
            recipe = dock.graph_recipe
            drops = build_returned_channel_drops(recipe, dock.accounted_channels(), context.pool.loaded_runs,
                                                 context.project_session.source_location, paths)
            if not drops:
                continue
            for key, descriptor in drops:
                recipe.replace_channel(key, build_recipe_channel(descriptor))
            ws.route_channel_drop(dock, [descriptor for _key, descriptor in drops])
        ws.missing_result_set_check.start()

    # ---- missing result sets come back -----------------------------------
    def missing_result_sets(self) -> Dict[str, Tuple[str, ...]]:
        """Each open graph's result sets its Graph recipe holds that have
        neither landed nor are being read (dock id -> ids): what its legend
        shows as missing."""
        return {dock.dock_id: tuple(dock.missing_result_sets())
                for dock in self._graph_docks() if dock.missing_result_sets()}

    def bring_back_result_sets(self, dock_id: str, ids) -> bool:
        """The files of the result sets ``ids`` the tab ``dock_id`` misses are
        back: those it still misses are read onto it the way a check in the
        Result Pool reads them, the curve-limit question included (dock
        §1.413 b.4). Such a read is a restore: it marks nothing changed, and
        a set whose read fails again stays missing. False when the user
        declined the question."""
        dock = self._ws.find_dock_by_id(dock_id)
        handler = self._ws.result_content_handler
        if not isinstance(dock, GraphDock) or handler is None:
            return True
        wanted = set(ids)
        still_missing = [ref_id for ref_id in dock.missing_result_sets() if ref_id in wanted]
        return handler.load_into_dock(dock, still_missing) if still_missing else True

    def _graph_docks(self) -> List[GraphDock]:
        tabs = self._ws.tabs
        return [dock for dock in (tabs.widget(index) for index in range(tabs.count()))
                if isinstance(dock, GraphDock)]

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
        # The tab's Graph recipe comes from the file (dock §1.413 b.2), a channel
        # the Data Pool does not hold at its place, missing (b.4).
        descriptors = [build_channel_drop_descriptor(c) for c in restored_tab.channels]
        placed = [(c.place, build_recipe_channel(d)) for c, d in zip(restored_tab.channels, descriptors, strict=True)]
        placed += [(u.place, build_unresolved_recipe_channel(u.trace, u.file_path, u.reason))
                   for u in restored_tab.unresolved]
        dock.graph_recipe.add_channels(channel for _place, channel in sorted(placed, key=lambda p: p[0]))
        dock.graph_recipe.add_result_sets(spec.loaded_result_set_ids, fresh=False)
        self._landing.add(dock)
        store = self._filter_store()
        if store is not None:
            store.hold_while_landing(dock.dock_id)
        self._import_filter(dock, spec)
        if spec.shown_set_spectrogram is not None:
            dock.content.result_sets.show_when_landed(spec.shown_set_spectrogram)
        ws.fill_new_tab(dock, descriptors, result_set_ids=spec.loaded_result_set_ids)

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
