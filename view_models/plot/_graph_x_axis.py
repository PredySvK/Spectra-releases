"""The bottom axis of a graph as drawn: its label, unit and scale."""

from __future__ import annotations

from typing import Optional

from core.axis_projections import XAxisDisplay, resolve_x_axis_display
from core.units import UnitPreferences

from ._axis_frame import AxisFrame
from ._plot_model import PlotModel


def resolve_graph_x_axis(model: Optional[PlotModel], prefs: UnitPreferences,
                         axis_frame: Optional[AxisFrame] = None) -> XAxisDisplay:
    """The bottom axis as drawn: read off the Axis frame a Shown spectrogram set, else off
    the model's X domain, in the global X axis unit (issue #459). A model with no X
    domain holds curves with no declared X quantity -- raw time records -- and shows time."""
    if axis_frame is not None and axis_frame.by_spectrogram:
        return resolve_x_axis_display(axis_frame.x_quantity, prefs.x_axis_unit)
    if model is None:
        return XAxisDisplay("", "")
    return resolve_x_axis_display(model.x_domain or "time", prefs.x_axis_unit)
