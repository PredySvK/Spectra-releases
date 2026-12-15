"""
Graph render: how a graph's Graph content -- its curves and its Shown spectrogram -- is put on
a pyqtgraph canvas, the one drawing code the docks and an exported PNG share (mcp-tools §1.353).

The one canvas, `build_graph_canvas`, holds the curves over an image and its colour bar, both
hidden while no spectrogram is shown; the one draw function, `draw_graph`, draws a graph's
Graph content in its Axis frame with the log switches (dock §1.378 b.8, b.9). Nothing
here reads the `AppContext` or a dock: the look comes
from the Graph theme tokens (`gui.appearance.GRAPH_TOKENS`, set from the Settings store by
`set_appearance(store.value("theme"), store.value("graph_theme"))`, as `main.py` does), the units from the `UnitPreferences` handed in, the legend from the curves'
own labels (built by the graph's `LegendConfig`; a new graph's is
`session.settings.resolve_legend_default`), the Format and Amplitude from the model the
display settings built. What only an interactive dock has -- the
Cursor, Highlight, Track cursor, Band RMS cursors, logarithmic axes, the OpenGL viewport --
stays in the dock and is layered on top.

The one PNG renderer, `render_graph_png`, draws off screen into PNG bytes, in the app font
(`resolve_app_font`); given a Report graph look the same canvas and draw function draw in
its Graph theme, with larger fonts, a centred title, thicker curves and the legend beside
the plot (spec #1206, #1239). They run on the thread
that owns the `QApplication`; writing the bytes to disk is the caller's.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QBuffer, QByteArray, QCoreApplication, QEvent, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QPen
from PySide6.QtWidgets import QApplication, QHBoxLayout, QWidget

from core.axis_projections import (
    AxisScreenRule, XAxisDisplay, resolve_log_axis_floor, resolve_x_axis_screen_rule,
)
from core.units import UnitPreferences
from gui.appearance import GRAPH_TOKENS, drawn_in_graph_look
from gui.workspace.display_prefix_axis import DisplayPrefixAxisItem
from gui.workspace.highlight import HighlightSample
from gui.workspace.plot_area import style_colour_bar, style_plot_area
from gui.workspace.plot_title import centre_plot_title, set_plot_title
from gui.workspace.secondary_axis import SecondaryAxis
from view_models.plot import (
    DrawnSpectrogram,
    AxisFrame,
    GraphContent,
    HiddenReason,
    PlotModel,
    ReportGraphLook,
    RenderingMode,
    SpectrogramModel,
    Trace,
    VisibleTraces,
    build_drawn_spectrogram,
    format_display_unit,
    resolve_curve_look,
    resolve_graph_x_axis,
    resolve_ordinate_quantity,
    resolve_trace_axis,
)

__all__ = [
    "GRAPH_LEGEND_CURVE_LIMIT",
    "DrawnGraph",
    "GraphCanvas",
    "build_curve_pen",
    "build_graph_canvas",
    "build_graph_title",
    "draw_graph",
    "draw_graph_curve",
    "is_graph_legend_shown",
    "place_graph_x_range",
    "render_graph_png",
    "resolve_app_font",
]

# The most drawn curves a graph still gives legend rows. pyqtgraph's LegendItem
# re-measures every row on each addItem, so a legend costs O(N^2) -- and 2000
# rows are unreadable anyway (#441).
GRAPH_LEGEND_CURVE_LIMIT = 50

# The raster carousel's line styles (view_models.plot.LINE_STYLES) as Qt pens.
# Long dash has no Qt built-in: a custom pattern, in pen widths.
_QT_LINE_STYLES = {
    "solid": Qt.PenStyle.SolidLine,
    "dash": Qt.PenStyle.DashLine,
    "dot": Qt.PenStyle.DotLine,
    "dashdot": Qt.PenStyle.DashDotLine,
    "dashdotdot": Qt.PenStyle.DashDotDotLine,
}
_LONG_DASH_PATTERN = [12, 4]

# The spectrogram's colour map (jet).
_JET_POSITIONS = np.array([0.0, 0.11, 0.34, 0.65, 0.89, 1.0])
_JET_COLOURS = np.array([
    [0, 0, 127, 255],
    [0, 0, 255, 255],
    [0, 255, 255, 255],
    [255, 255, 0, 255],
    [255, 0, 0, 255],
    [127, 0, 0, 255],
], dtype=np.ubyte)
_COLOUR_BAR_WIDTH = 100

# pyqtgraph's own size of a plot title, which a Report graph look scales.
_TITLE_PT = 11.0

# A Report graph's legend beside the plot: px between it and the plot, at most this many
# columns, and its font never smaller than the app font's this many times while its rows
# still do not fit the plot's height.
_LEGEND_GAP = 20
_LEGEND_MAX_COLUMNS = 2
_LEGEND_MIN_FONT_SCALE = 1.0
_LEGEND_FONT_STEP = 0.1

# The font Qt's own Windows platform gives the app (the system message font):
# the `offscreen` platform would pick a decorative fallback per label instead.
_WINDOWS_APP_FONT = ("Segoe UI", 9)

UnitPreferencesProvider = Callable[[], UnitPreferences]


# ---- graph ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class GraphCanvas:
    """A graph's pyqtgraph widget, the right-hand Y axis its incompatible-unit curves use,
    the image under the curves and its colour bar -- the plot and the colour bar side by
    side in ``widget``, the one a dock lays out and a PNG grabs."""

    plot_widget: pg.PlotWidget
    secondary_axis: SecondaryAxis
    widget: QWidget
    image_item: pg.ImageItem
    lut_widget: pg.HistogramLUTWidget

    @property
    def color_bar_axis(self) -> DisplayPrefixAxisItem:
        return self.lut_widget.item.axis


@dataclass(frozen=True)
class DrawnGraph:
    """What ``draw_graph`` put on the canvas: the bottom axis as drawn, each drawn curve with
    its item and pen, the spectrogram as drawn under them and the model it was drawn from
    (both None when none is), and the Axis frame it was all drawn in."""

    x_axis: XAxisDisplay
    curves: List[Tuple[Trace, pg.PlotDataItem, QPen]]
    spectrogram: Optional[DrawnSpectrogram]
    axis_frame: AxisFrame = AxisFrame()
    spectrogram_model: Optional[SpectrogramModel] = None


def build_graph_canvas(unit_preferences: UnitPreferencesProvider) -> GraphCanvas:
    """The one canvas of every graph, empty: Display prefix axes (the right one for curves of
    another unit), Graph theme colours, grid and legend, and an image under the curves with
    its colour bar (jet) beside the plot -- both hidden until a Shown spectrogram is drawn."""
    plot_widget = pg.PlotWidget(
        axisItems={
            side: DisplayPrefixAxisItem(side, unit_preferences_provider=unit_preferences)
            for side in ("bottom", "left", "right")
        }
    )
    plot_widget.setObjectName("GraphPlot")  # Help figure target
    # pyqtgraph shows every axis it is handed; the right one appears only while a
    # curve of another unit needs it (SecondaryAxis).
    plot_widget.plotItem.hideAxis("right")
    style_plot_area(plot_widget)
    plot_widget.showGrid(x=True, y=True)
    plot_widget.addLegend(labelTextColor=GRAPH_TOKENS.axis, sampleType=HighlightSample)
    # PlotItem.addItem/removeItem rebuild the context menu's averaging
    # parameter list from every curve, O(N^2) for a result set of N (#442).
    # No curve here carries plot params, so that list is always empty.
    plot_widget.plotItem.updateParamList = lambda: None

    image_item = pg.ImageItem()
    lut_widget = _build_colour_bar(image_item, unit_preferences)
    lut_widget.hide()

    widget = QWidget()
    layout = QHBoxLayout(widget)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(2)
    layout.addWidget(plot_widget)
    layout.addWidget(lut_widget)
    return GraphCanvas(plot_widget, SecondaryAxis(plot_widget, unit_preferences_provider=unit_preferences),
                       widget, image_item, lut_widget)


def _build_colour_bar(image_item: pg.ImageItem, unit_preferences: UnitPreferencesProvider
                      ) -> pg.HistogramLUTWidget:
    """The colour bar (jet) of ``image_item``, its scale a Display prefix axis."""
    lut_widget = pg.HistogramLUTWidget()
    lut_widget.setImageItem(image_item)
    lut_widget.setFixedWidth(_COLOUR_BAR_WIDTH)
    item = lut_widget.item
    # The replaced axis is a child of the item and linked to its view: drop it from
    # the scene too, or it keeps drawing a second, stale scale (S67-1).
    replaced = item.axis
    item.layout.removeItem(replaced)
    replaced.unlinkFromView()
    replaced.setParentItem(None)
    if replaced.scene() is not None:
        replaced.scene().removeItem(replaced)
    item.axis = DisplayPrefixAxisItem(
        'left',
        unit_preferences_provider=unit_preferences,
        linkView=item.vb,
        maxTickLength=-10,
        parent=item,
    )
    item.layout.addItem(item.axis, 0, 0)
    style_colour_bar(lut_widget)
    lut_widget.gradient.setColorMap(pg.ColorMap(_JET_POSITIONS, _JET_COLOURS))
    return lut_widget


def is_graph_legend_shown(visible: VisibleTraces, legend_limit: int = GRAPH_LEGEND_CURVE_LIMIT) -> bool:
    """Whether the drawn curves get legend rows: not above ``legend_limit`` of them."""
    return len(visible.draw) <= legend_limit


def build_graph_title(content: GraphContent, legend_limit: int = GRAPH_LEGEND_CURVE_LIMIT) -> str:
    """The graph's title, the one rule for every graph: named after the Shown spectrogram
    when the graph holds spectrograms (``GraphContent.spectrogram_title``, or that its
    values are being read), else after its curves (view.title); then, when a curve is
    hidden, why -- never silently show nothing."""
    model, visible = content.model, content.visible
    if content.spectrograms:
        title = content.spectrogram_title
        if content.shown_spectrogram is not None and content.spectrogram_model is None:
            title = f"⏳ Loading {title}..."
    else:
        title = model.view.title if model is not None else ""
    if model is None or visible is None:
        return title
    return _with_hidden_curves(title, model, visible, content.axis_frame, legend_limit)


def _with_hidden_curves(title: str, model: PlotModel, visible: VisibleTraces, axis_frame: AxisFrame,
                        legend_limit: int) -> str:
    """``title`` and, when ``visible`` hid a curve, why."""
    reason = visible.hidden_reason
    if reason is HiddenReason.MASK:
        n = visible.total
        title = f"{title} — Filter hid {n} of {n} curves"
    elif reason is HiddenReason.X_DOMAIN:
        n = visible.total
        title = (
            f"{title} — {n} of {n} curves can't be "
            f"shown against the {model.x_domain or 'current'} axis"
        )
    elif reason is HiddenReason.AXIS_FRAME:
        hidden = visible.axis_frame_dropped
        plural = "s" if hidden != 1 else ""
        title = (
            f"{title} — {hidden} curve{plural} hidden: "
            f"not drawn against the spectrogram's {axis_frame.x_quantity} axis"
        )
    elif reason is HiddenReason.FORMAT:
        hidden = visible.format_dropped
        plural = "s" if hidden != 1 else ""
        title = (
            f"{title} — {hidden} curve{plural} hidden: "
            f"{'; '.join(visible.format_reasons)}"
        )
    elif reason is HiddenReason.THIRD_AXIS:
        dropped = visible.third_axis_dropped
        plural = "s" if dropped != 1 else ""
        title = (
            f"{title} — {dropped} curve{plural} hidden: "
            f"a third Y-axis unit isn't supported"
        )
    if not is_graph_legend_shown(visible, legend_limit):
        # Worded against the limit, not the count, so it holds as curves are appended.
        title = f"{title} — legend hidden above {legend_limit} curves"
    return title


def build_curve_pen(trace: Trace, rendering_mode: RenderingMode) -> QPen:
    """The Qt pen ``trace`` is drawn with in ``rendering_mode``."""
    look = resolve_curve_look(trace.pen, rendering_mode, GRAPH_TOKENS.curve_palette)
    pen = pg.mkPen(color=look.color, width=look.width)
    if look.style == "longdash":
        pen.setDashPattern(_LONG_DASH_PATTERN)
    else:
        pen.setStyle(_QT_LINE_STYLES[look.style])
    return pen


def draw_graph_curve(canvas: GraphCanvas, trace: Trace, pen: QPen, *, x_axis: XAxisDisplay,
                     in_legend: bool, x_rule: AxisScreenRule, y_rule: AxisScreenRule,
                     axis_frame: AxisFrame = AxisFrame()) -> Optional[pg.PlotDataItem]:
    """One curve on the canvas -- primary axis, or onto the secondary axis with its own
    range sync: an incompatible unit, or any curve over a spectrogram
    (``resolve_trace_axis``). X is drawn in ``x_axis``' scale."""
    # connect='finite' breaks the line at NaN instead of drawing through it.
    # Order cuts use NaN to mark speeds where the order sits above Nyquist or
    # below the frequency resolution, and those must read as gaps.
    # The model never holds the rescaled X: the X domain, the Band RMS integration
    # and the Evaluation all keep working in the native unit.
    x = trace.x if x_axis.scale == 1.0 else trace.x * x_axis.scale
    if resolve_trace_axis(trace, axis_frame) != "secondary":
        return canvas.plot_widget.plot(
            x, trace.y,
            name=trace.label if in_legend else None, pen=pen,
            autoDownsample=False, clipToView=False, connect='finite',
        )
    canvas.secondary_axis.ensure(format_display_unit(trace.unit), quantity=resolve_ordinate_quantity(trace))
    return canvas.secondary_axis.add(trace, pen, in_legend=in_legend, x=x, x_rule=x_rule, y_rule=y_rule)


