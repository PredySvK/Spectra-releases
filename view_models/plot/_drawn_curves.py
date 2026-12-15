"""What one graph has on screen, for every tool that reads its curves (cursors §1.261 points 7-8)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from core.axis_projections import XAxisDisplay
from core.cursor_config import VALUE_FIELDS

from ._axis_frame import AxisFrame
from ._drawn_spectrogram import DrawnSpectrogram
from ._plot_model import Trace

# A curve's own metadata fields: {key: (label, text)}; a key the curve has no value for is absent.
MetadataMap = Mapping[str, Tuple[str, str]]
MetadataReader = Callable[[Trace, Iterable[str]], MetadataMap]


class DrawnCurveMetadata:
    """The Curve metadata of one drawn image, read once per curve and field.

    The first ask of a field reads it; later asks, on any move of the mouse or
    the Track cursor's line, only look it up. The fields asked are never fixed
    in advance, so a field added in Cursor Settings is read at its first ask
    without a redraw (cursors §1.261 point 4). The graph builds a new one with
    every drawn image and after any change of the Data Pool (point 9).
    """

    def __init__(self, reader: Optional[MetadataReader] = None) -> None:
        self._reader = reader
        # id(trace) -> (the trace, kept alive so its id is not reused; {key: (label, text) or None}).
        self._read: Dict[int, Tuple[Trace, Dict[str, Optional[Tuple[str, str]]]]] = {}

    def read(self, trace: Trace, keys: Iterable[str]) -> Dict[str, Tuple[str, str]]:
        """``{key: (label, text)}`` for every metadata key of ``keys`` the curve has a value for.

        Value fields (X, Y, Z, Curve name, RMS / Peak) are the picked point's, never
        metadata: they are skipped, so a choice of value fields alone reads nothing.
        """
        keys = tuple(key for key in keys if key not in VALUE_FIELDS)
        if self._reader is None or not keys:
            return {}
        _trace, known = self._read.setdefault(id(trace), (trace, {}))
        missing = tuple(key for key in keys if key not in known)
        if missing:
            found = self._reader(trace, missing)
            for key in missing:
                known[key] = found.get(key)
        return {key: known[key] for key in keys if known[key] is not None}


@dataclass(frozen=True, eq=False)
class DrawnCurves:
    """What a graph has on screen, as the Cursor and the Track cursor read it.

    ``traces`` are the drawn curves a click on their legend sample left visible,
    in legend order; ``spectrogram`` the Shown spectrogram as drawn under them;
    ``axis_frame`` the Axis frame they were drawn in, which says the Y axis each
    curve is drawn on (``resolve_trace_axis``) and the X quantity; ``x_axis`` the
    bottom axis as drawn; ``two_axes`` whether the right Y axis is up. All of it
    belongs to the image on screen, never to a requested one still loading
    (point 5). ``metadata`` is the image's one Curve metadata read.
    """

    traces: Sequence[Trace] = ()
    spectrogram: Optional[DrawnSpectrogram] = None
    axis_frame: AxisFrame = AxisFrame()
    x_axis: XAxisDisplay = XAxisDisplay("", "")
    two_axes: bool = False
    metadata: DrawnCurveMetadata = field(default_factory=DrawnCurveMetadata)
