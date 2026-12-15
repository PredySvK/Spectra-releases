"""
TabRefresh -- Refresh of the tab in front: the ribbon's Refresh, Refresh Last
N, and Auto Refresh's (#1054). A Refresh drops the channels the tab holds on
it again, so each is a recompute that obeys the ribbon (#1058); what Auto
Refresh hears -- a Refresh that starts, a tab that closes -- and a tab's
"Don't show again" answer live here too.

The Workspace keeps the public names and delegates here; its channel drop
(`route_channel_drop`) is the one way a Refresh reaches a tab.
"""

from typing import Any, Callable, List, Optional

from gui.workspace.graph_dock import GraphDock
from view_models.analysis_kinds import (
    ANALYSIS_ORDERS, ANALYSIS_OVERALL_LEVEL, ANALYSIS_SPECTRUM, resolve_analysis_kind,
)


class TabRefresh:
    """
    Refresh over one tab widget.

    Public interface
        `refresh_active_tab`, `refresh_last_n_curves`, `watch_refreshes`,
        `set_auto_refresh_quiet`, `note_tab_closed` (the Workspace calls it as
        a tab ends).

    Takes the tab in front, a lookup of an open dock by id, the channel drop,
    the project's view-changed mark and the log; nothing else of the
    Workspace.
    """

    def __init__(self, *, current_tab: Callable[[], Any],
                 find_dock_by_id: Callable[[str], Optional[GraphDock]],
                 route_channel_drop: Callable[[GraphDock, list], bool],
                 mark_view_changed: Callable[[], None],
                 log: Callable[[str], None]):
        self._current_tab = current_tab
        self._find_dock_by_id = find_dock_by_id
        self._route_channel_drop = route_channel_drop
        self._mark_view_changed = mark_view_changed
        self._log = log
        # Who hears every Refresh that starts and every dock that closes
        # (watch_refreshes; Auto Refresh, #1054).
        self._refresh_watchers: List[Callable[[str], None]] = []
        self._close_watchers: List[Callable[[str], None]] = []

    def watch_refreshes(self, *, started: Callable[[str], None], closed: Callable[[str], None]) -> None:
        """`started(dock_id)` hears every Refresh that starts (the ribbon's, Refresh
        Last N, Auto Refresh's), `closed(dock_id)` every dock that closes (#1054)."""
        self._refresh_watchers.append(started)
        self._close_watchers.append(closed)

    def note_tab_closed(self, dock_id: str) -> None:
        """The dock `dock_id` has closed: every `closed` watcher hears it."""
        for watcher in self._close_watchers:
            watcher(dock_id)

    def set_auto_refresh_quiet(self, dock_id: str) -> None:
        """The user said "Don't show again" to Auto Refresh's question on this
        dock; saved with its tab (#1054)."""
        dock = self._find_dock_by_id(dock_id)
        if isinstance(dock, GraphDock) and not dock.auto_refresh_quiet:
            dock.auto_refresh_quiet = True
            self._mark_view_changed()

    def _note_refresh_started(self, dock_id: str) -> None:
        for watcher in self._refresh_watchers:
            watcher(dock_id)

    def refresh_active_tab(self, analysis_kind: str, *, silent_if_nothing: bool = False) -> Optional[str]:
        """Recomputes the tab in front, which has to be of `analysis_kind`; the
        id of the dock whose Refresh started, None when none did.
        `silent_if_nothing` (Auto Refresh, #1054) logs nothing when the tab has
        no channel to recompute -- it would on every parameter change."""
        dock = self._require_active_dock(analysis_kind, resolve_analysis_kind(analysis_kind).refresh_action)
        if dock is None:
            return None
        return dock.dock_id if self._refresh_user_channels(dock, silent_if_nothing=silent_if_nothing) else None

    def _refresh_user_channels(self, dock, *, last: Optional[int] = None, silent_if_nothing: bool = False) -> bool:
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
        file at a time, and its siblings still go. A tab with no such channel
        logs why, unless `silent_if_nothing` (Auto Refresh, #1054).
        """
        descriptors = dock.tab_channels.user_channel_drop_descriptors()
        if not descriptors:
            if not silent_if_nothing:
                self._log("WARNING: This tab shows only result sets; there is no channel to recompute.")
            return False
        if last is not None and last >= 1:
            descriptors = descriptors[-last:]
        self._note_refresh_started(dock.dock_id)
        return self._route_channel_drop(dock, descriptors)

    def refresh_last_n_curves(self, n: int) -> None:
        """
        Ribbon "Refresh Last N" (S8, the session persistence plan): the Refresh
        of the N channels added last to the active spectrum/order/Overall Level
        tab, with the ribbon's current config, every other curve left exactly
        as it is -- "I dropped one more comparison channel, only recompute that
        one". It is `_refresh_user_channels` of those channels, the one way a
        Refresh goes (#1070); N covering every channel is a plain Refresh.
        """
        widget = self._current_tab()
        analysis_kind = widget.analysis_kind if isinstance(widget, GraphDock) else None
        if analysis_kind not in (ANALYSIS_SPECTRUM, ANALYSIS_ORDERS, ANALYSIS_OVERALL_LEVEL):
            self._log(
                f"WARNING: Refresh Last {n} needs an active spectrum, order "
                f"tracking or Overall Level tab (current tab is '{analysis_kind or 'empty'}')."
            )
            return

        dock = self._require_active_dock(analysis_kind, f"Refresh Last {n}")
        if dock is not None:
            self._refresh_user_channels(dock, last=n)

    def _require_active_dock(self, analysis_kind: str, action_label: str) -> Optional[GraphDock]:
        """
        Returns the current tab only when it is the kind of analysis this ribbon
        button acts on, and logs a usable reason when it is not.

        The refresh handlers used to accept any GraphDock holding a channel --
        which a spectrum tab and an order tab both do -- so pressing "Extract
        Order Cuts" while a spectrum was in front tried to run order tracking on
        it and failed further downstream on a missing tacho.
        """
        widget = self._current_tab()
        actual = widget.analysis_kind if isinstance(widget, GraphDock) else None

        if actual != analysis_kind:
            self._log(
                f"WARNING: {action_label} needs an active {analysis_kind} tab "
                f"(current tab is '{actual or 'empty'}')."
            )
            return None

        if not isinstance(widget, GraphDock):
            self._log("WARNING: This tab has no source channel to recompute.")
            return None

        return widget