def draw_graph(canvas: GraphCanvas, content: GraphContent, axis_frame: AxisFrame, *, prefs: UnitPreferences,
               pen_of: Callable[[Trace], QPen], logarithmic: Tuple[bool, bool] = (False, False),
               legend_limit: int = GRAPH_LEGEND_CURVE_LIMIT) -> DrawnGraph:
    """The one draw function of every graph (dock §1.378 b.9): clear the canvas and draw
    ``content`` in ``axis_frame`` -- title, axes, the Shown spectrogram as the background
    with its colour bar, and over it the curves the visibility decision drew, each with
    ``pen_of(trace)``. ``prefs`` give the X axis unit, ``logarithmic`` the (log X, log Y)
    switches. The view is put on the spectrogram's extent, or on the curves' locked X
    range (`place_graph_x_range`)."""
    model, visible = content.model, content.visible
    # The secondary ViewBox sits on the PlotItem's scene rather than in
    # plot_widget.items, so clear() never reaches it. Torn down first, else
    # curves from the previous plot survive the replot.
    canvas.secondary_axis.teardown()
    plot_widget = canvas.plot_widget
    plot_widget.clear()
    x_axis = resolve_graph_x_axis(model, prefs, axis_frame)
    x_rule = resolve_x_axis_screen_rule(x_axis, logarithmic[0])
    y_rule = AxisScreenRule(logarithmic=logarithmic[1])
    set_plot_title(plot_widget, build_graph_title(content, legend_limit))

    spectrogram = _draw_background(canvas, content, prefs.x_axis_unit)
    if spectrogram is None and model is not None:
        view = model.view
        plot_widget.getAxis('bottom').set_quantity(model.x_domain)
        plot_widget.getAxis('left').set_quantity(view.y_quantity)
        plot_widget.setLabel('bottom', x_axis.label, x_axis.unit)
        plot_widget.setLabel('left', view.y_label, view.y_unit)

    drawn = []
    if visible is not None:
        in_legend = is_graph_legend_shown(visible, legend_limit)
        for trace in visible.draw:
            pen = pen_of(trace)
            item = draw_graph_curve(canvas, trace, pen, x_axis=x_axis, in_legend=in_legend,
                                    x_rule=x_rule, y_rule=y_rule, axis_frame=axis_frame)
            if item is not None:
                drawn.append((trace, item, pen))

    if spectrogram is not None:
        _lock_view_to(plot_widget, spectrogram)
    elif model is not None and visible is not None:
        place_graph_x_range(plot_widget, model, visible, x_rule)
    return DrawnGraph(x_axis, drawn, spectrogram, axis_frame,
                      content.spectrogram_model if spectrogram is not None else None)


