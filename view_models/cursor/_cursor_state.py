"""Qt-free state model for the Cursor (a curve or the Shown spectrogram's cell) and Highlight."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional, Sequence, Tuple

from core.cursor_config import CursorConfig
from core.units import UnitPreferences
from view_models.plot import DrawnCurves, DrawnSpectrogram, Trace, resolve_trace_axis

from ._box import build_cursor_box_lines
from ._hit_test import AxisTransform, CursorPoint, resolve_cursor_point
from ._spectrogram import SpectrogramPoint, resolve_spectrogram_pixel


@dataclass(frozen=True)
class CursorView:
    """What the GUI draws after a Cursor / Highlight transition."""

    box_visible: bool = False
    lines: Tuple[Tuple[str, str], ...] = ()
    move_box: bool = False
    crosshair: Optional[Tuple[float, float]] = None
    highlighted_trace: Optional[Trace] = None


@dataclass(frozen=True)
class CursorContext:
    """One drawn graph's reading context, shared by hover and refresh (§1.261).

    The Graph supplies what is on screen (``drawn``, the same DrawnCurves the
    Track cursor reads); the adapter supplies current box settings, never frozen
    with the image. Both transitions format through this same context.
    """

    drawn: DrawnCurves = DrawnCurves()
    config: CursorConfig = CursorConfig()
    prefs: Optional[UnitPreferences] = None

    @property
    def traces(self) -> Sequence[Trace]:
        """The curves on screen the Cursor can pick (``drawn.traces``)."""
        return self.drawn.traces

    @property
    def spectrogram(self) -> Optional[DrawnSpectrogram]:
        """The Shown spectrogram as drawn under the curves (``drawn.spectrogram``)."""
        return self.drawn.spectrogram

    def build_lines(self, point: CursorPoint | SpectrogramPoint) -> Tuple[Tuple[str, str], ...]:
        if isinstance(point, SpectrogramPoint):
            return tuple(build_cursor_box_lines(point, self.config, prefs=self.prefs))
        drawn = self.drawn
        return tuple(build_cursor_box_lines(
            point, self.config, x_unit=drawn.x_axis.unit, x_quantity=drawn.axis_frame.x_quantity,
            two_axes=drawn.two_axes, axis_frame=drawn.axis_frame,
            metadata=drawn.metadata.read(point.trace, self.config.fields), prefs=self.prefs,
        ))


def _match_trace(old_trace: Trace, traces: Sequence[Trace]) -> Optional[Trace]:
    for trace in traces:
        if trace is old_trace:
            return trace
    if old_trace.block is not None:
        for trace in traces:
            if trace.block is old_trace.block:
                return trace
        return None
    if old_trace.y_raw is not None:
        for trace in traces:
            if trace.y_raw is old_trace.y_raw:
                return trace
    return None


def _remap_axis(value: float, old_extent: Tuple[float, float], new_extent: Tuple[float, float]) -> float:
    if old_extent == new_extent:
        return value
    old_lo, old_hi = old_extent
    new_lo, new_hi = new_extent
    span = old_hi - old_lo
    if span == 0.0:
        return new_lo
    mapped = new_lo + (value - old_lo) * (new_hi - new_lo) / span
    return min(max(mapped, new_lo), new_hi)


class CursorState:
    """State of one graph's Cursor and Highlight: one hover and one refresh for curves and the Shown spectrogram."""

    def __init__(self) -> None:
        self._point: Optional[CursorPoint | SpectrogramPoint] = None
        self._drawn_spectrogram: Optional[DrawnSpectrogram] = None
        self._box_visible: bool = False
        self._lines: Tuple[Tuple[str, str], ...] = ()
        self._crosshair: Optional[Tuple[float, float]] = None
        self._highlighted_trace: Optional[Trace] = None

    @property
    def point(self) -> Optional[CursorPoint | SpectrogramPoint]:
        return self._point

    @property
    def box_visible(self) -> bool:
        return self._box_visible

    @property
    def lines(self) -> Tuple[Tuple[str, str], ...]:
        return self._lines

    @property
    def crosshair(self) -> Optional[Tuple[float, float]]:
        return self._crosshair

    @property
    def highlighted_trace(self) -> Optional[Trace]:
        return self._highlighted_trace

    def hover(
        self,
        context: CursorContext,
        transforms: Mapping[str, AxisTransform],
        mouse_px: Optional[Tuple[float, float]],
        *,
        view_pos: Optional[Tuple[float, float]] = None,
        radius_px: float = 10.0,
        cursor_enabled: bool = True,
        pinned: bool = False,
        highlight_enabled: bool = False,
        button_pressed: bool = False,
    ) -> CursorView:
        """Evaluate one mouse move against the drawn context for Cursor and Highlight.

        Curves are hit-tested once in pixels; otherwise read the drawn image
        cell in view coordinates. Positions are None outside the plot.
        """
        traces, spectrogram = context.traces, context.spectrogram
        in_plot = (not button_pressed) and (mouse_px is not None)
        point: Optional[CursorPoint | SpectrogramPoint] = None
        if in_plot and mouse_px is not None and traces and (cursor_enabled or highlight_enabled):
            point = resolve_cursor_point(traces, transforms, mouse_px, radius_px, context.drawn.axis_frame)

        self._highlighted_trace = point.trace if (highlight_enabled and point is not None) else None

        if not cursor_enabled or (not traces and spectrogram is None):
            return self.hide()

        if point is None and in_plot and spectrogram is not None and view_pos is not None:
            point = resolve_spectrogram_pixel(spectrogram, x=view_pos[0], y=view_pos[1])

        if point is None:
            return self._keep_if_pinned(pinned)

        if isinstance(point, SpectrogramPoint):
            self._drawn_spectrogram = spectrogram
            self._crosshair = (point.x, point.y)
        else:
            self._crosshair = None
        lines = context.build_lines(point)
        self._point = point
        if not lines:
            return self._keep_if_pinned(pinned)

        was_visible = self._box_visible
        self._lines = lines
        self._box_visible = True
        return self._view(move_box=not (pinned and was_visible))

    def refresh(self, context: CursorContext, *, cursor_enabled: bool = True) -> CursorView:
        """Read the captured sample or relative image cell on the drawn context.

        Hide the box when its curve or image is no longer readable.
        """
        self._highlighted_trace = None
        if not self._box_visible or not cursor_enabled:
            return self.hide()
        if isinstance(self._point, CursorPoint):
            return self._refresh_curve_point(self._point, context)
        if isinstance(self._point, SpectrogramPoint) and context.spectrogram is not None:
            return self._refresh_spectrogram_point(self._point, context.spectrogram, context)
        return self.hide()

    def _refresh_curve_point(self, old: CursorPoint, context: CursorContext) -> CursorView:
        matched = _match_trace(old.trace, context.traces)
        idx = old.index
        if matched is None or not (0 <= idx < len(matched.x) and idx < len(matched.y)):
            return self.hide()

        point = CursorPoint(
            trace=matched,
            index=idx,
            x=float(matched.x[idx]) * context.drawn.x_axis.scale,
            y=float(matched.y[idx]),
            secondary=resolve_trace_axis(matched, context.drawn.axis_frame) == "secondary",
            distance_px=old.distance_px,
        )
        lines = context.build_lines(point)
        self._point = point
        self._lines = lines
        self._box_visible = bool(lines)
        return self._view(move_box=False)

    def _refresh_spectrogram_point(
        self,
        old: SpectrogramPoint,
        drawn: DrawnSpectrogram,
        context: CursorContext,
    ) -> CursorView:
        if self._drawn_spectrogram is not None:
            x = _remap_axis(old.x, self._drawn_spectrogram.x_extent, drawn.x_extent)
            y = _remap_axis(old.y, self._drawn_spectrogram.y_extent, drawn.y_extent)
        else:
            x, y = old.x, old.y

        point = resolve_spectrogram_pixel(drawn, x=x, y=y)
        if point is None:
            return self.hide()

        self._point = point
        self._drawn_spectrogram = drawn
        self._crosshair = (point.x, point.y)
        lines = context.build_lines(point)
        self._lines = lines
        self._box_visible = bool(lines)
        if not self._box_visible:
            self._crosshair = None
        return self._view(move_box=False)

    def _keep_if_pinned(self, pinned: bool) -> CursorView:
        """Nothing new under the mouse: a pinned box stays as it is, else it hides."""
        if not pinned:
            return self.hide()
        return self._view(move_box=False)

    def leave(self, *, cursor_enabled: bool = True, pinned: bool = False) -> CursorView:
        """The mouse left the plot viewport."""
        self._highlighted_trace = None
        if not cursor_enabled or not pinned:
            return self.hide()
        return self._view(move_box=False)

    def hide(self) -> CursorView:
        """Hide the Cursor Box and crosshair (Cursor switched off or unpinned)."""
        self._point = None
        self._drawn_spectrogram = None
        self._box_visible = False
        self._lines = ()
        self._crosshair = None
        return self._view(move_box=False)

    def clear(self) -> CursorView:
        """Clear all cursor and highlight state (graph cleared or a new block landed)."""
        self._highlighted_trace = None
        return self.hide()

    def _view(self, *, move_box: bool) -> CursorView:
        return CursorView(
            box_visible=self._box_visible,
            lines=self._lines,
            move_box=move_box,
            crosshair=self._crosshair,
            highlighted_trace=self._highlighted_trace,
        )
