# =====================================================================
# FILE: orchestration/auto_refresh/_auto_refresh.py
# =====================================================================
"""`AutoRefresh`: which ribbon change recomputes which graph, and when to ask."""

import dataclasses
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

from orchestration.dock_tasks import DockSettled
from view_models.analysis_kinds import resolve_analysis_kind

# An auto refresh that took longer than this asks whether to switch Auto Refresh off.
SLOW_AUTO_REFRESH_SECONDS = 3.0


@dataclass(frozen=True)
class FrontDock:
    """The graph in front: its id and Analysis kind."""

    dock_id: str
    analysis_kind: str


def _resolve_compute_part(analysis_kind: str, settings: Any) -> Dict[str, Any]:
    """The settings minus the kind's display-only parameters -- those re-scale
    the graph at once without a recompute."""
    values = dataclasses.asdict(settings) if dataclasses.is_dataclass(settings) else dict(settings)
    for name in resolve_analysis_kind(analysis_kind).display_only_params:
        values.pop(name, None)
    return values


class AutoRefresh:
    """
    Auto Refresh for every analysis tab, on the GUI thread.

    A ribbon tab publishes its settings after every change
    (`apply_ribbon_settings`); a change of a compute parameter, with the switch
    on, refreshes the graph in front when it is of the tab's Analysis kind.
    Every Refresh that starts -- an auto one or one the user pressed -- is
    told through `note_refresh_started`, so only the one this component
    started is timed. When the graph's work has all landed, `plan_question`
    says whether to ask the user; a refresh during which any of the graph's
    work failed, or one replaced by a newer Refresh, is never asked about.
    """

    def __init__(self, *,
                 is_on: Callable[[], bool],
                 set_on: Callable[[bool], None],
                 front_dock: Callable[[], Optional[FrontDock]],
                 start_refresh: Callable[[str], Optional[str]],
                 is_quiet: Callable[[str], bool],
                 set_quiet: Callable[[str], None],
                 clock: Callable[[], float]):
        self._is_on = is_on
        self._set_on = set_on
        self._front_dock = front_dock
        self._start_refresh = start_refresh
        self._is_quiet = is_quiet
        self._set_quiet = set_quiet
        self._clock = clock
        # The compute part of what each tab last published.
        self._published: Dict[str, Dict[str, Any]] = {}
        # Auto refreshes in flight: dock id -> when it started.
        self._started_at: Dict[str, float] = {}

    # ---- triggers -------------------------------------------------------
    def apply_ribbon_settings(self, analysis_kind: str, settings: Any) -> None:
        """A ribbon tab published `settings` (a DSP config or a mapping)."""
        compute_part = _resolve_compute_part(analysis_kind, settings)
        previous = self._published.get(analysis_kind)
        self._published[analysis_kind] = compute_part
        if previous is not None and previous != compute_part and self._is_on():
            self._refresh_front(analysis_kind)

    def apply_switch(self, on: bool, analysis_kind: str) -> None:
        """The user ticked (or unticked) Auto on the tab of `analysis_kind`;
        ticking it brings the graph in front up to the ribbon at once."""
        self._set_on(on)
        if on:
            self._refresh_front(analysis_kind)

    def _refresh_front(self, analysis_kind: str) -> None:
        front = self._front_dock()
        if front is None or front.analysis_kind != analysis_kind:
            return
        started_at = self._clock()
        dock_id = self._start_refresh(analysis_kind)
        if dock_id is not None:
            self._started_at[dock_id] = started_at

    # ---- what the workspace reports ---------------------------------------
    def note_refresh_started(self, dock_id: str) -> None:
        """Any Refresh of `dock_id` started; it replaces the one in flight."""
        self._started_at.pop(dock_id, None)

    def forget(self, dock_id: str) -> None:
        """`dock_id` closed."""
        self._started_at.pop(dock_id, None)

    def plan_question(self, settled: DockSettled) -> bool:
        """
        Every background task of the graph has landed (its result-set reads
        included): True when an auto refresh of it just finished, nothing of
        it failed, it took longer than `SLOW_AUTO_REFRESH_SECONDS`, the switch
        is still on and the graph was not told to stay quiet -- then gui/ asks
        the user.
        """
        dock_id = settled.dock_id
        started_at = self._started_at.pop(dock_id, None)
        if started_at is None or settled.failed:
            return False
        if self._clock() - started_at <= SLOW_AUTO_REFRESH_SECONDS:
            return False
        return self._is_on() and not self._is_quiet(dock_id)

    def apply_answer(self, dock_id: str, *, turn_off: bool, quiet: bool) -> None:
        """The user's answer: switch Auto Refresh off, keep `dock_id` quiet, or both."""
        if quiet:
            self._set_quiet(dock_id)
        if turn_off:
            self._set_on(False)
