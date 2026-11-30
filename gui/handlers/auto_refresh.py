# =====================================================================
# FILE: gui/handlers/auto_refresh.py
# =====================================================================
"""
Auto Refresh in the window (#1054): the checkbox under each analysis tab's
Refresh, the setting all of them show, and the question after a slow auto
refresh. What recomputes when, and when to ask, is
`orchestration.auto_refresh.AutoRefresh`; this only wires it to the ribbon,
the workspace and the Settings store, and puts the question to the user.
"""

import time
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QMessageBox, QWidget

from core.settings import AUTO_REFRESH_KEY, RIBBON_SWITCH_KEYS
from gui.workspace.workspace_dock import WorkspaceDock
from orchestration.auto_refresh import SLOW_AUTO_REFRESH_SECONDS, AutoRefresh, FrontDock
from orchestration.dock_tasks import DockSettled


def ask_to_turn_auto_refresh_off(parent: Optional[QWidget], graph_label: str) -> Tuple[bool, bool]:
    """The question after a slow auto refresh: (turn it off, don't ask again on this graph)."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("Auto Refresh")
    box.setText(f"Recomputing '{graph_label}' took longer than {SLOW_AUTO_REFRESH_SECONDS:g} s.")
    box.setInformativeText(
        "Auto Refresh recomputes this graph after every parameter change. "
        "Turn Auto Refresh off?")
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    box.button(QMessageBox.StandardButton.Yes).setText("Turn Off")
    box.button(QMessageBox.StandardButton.No).setText("Keep On")
    box.setDefaultButton(QMessageBox.StandardButton.No)
    quiet = QCheckBox("Don't show again for this graph")
    box.setCheckBox(quiet)
    turn_off = box.exec() == QMessageBox.StandardButton.Yes
    return turn_off, quiet.isChecked()


class AutoRefreshHandler:
    """
    One per window. `bind_ribbon_tab` hooks up each analysis tab's checkbox and
    published settings; every checkbox follows the one setting, whoever changed
    it (a click, the question's "Turn Off", the Settings window's reset).
    """

    def __init__(self, workspace, settings_store, *,
                 ask: Callable[[Optional[QWidget], str], Tuple[bool, bool]] = ask_to_turn_auto_refresh_off,
                 clock: Callable[[], float] = time.monotonic,
                 defer: Callable[[Callable[[], None]], None] = lambda fn: QTimer.singleShot(0, fn)):
        self._workspace = workspace
        self._store = settings_store
        self._ask = ask
        self._defer = defer
        self._checks: List[QCheckBox] = []
        self.auto_refresh = AutoRefresh(
            is_on=lambda: bool(settings_store.value(AUTO_REFRESH_KEY)),
            set_on=lambda on: settings_store.apply({AUTO_REFRESH_KEY: on}),
            front_dock=self._front_dock,
            start_refresh=lambda analysis_kind: workspace.refresh_active_tab(analysis_kind, quiet=True),
            is_quiet=self._is_quiet,
            set_quiet=workspace.set_auto_refresh_quiet,
            clock=clock,
        )
        workspace.watch_refreshes(started=self.auto_refresh.note_refresh_started,
                                  closed=self.auto_refresh.forget)
        workspace.dock_tasks.watch_settled(self._on_dock_settled)
        settings_store.subscribe(self._on_settings_changed)

    def bind_ribbon_tab(self, ribbon_tab, analysis_kind: str) -> None:
        """Wire one analysis tab: its Auto Refresh checkbox and its published settings."""
        check = ribbon_tab.cb_auto_refresh
        self._checks.append(check)
        self._show_switch(check)
        check.toggled.connect(lambda on: self.auto_refresh.apply_switch(on, analysis_kind))
        # The tab published once while it was built, before anyone listened.
        self.auto_refresh.apply_ribbon_settings(analysis_kind, ribbon_tab.resolve_published_settings())
        ribbon_tab.sig_settings_published.connect(
            lambda settings: self.auto_refresh.apply_ribbon_settings(analysis_kind, settings))

    # ---- the switch -------------------------------------------------------
    def _show_switch(self, check: QCheckBox) -> None:
        check.blockSignals(True)
        check.setChecked(bool(self._store.value(AUTO_REFRESH_KEY)))
        check.blockSignals(False)

    def _on_settings_changed(self, changed: dict) -> None:
        if changed.keys() & RIBBON_SWITCH_KEYS:
            for check in self._checks:
                self._show_switch(check)

    # ---- the workspace ------------------------------------------------------
    def _front_dock(self) -> Optional[FrontDock]:
        widget = self._workspace.tabs.currentWidget()
        if not isinstance(widget, WorkspaceDock) or widget is self._workspace.placeholder_graph:
            return None
        return FrontDock(widget.dock_id, widget.analysis_kind)

    def _is_quiet(self, dock_id: str) -> bool:
        dock = self._workspace.find_dock_by_id(dock_id)
        return isinstance(dock, WorkspaceDock) and dock.auto_refresh_quiet

    def _on_dock_settled(self, settled: DockSettled) -> None:
        if self.auto_refresh.plan_question(settled):
            # Asked after the landing has drawn, not from inside the job callback.
            self._defer(lambda: self._ask_about(settled.dock_id))

    def _ask_about(self, dock_id: str) -> None:
        dock = self._workspace.find_dock_by_id(dock_id)
        if not isinstance(dock, WorkspaceDock):
            return
        tabs = self._workspace.tabs
        turn_off, quiet = self._ask(tabs.window(), tabs.tabText(tabs.indexOf(dock)))
        self.auto_refresh.apply_answer(dock_id, turn_off=turn_off, quiet=quiet)