def place_graph_x_range(plot_widget: pg.PlotWidget, model: PlotModel, visible: VisibleTraces,
                        x_rule: AxisScreenRule) -> None:
    """Put the model's locked X range (native unit) on the view through ``x_rule``:
    scaled to the X axis unit, log10 on a Logarithmic X axis. A lower edge with no
    screen position there (0 Hz, a negative rpm) becomes the smallest positive X of
    the visible curves (§1.276); an edge that still has none leaves the range alone."""
    x_range = model.view.x_range
    if x_range is None:
        return
    low, high = x_range
    if x_rule.logarithmic and not x_rule.has_screen_position(low):
        floor = resolve_log_axis_floor(*(trace.x for trace in visible.draw))
        if floor is None:
            return
        low = floor
    edges = (x_rule.to_screen(low), x_rule.to_screen(high))
    if all(np.isfinite(edges)) and edges[0] < edges[1]:
        plot_widget.setXRange(*edges)


# ---- background ----------------------------------------------------------------------------


def _draw_background(canvas: GraphCanvas, content: GraphContent, x_axis_unit: str) -> Optional[DrawnSpectrogram]:
    """The Shown spectrogram as the canvas's background, in the X axis unit
    ``x_axis_unit``, with its colour bar; while there is none with values, an empty image,
    no colour bar, and the grid and the view's own range back for the curves. None when
    nothing is drawn there."""
    plot_widget = canvas.plot_widget
    model = content.spectrogram_model
    # The grid would draw across the image (plot §1.163).
    plot_widget.showGrid(x=model is None, y=model is None)
    canvas.lut_widget.setVisible(model is not None)
    if model is None:
        # clear() took the image off the plot, where even empty it would pull (0, 0)
        # into the auto range.
        if canvas.image_item.image is not None:
            # The image's locked view goes with it: the curves' range is the view's own again.
            canvas.image_item.clear()
            plot_widget.enableAutoRange()
        return None
    # clear() took the image off the plot with the curves; it goes back under them.
    plot_widget.addItem(canvas.image_item)
    canvas.image_item.setZValue(-100)
    drawn = build_drawn_spectrogram(model, x_axis_unit, content.spectrogram_title)
    _draw_image(canvas, drawn)
    return drawn


