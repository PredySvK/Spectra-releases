"""
How a graph shows what it holds, the one implementation for every graph dock
(#1201): its display settings read off the ribbon, the one rebuild after a
Format, Amplitude, dB, colour scale or Display unit change -- curves and the
Shown spectrogram together, through ``GraphContent.rebuild_display`` -- the
redraw after an X axis unit change, and whether the Logarithmic axis is offered.
"""

from typing import Any, Callable, Optional, Tuple
from enum import Enum, auto

import pyqtgraph as pg

from core.axis_projections import AxisScreenRule, XAxisDisplay, resolve_x_axis_screen_rule
from core.units import UnitPreferences
from gui.workspace.graph_render import GraphCanvas
from view_models.plot import (
    DisplaySettings,
    GraphContent,
    is_logarithmic_axis_offered,
    resolve_display_overrides,
    resolve_display_settings,
)


class GraphUpdate(Enum):
    """Reasons to update the GUI Graph, without choosing its drawing strategy (§1.386)."""

    UNIT_PREFERENCES = auto()
    X_AXIS_UNIT = auto()
    LOG_X = auto()
    LOG_Y = auto()
    LEGEND_VISIBILITY = auto()
    # The Graph recipe took a decision: what the graph shows as missing may differ.
    MISSING_ROWS = auto()


class GraphDisplayMixin:
    """Mixed into GraphDock, ahead of QWidget. The
    dock sets these attributes while it is built and owns ``_update_graph()``."""

    app_context: Any
    analysis_kind: str
    content: GraphContent
    plot_widget: pg.PlotWidget
    _canvas: GraphCanvas
    # The bottom axis as last drawn (DrawnGraph.x_axis).
    _x_axis: XAxisDisplay

    def _unit_preferences(self) -> UnitPreferences:
        if self.app_context is not None and hasattr(self.app_context, "unit_preferences"):
            return self.app_context.unit_preferences()
        return UnitPreferences()

    def _display_settings(self) -> DisplaySettings:
        """The one place a dock reads app_context for how what it holds is
        shown; which ribbon config belongs to which kind is
        resolve_display_settings' (#833). The order cut / Overall Level
        amplitude is this dock's own View/Amplitude."""
        ctx = self.app_context
        return resolve_display_settings(
            self.analysis_kind,
            prefs=self._unit_preferences(),
            spectrum=getattr(ctx, "spectrum_settings", None),
            spectrogram=getattr(ctx, "spectrogram_settings", None),
            order_tracking=getattr(ctx, "order_tracking_settings", None),
            overall_level=getattr(ctx, "overall_level_settings", None),
        )

    def rebuild_with_display_settings(
        self,
        spectrum_format: Optional[str] = None,
        amplitude_mode: Optional[str] = None,
        color_scale: Optional[str] = None,
        decibel_scale: Optional[bool] = None,
        *,
        settings: Optional[DisplaySettings] = None,
    ) -> None:
        """
        Every curve and the Shown spectrogram again in this dock's own display
        settings (_display_settings), an argument overriding one of them (ADR
        §1.60). Synchronous on the GUI thread, < 1 ms: rebuilt in memory from
        the canonical data, no FFT/STFT, no background job.
        """
        self.content.rebuild_display(resolve_display_overrides(
            self.analysis_kind, settings if settings is not None else self._display_settings(), spectrum_format=spectrum_format,
            amplitude_mode=amplitude_mode, decibel_scale=decibel_scale, color_scale=color_scale))

    def apply_unit_preferences(self) -> None:
        """
        Follow changed global unit preferences: the axes' and colour bar's
        display prefixes, the curves and the Shown spectrogram rebuilt from
        their raw data in the new units whatever this dock's Analysis kind
       ,
        then the Cursor Box and the Track cursor. No disk, no DSP.
        """
        self._update_graph(GraphUpdate.UNIT_PREFERENCES)

    def apply_x_axis_unit(self) -> None:
        """Report an X axis unit change; Graph owns the redraw and range restoration."""
        self._update_graph(GraphUpdate.X_AXIS_UNIT)

    def x_screen_rule(self) -> AxisScreenRule:
        """Where a native X (the model's unit) sits on screen right now: the
        X axis unit scale of the axis as last drawn, then log10 on a
        Logarithmic axis (§1.276). Everything placed on X goes through it."""
        return resolve_x_axis_screen_rule(self._x_axis, self._logarithmic_axes()[0])

    def y_screen_rule(self) -> AxisScreenRule:
        """Where a Y value sits on screen right now: as it is, or its log10 on
        a Logarithmic Y axis (§1.276)."""
        return AxisScreenRule(logarithmic=self._logarithmic_axes()[1])

    def _logarithmic_axes(self) -> Tuple[bool, bool]:
        """(log X, log Y) as switched in the plot library's menu (Plot Options >
        Transforms) -- the one place in gui/ that reads those switches (§1.276).
        The state lives in the menu: it belongs to this graph, survives a replot
        and a Refresh, and is never saved into the project."""
        ctrl = self.plot_widget.plotItem.ctrl
        return ctrl.logXCheck.isChecked(), ctrl.logYCheck.isChecked()

    def _connect_logarithmic_axes(self, on_log_x: Callable[[bool], None],
                                  on_log_y: Callable[[bool], None]) -> None:
        """Follow a switch of the menu's Log X / Log Y. Connected after
        PlotItem's own updateLogMode (PlotItem.__init__), so the hook runs with
        the ViewBox and the primary curves already switched."""
        ctrl = self.plot_widget.plotItem.ctrl
        ctrl.logXCheck.toggled.connect(on_log_x)
        ctrl.logYCheck.toggled.connect(on_log_y)

    def _offer_logarithmic_axes(self) -> None:
        """Offer the menu's Log X / Log Y only where the graph's Axis frame allows it
        (is_logarithmic_axis_offered): over a Shown spectrogram they are
        switched off and cannot be switched on. A non-checkable box ignores
        setChecked too, so neither a click nor setLogMode can switch the plot
        library into log mode. Run after every change of what the graph holds."""
        offered = is_logarithmic_axis_offered(self.content.axis_frame)
        ctrl = self.plot_widget.plotItem.ctrl
        for box in (ctrl.logXCheck, ctrl.logYCheck):
            if not offered:
                box.setChecked(False)
            box.setCheckable(offered)
            box.setEnabled(offered)
