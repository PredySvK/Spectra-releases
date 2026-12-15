"""
A graph's Axis frame (CONTEXT.md "Axis frame", dock §1.378 b.4): the pair of
quantities its two axes show -- set by its Shown spectrogram when it has one
(time or speed against frequency), else by its curves. A curve outside the
Axis frame is not drawn (``HiddenReason.AXIS_FRAME``); one inside it is drawn over the
spectrogram on the right-hand axis, the left one being the image's frequency.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from ._plot_model import PlotModel, Trace


@dataclass(frozen=True)
class AxisFrame:
    """The quantities on the bottom (``x_quantity``) and left (``y_quantity``)
    axis; ``""`` is undeclared, which every curve fits. ``by_spectrogram`` says
    the Shown spectrogram set it."""

    x_quantity: str = ""
    y_quantity: str = ""
    by_spectrogram: bool = False


def resolve_axis_frame(model: Optional[PlotModel], shown_block: Optional[Any] = None) -> AxisFrame:
    """The Axis frame of a graph holding the curves of ``model`` and showing the
    spectrogram whose block (values or header only) is ``shown_block``."""
    if shown_block is not None:
        frequency_axis, tracking_axis = shown_block.axes
        return AxisFrame(tracking_axis.quantity, frequency_axis.quantity, by_spectrogram=True)
    if model is None:
        return AxisFrame()
    return AxisFrame(model.x_domain, model.view.y_quantity)


def resolve_trace_axis(trace: Trace, axis_frame: AxisFrame) -> str:
    """The Y axis ``trace`` is drawn on in ``axis_frame``: its own (``Trace.axis``),
    or over a spectrogram always the secondary one -- the primary is the image's."""
    return "secondary" if axis_frame.by_spectrogram else trace.axis



def is_logarithmic_axis_offered(axis_frame: AxisFrame) -> bool:
    """Whether a graph in ``axis_frame`` offers a Logarithmic axis (§1.276): not over
    a Shown spectrogram -- the image is a uniform grid, so a log axis would move
    the axis and leave the picture."""
    return not axis_frame.by_spectrogram