def _draw_image(canvas: GraphCanvas, drawn: DrawnSpectrogram) -> None:
    """Put ``drawn`` on the canvas's image as given -- axes ascending, units decided
    (#893) -- with its axes and colour bar."""
    plot_widget = canvas.plot_widget
    left_axis = plot_widget.getAxis('left')
    bottom_axis = plot_widget.getAxis('bottom')
    left_axis.set_quantity("frequency")
    bottom_axis.set_quantity(drawn.x_quantity)
    left_axis.setLabel(drawn.y_label, drawn.y_unit)
    bottom_axis.setLabel(text=drawn.x_label, units=drawn.x_unit)

    canvas.image_item.setImage(drawn.z.T, autoLevels=True)
    x_lo, x_hi = drawn.x_extent
    y_lo, y_hi = drawn.y_extent
    canvas.image_item.setRect(pg.QtCore.QRectF(x_lo, y_lo, x_hi - x_lo, y_hi - y_lo))

    canvas.color_bar_axis.setLabel(units=drawn.z_unit)
    canvas.lut_widget.setLevels(float(drawn.z.min()), float(drawn.z.max()))


def _lock_view_to(plot_widget: pg.PlotWidget, drawn: DrawnSpectrogram) -> None:
    """Lock the view to the spectrogram's cell centres."""
    t_min, t_max = float(drawn.x[0]), float(drawn.x[-1])
    f_min, f_max = float(drawn.y[0]), float(drawn.y[-1])
    if t_max <= t_min:
        t_max = t_min + 1.0
    if f_max <= f_min:
        f_max = f_min + 1.0
    plot_widget.getViewBox().disableAutoRange()
    plot_widget.setXRange(t_min, t_max, padding=0.0)
    plot_widget.setYRange(f_min, f_max, padding=0.0)


