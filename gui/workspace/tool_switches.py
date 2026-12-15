"""
ToolSwitches -- the Tools tab's switches (Cursor, Pin, Highlight, Track
cursor, Track pin, Track cursor highlight) and the Cursor Settings and Track
cursor Settings dialogs behind them, with the dialog's live preview in every
open graph.

The Settings store owns each switch: a click or a shortcut
writes it there, and `apply_tool_switches` -- the store's reaction -- shows
the new state on the ribbon and in every open graph. The Workspace keeps the
public names and delegates here; a graph's own dock signals reach the
switches through it.
"""

from typing import Any, Callable, Dict, List

from gui.workspace.graph_dock import GraphDock


class ToolSwitches:
    """
    The tool switches over one tab widget.

    Public interface
        `bind_tool_switches`, `toggle_tool_switch`, `apply_tool_switches`,
        `open_cursor_settings`, `open_track_cursor_settings`.

    Takes the application context (the Settings store, the cursor field
    lists, the pool's schema), the open graphs and the window a dialog is
    parented to; nothing else of the Workspace.
    """

    def __init__(self, app_context, *, open_docks: Callable[[], List[GraphDock]],
                 parent_window: Callable[[], Any]):
        self._context = app_context
        self._open_docks = open_docks
        self._parent_window = parent_window
        self._buttons: Dict[str, Any] = {}

    def bind_tool_switches(self, buttons: Dict[str, Any]) -> None:
        """Hands over the Tools tab's switch buttons, keyed like the settings they show.

        The Settings store owns each switch; a click writes it there and the button only
        shows what the store holds.
        """
        self._buttons = dict(buttons)
        store = self._context.settings_store
        for key, button in self._buttons.items():
            button.setChecked(bool(store.value(key)))
            button.toggled.connect(
                lambda checked, key=key: self._context.settings_store.apply({key: bool(checked)}))

    def toggle_tool_switch(self, key: str) -> None:
        """A switch's shortcut (`C`, `P`, `H`, `T`): flips the switch in the Settings store."""
        store = self._context.settings_store
        store.apply({key: not store.value(key)})

    def apply_tool_switches(self, changed: Dict[str, bool]) -> None:
        """A Settings store reaction: show the changed switches on the ribbon and in every open graph.

        Run for a click, a shortcut and Reset All Settings alike.
        """
        for key, value in changed.items():
            button = self._buttons.get(key)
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
        ctx = self._context
        dialog = FieldPriorityDialog(
            ctx.pool.schema().master, ctx.cursor_config, self._parent_window(),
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

    def _preview_track_cursor(self, config, table_opacity=None, other_opacity=None) -> None:
        """Track cursor Settings' Auto apply: show the working fields and opacities in every open graph (None ends it)."""
        for dock in self._open_docks():
            dock.set_track_preview(config, table_opacity)
            dock.set_highlight_preview(None if config is None else other_opacity)

    def open_track_cursor_settings(self) -> None:
        """Track cursor Settings: the Track table's own global columns, saved on OK."""
        from gui.dialogs.field_priority_dialog import TRACK_CURSOR_SETTINGS, FieldPriorityDialog
        ctx = self._context
        dialog = FieldPriorityDialog(
            ctx.pool.schema().master, ctx.track_cursor_config, self._parent_window(),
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