# ---- off screen -----------------------------------------------------------------------------


def resolve_app_font() -> QFont:
    """The font the app draws with on its own platform: Segoe UI 9 pt on Windows, the
    system's general font elsewhere (mcp-tools §1.353)."""
    if sys.platform == "win32":
        return QFont(*_WINDOWS_APP_FONT)
    return QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)


def _apply_app_font() -> None:
    """Off screen, draw in the app font: the `offscreen` platform would otherwise pick a
    fallback font per label. On a real platform the app already has it."""
    if QGuiApplication.platformName() == "offscreen":
        font = resolve_app_font()
        if QApplication.font() != font:
            QApplication.setFont(font)


def _png_bytes(widget: QWidget, width: int, height: int) -> bytes:
    """``widget`` laid out at ``width`` x ``height`` and drawn into PNG bytes, never shown."""
    widget.resize(width, height)
    image = widget.grab().toImage()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return bytes(data.data())


def render_graph_png(content: GraphContent, prefs: UnitPreferences, *, width: int, height: int,
                     look: Optional[ReportGraphLook] = None) -> bytes:
    """The one PNG renderer: ``content`` drawn as a graph tab draws it -- curves, the Shown
    spectrogram and its colour bar, Graph theme, legend, ``prefs`` units, linear axes,
    raster -- into a ``width`` x ``height`` px PNG; with ``look``, in its Graph theme and
    fonts, the title centred (`_present`)."""
    _apply_app_font()
    with drawn_in_graph_look(look.graph_look if look is not None else None):
        canvas = build_graph_canvas(lambda: prefs)
        canvas.plot_widget.useOpenGL(False)
        try:
            if look is not None:
                _present(canvas, look)
            draw_graph(canvas, content, content.axis_frame, prefs=prefs,
                       pen_of=lambda trace: _build_png_pen(trace, look))
            if look is not None:
                # An axis measures its tick values as it paints them: the larger ones would
                # overlap the axis label until the layout gives the axis its new width.
                _png_bytes(canvas.widget, width, height)
                canvas.plot_widget.plotItem.layout.activate()
                # The legend measures the plot's height as that first grab laid it out.
                _place_legend_beside(canvas, look)
                canvas.plot_widget.plotItem.layout.activate()
                canvas.lut_widget.item.layout.activate()
            return _png_bytes(canvas.widget, width, height)
        finally:
            canvas.secondary_axis.teardown()
            # Headless has no Qt event loop to promptly deliver DeferredDelete.
            # Release the map and curve buffers before queuing widget deletion.
            canvas.image_item.clear()
            canvas.plot_widget.clear()
            canvas.widget.deleteLater()
            # Deliver only this offscreen widget's deletion, not general events.
            QCoreApplication.sendPostedEvents(canvas.widget, QEvent.Type.DeferredDelete)


def _build_png_pen(trace: Trace, look: Optional[ReportGraphLook]) -> QPen:
    """The pen a PNG draws ``trace`` with: the window's (raster), ``look.curve_width`` wide with a look."""
    pen = build_curve_pen(trace, RenderingMode.RASTER)
    if look is not None:
        pen.setWidthF(look.curve_width)
    return pen


class _ReportLegendSample(pg.ItemSample):
    """A Report legend's sample: a line as long as the sample is wide, in its curve's own pen --
    width and dashes -- so a dashed curve reads dashed (#1239)."""

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self.width(), self.height())

    def paint(self, p, *args) -> None:
        if not self.item.isVisible():
            return
        p.setRenderHint(p.RenderHint.Antialiasing)
        p.setPen(pg.mkPen(self.item.opts["pen"]))
        p.drawLine(QPointF(2, 11), QPointF(self.width() - 2, 11))


def _present(canvas: GraphCanvas, look: ReportGraphLook) -> None:
    """Set ``look``'s fonts on a new canvas before anything is drawn on it: axis labels and tick
    values ``look.font_scale`` times the app font, the title as much larger than pyqtgraph's
    own, centred and in ``look.text_colour``, the colour bar as much wider; legend rows
    ``look.legend_font_scale`` times the app font in ``look.text_colour``, their samples
    `_ReportLegendSample`. ``draw_graph`` keeps them: it sets the texts, never their sizes."""
    points = look.font_scale * QApplication.font().pointSizeF()
    tick_font = QFont(QApplication.font())
    tick_font.setPointSizeF(points)
    plot_item = canvas.plot_widget.plotItem
    for axis in [plot_item.getAxis(name) for name in ("bottom", "left", "right")] + [canvas.color_bar_axis]:
        axis.setTickFont(tick_font)
        axis.labelStyle = {"font-size": f"{points:g}pt"}
    plot_item.legend.setLabelTextSize(f"{look.legend_font_scale * QApplication.font().pointSizeF():g}pt")
    plot_item.legend.setLabelTextColor(look.text_colour)
    plot_item.legend.sampleType = _ReportLegendSample
    canvas.lut_widget.setFixedWidth(round(look.font_scale * _COLOUR_BAR_WIDTH))
    plot_item.titleLabel.setAttr("size", f"{look.font_scale * _TITLE_PT:g}pt")
    plot_item.titleLabel.setAttr("color", look.text_colour)
    centre_plot_title(canvas.plot_widget)


def _lay_out_legend(legend: pg.LegendItem, columns: int) -> None:
    """``legend``'s rows in ``columns`` columns filled top to bottom, so curves named alike stay
    together; pyqtgraph's own `setColumnCount` fills them left to right."""
    rows = -(-len(legend.items) // columns)
    for index in range(legend.layout.count() - 1, -1, -1):
        legend.layout.removeAt(index)
    for index, (sample, label) in enumerate(legend.items):
        row, column = index % rows, index // rows
        legend.layout.addItem(sample, row, 2 * column, alignment=Qt.AlignmentFlag.AlignVCenter)
        legend.layout.addItem(label, row, 2 * column + 1)
    legend.columnCount, legend.rowCount = columns, rows
    # Laid out from nothing, each row takes its own height: laid out in the legend's last,
    # taller geometry, the rows would stretch to fill it.
    legend.setGeometry(0, 0, 0, 0)
    legend.layout.activate()
    legend.updateSize()


def _place_legend_beside(canvas: GraphCanvas, look: ReportGraphLook) -> None:
    """
    Move a laid-out canvas's legend out of the plot to its right, its top at the plot's top
    (#1239): one column, two when its rows are taller than the plot, its font smaller -- down
    to ``_LEGEND_MIN_FONT_SCALE`` times the app font -- while even two are; never a row
    dropped. The plot narrows by the legend's width. No legend rows (only a spectrogram, or
    curves past the legend limit): nothing moves.
    """
    plot_item = canvas.plot_widget.plotItem
    legend = plot_item.legend
    if not legend.items:
        return
    for sample, _label in legend.items:
        sample.setFixedWidth(look.legend_sample_length)
    room = plot_item.vb.geometry().height()
    columns = 1
    _lay_out_legend(legend, columns)
    if legend.boundingRect().height() > room:
        columns = _LEGEND_MAX_COLUMNS
        _lay_out_legend(legend, columns)
    app_pt = QApplication.font().pointSizeF()
    scale = look.legend_font_scale
    while legend.boundingRect().height() > room and scale - _LEGEND_FONT_STEP >= _LEGEND_MIN_FONT_SCALE:
        scale -= _LEGEND_FONT_STEP
        for _sample, label in legend.items:
            label.setText(label.text, size=f"{scale * app_pt:g}pt")
        _lay_out_legend(legend, columns)
    legend.setParentItem(plot_item)
    left, top, right, bottom = plot_item.layout.getContentsMargins()
    plot_item.layout.setContentsMargins(left, top, right + legend.boundingRect().width() + _LEGEND_GAP, bottom)
    legend.anchor(itemPos=(1, 0), parentPos=(1, 0), offset=(0, plot_item.vb.geometry().top()))
