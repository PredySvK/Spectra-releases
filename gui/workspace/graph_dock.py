# =====================================================================
# FILE: gui/workspace/graph_dock.py
# =====================================================================
"""
GraphDock: one graph tab's PyQtGraph canvas, the one graph tab class of every
Analysis kind, the spectrogram's too (dock §1.378, #1204). What it holds lives
in its view_models.plot.GraphContent (``content``): curves and spectrograms,
one of them shown. The dock draws each change to it (_on_curves_changed), lists
the spectrograms it holds beside the canvas for the user to pick the shown one,
takes channel drops and hosts the Band RMS cursors, the Track cursor and
Legend Settings. Its ``analysis_kind`` decides what a drop computes, which
Result set kinds it takes and the ribbon.

Where things are, in file order:

- `_GraphRestore` -- which tools an update puts back after drawing.
- `GraphDock` class body -- its attributes and signals, each with what it is for.
- `__init__`, `init_ui` -- content, tab channels, canvas, spectrogram list,
  and the mixins' own `_init_*`.
- Drawn state -- `drawn_spectrogram`, `image_item`, `lut_widget`,
  `color_bar_axis`; log axes (`apply_logarithmic_axes`, `log_x_floor`).
- What is visible -- `visible_traces`, `shown_traces`, `all_traces`,
  `drawn_curves` (the Cursor and the Track cursor read the drawn canvas, not the
  requested content, with one Curve metadata read per image; `forget_curve_metadata`).
- Drawing -- `_on_curves_changed` (every content change enters here) ->
  `_update_graph` (reason -> settled image and tools) -> `_draw_all`,
  `_draw_trace`, `_restore_graph_tools`; spectrogram list, rendering mode, title.
- Taking curves -- `clear_plot`, `add_curve`, `land_channel`.
- Viewport clipping and downsampling -- `iter_all_plot_items`,
  `apply_viewport_clipping`, `resizeEvent`.
- Dragging the dock's channels out -- `mousePressEvent`, `mouseMoveEvent`.

Behaviour mixed in from sibling modules of gui/workspace: `channel_drop_target`
(drops in), `band_rms_cursors`, `track_cursor`, `cursor`, `highlight`,
`legend_settings`, `graph_display` (display settings rebuild).
"""

import json
import uuid
from dataclasses import replace
from enum import Enum, auto
import pyqtgraph as pg
import numpy as np
from PySide6.QtWidgets import QHBoxLayout, QApplication, QWidget
from PySide6.QtCore import QTimer, Qt, QPoint, QMimeData, Signal
from PySide6.QtGui import QDrag
from typing import Optional, List, Dict, Any, Iterable, Mapping, Tuple

from core.axis_projections import (
    AxisScreenRule, XAxisDisplay, resolve_log_axis_floor,
)
from core.data_block import NVHDataBlock
from orchestration.channel_drop import PendingDrops
from orchestration.companion_curves import CompanionCurvesState
from orchestration.tab_channels import build_tab_channels
from orchestration.trace_filter import resolve_curve_metadata_sources
from session.open_tabs import GraphRecipe
from view_models.cursor import read_curve_metadata
from view_models.analysis_kinds import (
    ANALYSIS_SPECTRUM,
    ANALYSIS_TIME,
    resolve_curve_analysis_kind,
)
from core.benchmark import benchmark_step
from core.evaluation import EvaluationConfig
from gui.workspace.graph_render import (
    DrawnGraph, GRAPH_LEGEND_CURVE_LIMIT, build_curve_pen, build_graph_canvas, build_graph_title, draw_graph,
    draw_graph_curve, is_graph_legend_shown, place_graph_x_range,
)
from gui.workspace.plot_title import set_plot_title
from gui.workspace.band_rms_cursors import BandRmsCursorsMixin
from gui.workspace.cursor import CursorMixin
from gui.workspace.display_prefix_axis import DisplayPrefixAxisItem
from gui.workspace.graph_display import GraphDisplayMixin, GraphUpdate
from gui.workspace.highlight import HighlightMixin
from gui.workspace.legend_settings import LegendSettingsMixin
from gui.workspace.missing_rows import MissingRowsMixin
from gui.workspace.track_cursor import TrackCursorMixin
from gui.workspace.channel_drop_target import ChannelDropTargetMixin, CHANNEL_DRAG_MIME
from gui.workspace.secondary_axis import SecondaryAxis
from gui.workspace.spectrogram_list import SpectrogramList
from view_models.plot import (
    AcceptOutcome,
    BandRmsBandMoved,
    CurveAppended,
    CurvesChange,
    CurvesCleared,
    CurvesReplaced,
    DrawnCurveMetadata,
    DrawnCurves,
    DrawnSpectrogram,
    GraphContent,
    resolve_curve_decimation,
    RenderingMode,
    SpectrogramsChanged,
    Trace,
    resolve_rendering_mode,
)


class _GraphRestore(Enum):
    """The tool restoration an update needs after `_update_graph` draws it."""

    NONE = auto()
    # A full draw: Band RMS, Cursor Box, Track cursor and the clipping sweep.
    FULL = auto()
    # One appended curve: the Track cursor once after the batch, the clipping sweep.
    APPEND = auto()
    # The same image, read again (units, legend click): Cursor Box, Track cursor.
    READOUTS = auto()
    # The axes moved (log X / log Y): the Track line is placed on them before
    # the Cursor Box that reads them.
    AXES = auto()


class GraphDock(ChannelDropTargetMixin, BandRmsCursorsMixin, TrackCursorMixin, CursorMixin, HighlightMixin,
                LegendSettingsMixin, MissingRowsMixin, GraphDisplayMixin, QWidget):
    """The graph tab for every Analysis kind, including spectrograms."""

    # Identifies the dock across asynchronous work and saved state; set by
    # GraphDock in __init__.
    dock_id: str
    # The dock's Analysis kind (view_models.analysis_kinds); set by GraphDock in __init__, and Workspace may re-assign it.
    analysis_kind: str
    # The plot the dock draws on; set by GraphDock as it builds its UI.
    plot_widget: pg.PlotWidget
    # The dock's Evaluation configuration, saved with its tab; set by GraphDock.
    evaluation_config: EvaluationConfig
    # The user-assigned Tab label, or None for the built one.
    custom_tab_label: Optional[str] = None
    # The user said "Don't show again" to Auto Refresh's slow-recompute
    # question on this dock (#1054); saved with its tab.
    auto_refresh_quiet: bool = False

    # A channel drag dropped on the dock: the list of channel descriptors
    # (ChannelDropTargetMixin), routed by Workspace.route_channel_drop.
    sig_channels_dropped = Signal(list)
    # A Selection dragged out of the Explorer and dropped on the dock: its name.
    sig_selection_dropped = Signal(str)

    # The dock's own shortcuts for the app-level Cursor / Pin / Highlight
    # switches; Workspace owns the switches and flips them.
    sig_cursor_toggle_requested = Signal()
    sig_cursor_pin_requested = Signal()
    sig_highlight_toggle_requested = Signal()
    # The `T` shortcut for the app-level Track cursor switch, likewise owned by Workspace.
    sig_track_cursor_toggle_requested = Signal()

    # Fired every time this dock ends a change holding more curves than
    # before: the first curve onto an empty dock, a second/third channel
    # dropped in, an added curve (once per coalesced batch that added curves).
    # A Local filter's Channel facet is built from this dock's own traces
    # (filter_routing.refresh_filter_panel), and that only gets re-run on a
    # dock-focus or profile-focus change -- a fresh dock is focused while its
    # model is still None, and a channel added to the focused dock left the
    # panel on the stale trace count. Workspace re-runs the focus routing on
    # this signal. Not emitted on later renders (unit change, refresh): those
    # don't change which channels this dock offers.
    sig_trace_added = Signal()

    # Fired every time this dock's drawn content or its Trace-filter mask
    # could have changed: after every drawn change (a mask change via
    # set_trace_filter, a full model rebuild, a curve removed, a curve appended).
    # The Evaluation card is the one
    # listener -- one signal at this chokepoint instead of a recompute call
    # threaded through every action that can add/remove/hide a curve
    # (channel drop, live compute, Result Pool load/unload).
    sig_content_or_mask_changed = Signal()
    # The user removed a missing channel or result set: the project changed (dock §1.413 b.4).
    sig_missing_removed = Signal()

    # The most drawn curves a dock still gives legend rows (graph_render).
    _LEGEND_CURVE_LIMIT = GRAPH_LEGEND_CURVE_LIMIT

    def __init__(self, parent=None, app_context=None, analysis_kind: str = ANALYSIS_TIME):
        super().__init__(parent)

        # Handed in at construction rather than discovered by climbing
        # self.window().workspace_frame.app_context: a dock built this way can be
        # tested by passing a stub context (or none) directly, with no live
        # window hierarchy behind it. May be None (e.g. the startup placeholder,
        # which never plots real data) -- every read below tolerates that.
        self.app_context = app_context

        # Identifies this dock across an asynchronous round trip. A computation
        # request carries it out and the finished signal carries it back, so the
        # result lands on the dock that asked for it even if the user has since
        # switched tabs -- which on a large file is several seconds of opportunity.
        # Random rather than counted: a restored dock takes back the id it was
        # saved with (Workspace.open_empty_graph_tab, ADR §1.94), and a fresh one must
        # never collide with that.
        self.dock_id: str = f"graph-{uuid.uuid4().hex}"

        # What this dock is showing -- one of view_models.analysis_kinds'
        # ANALYSIS_* names. Ribbon
        # actions and the drop router both branch on it. Before it existed they
        # guessed -- from isinstance plus the presence of a run_index, which a
        # spectrum tab and an order tab both satisfy, and from the text of the
        # bottom axis label. The spectrogram's is one more kind of this same
        # class (#1204): it decides what a drop computes, not how it is drawn.
        self.analysis_kind: str = analysis_kind

        # What this dock holds, its CONTEXT.md "Graph content" (#272, dock
        # §1.378): the PlotModel, the Trace filter mask and the
        # visibility decision through it, the pen slots, the applied mask key,
        # the Band RMS band and the result sets loaded or being read
        # (content.result_sets: what Load Result Sets, the Result Pool, a
        # deleted set and the open-tabs capture go through). Content reports enter
        # _on_curves_changed; _update_graph owns drawing and tool restoration.
        # What the tab holds as the user decided it, what a Save writes (dock
        # §1.413): a drop accepted or a set checked changes it at once; what
        # lands only fills in its channels' details (_on_curves_changed).
        self.graph_recipe = GraphRecipe()
        self.content = GraphContent(on_change=self._on_curves_changed)
        # What the tab holds of its channels -- these curves and the tachos
        # its drops already read: what a drop, a Refresh,
        # the capture and a moved file go through.
        self.tab_channels = build_tab_channels(self.content, self.graph_recipe)
        self.pending_drops = PendingDrops()
        self._init_missing_rows()
        # A decision of the Graph recipe may change what the graph shows as missing.
        self.graph_recipe.watch_changes(lambda: self._update_graph(GraphUpdate.MISSING_ROWS))
        self.companion_curves = CompanionCurvesState()
        # The dock's Evaluation configuration:
        # evaluation algorithm name, parameters, and whether to respect the trace filter.
        # Persisted into TabSpec. Single values are recomputed on demand, not stored.
        self.evaluation_config: EvaluationConfig = EvaluationConfig()
        # The right-hand Y axis for an incompatible-unit curve. Owns its own
        # ViewBox, range sync and legend entries -- see gui.workspace.secondary_axis.
        # Assigned in init_ui once plot_widget exists.
        self.secondary_axis: Optional[SecondaryAxis] = None
        # The actual canvas state. Requested content may differ while a reference
        # is loading; tools read this state until a new draw commits (§1.386).
        self._drawn_graph = DrawnGraph(XAxisDisplay("", ""), [], None)
        # The drawn image's Curve metadata, read once per curve and field (cursors §1.261 point 8).
        self._curve_metadata = DrawnCurveMetadata(self._read_curve_metadata)

        self._init_band_rms_cursors()
        self._geometry_initialized: bool = False
        self._drag_start_pos = QPoint()

        self.setAcceptDrops(True)
        self.init_ui()

    @property
    def _x_axis(self) -> XAxisDisplay:
        return self._drawn_graph.x_axis

    @property
    def drawn_spectrogram(self) -> Optional[DrawnSpectrogram]:
        """The spectrogram on the canvas now (None when none is drawn) -- what the tools read."""
        return self._drawn_graph.spectrogram

    @property
    def image_item(self) -> pg.ImageItem:
        """The canvas's image the Shown spectrogram is drawn into (graph_render)."""
        return self._canvas.image_item

    @property
    def lut_widget(self) -> pg.HistogramLUTWidget:
        """The Shown spectrogram's colour bar."""
        return self._canvas.lut_widget

    @property
    def color_bar_axis(self) -> DisplayPrefixAxisItem:
        """The colour bar's axis, in the spectrogram's Display unit."""
        return self._canvas.color_bar_axis

    def init_ui(self):
        """Builds the canvas and the spectrogram list, and starts the cursor, highlight,
        Track cursor and Legend Settings tools on it."""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)

        # The canvas and its drawing are graph_render's, shared with an exported PNG.
        canvas = build_graph_canvas(self._unit_preferences)
        self._canvas = canvas
        self.plot_widget = canvas.plot_widget
        self.secondary_axis = canvas.secondary_axis
        # The axes read the log switches through the dock (§1.276), not the
        # library's own log mode; they exist before the switches do.
        for side, x_axis in (("bottom", True), ("left", False), ("right", False)):
            self.plot_widget.getAxis(side).set_shown_rule_provider(
                lambda x_axis=x_axis: self._shown_value_rule(x_axis=x_axis))
        # A new plot widget draws as main.py configured (OpenGL); every full
        # draw then picks the mode its curves need (_apply_rendering_mode).
        self._rendering_mode = (RenderingMode.OPENGL if pg.getConfigOption('useOpenGL')
                                else RenderingMode.RASTER)
        layout.addWidget(canvas.widget, 1)
        # The spectrograms held, beside the canvas: the user picks the one shown
        # (dock §1.380 b.1). Only a graph holding more than one needs it.
        self.spectrogram_list = SpectrogramList(self._pick_listed, self.open_legend_settings)
        self.spectrogram_list.hide()
        layout.addWidget(self.spectrogram_list)

        self._init_cursor()
        self._init_highlight()
        self._init_track_cursor()
        self._init_legend_settings()
        self._track_cursor_refresh = QTimer(self)
        self._track_cursor_refresh.setSingleShot(True)
        self._track_cursor_refresh.setInterval(0)
        self._track_cursor_refresh.timeout.connect(self.refresh_track_cursor)
        self._connect_logarithmic_axes(self._on_log_x_toggled, self._on_log_y_toggled)

    def _shown_value_rule(self, *, x_axis: bool) -> AxisScreenRule:
        """Where a value as the axis shows it (the Display unit, no X axis unit
        scale) sits on the axis ticks: the rule the axis labels read (§1.276)."""
        return AxisScreenRule(logarithmic=self._logarithmic_axes()[0 if x_axis else 1])

    def _on_log_x_toggled(self, _checked: bool) -> None:
        # Looked up at call time, so a test (or a subclass) sees the call.
        self.apply_logarithmic_axes()

    def _on_log_y_toggled(self, _checked: bool) -> None:
        # A log Y switch leaves the X range as the user left it.
        self.apply_logarithmic_axes(reset_x_range=False)

    def apply_logarithmic_axes(self, *, reset_x_range: bool = True) -> None:
        """The hook a switch of log X / log Y ends in (§1.276): put back on
        screen, through x_screen_rule / y_screen_rule, everything Spectra itself
        places on the axes -- the library only re-transforms the ViewBox and the
        curves it added. Synchronous on the GUI thread: a few values, no curve
        data, no disk. The update protocol restores these in order:
        the secondary axis and its curves, the axis labels, the Band RMS
        band, the X range, the Track cursor line on its native X, and last the
        Cursor Box that reads all of them. ``reset_x_range`` is False for a
        switch of log Y alone, which keeps the X range as the user left it."""
        self._update_graph(GraphUpdate.LOG_X if reset_x_range else GraphUpdate.LOG_Y)

    def log_x_floor(self) -> Optional[float]:
        """The lower edge of a Logarithmic X axis: the smallest positive X of
        the visible curves (§1.276). The one place it is worked out -- the X
        range and the Band RMS band both clip to it."""
        return resolve_log_axis_floor(*(trace.x for trace in self.content.visible.draw))

    def _place_x_range(self) -> None:
        """Put the model's locked X range on the view through x_screen_rule
        (place_graph_x_range)."""
        place_graph_x_range(self.plot_widget, self.content.model, self.content.visible, self.x_screen_rule())

    @property
    def _legend_shown(self) -> bool:
        """Whether the drawn curves get legend rows. A full draw decides it
        afresh; the update protocol redraws in full on the append that
        crosses the limit."""
        return is_graph_legend_shown(self.content.visible, self._LEGEND_CURVE_LIMIT)

    def visible_traces(self) -> List[Trace]:
        """
        This dock's currently drawn curves -- the same visibility decision
        _draw_all() made (Trace filter mask, x-domain fit, third-axis drop),
        not a second one -- the content's own, which Evaluation reads too
        (view_models.evaluation.resolve_evaluation_curves, ADR §1.64 point 3).
        """
        return self.content.visible_traces()

    def shown_traces(self) -> List[Trace]:
        """
        `visible_traces()` less the curves a click on their legend sample hid
        (pyqtgraph's own toggle, #1098) -- what the Cursor Box, Highlight and
        Track cursor read, so none of them finds a curve the user cannot see.
        The toggle lives on the drawn item only: the next redraw shows the
        curve again, and Evaluation keeps reading `visible_traces()`.
        """
        return [trace for trace, item, _pen in self._drawn_graph.curves if item.isVisible()]

    def drawn_curves(self) -> DrawnCurves:
        """What is on screen, as the Cursor and the Track cursor read it: the actual
        canvas, never the requested content while a reference is loading (cursors §1.261)."""
        drawn = self._drawn_graph
        return DrawnCurves(
            traces=tuple(self.shown_traces()), spectrogram=drawn.spectrogram,
            axis_frame=drawn.axis_frame, x_axis=drawn.x_axis, two_axes=self.secondary_axis.is_active,
            metadata=self._curve_metadata,
        )

    def forget_curve_metadata(self) -> None:
        """The Data Pool changed: read the curves' metadata anew and show it in the
        Cursor Box and the Track table now, without a redraw (cursors §1.261 point 9)."""
        self._curve_metadata = DrawnCurveMetadata(self._read_curve_metadata)
        self.refresh_cursor_box()
        self.refresh_track_cursor()

    def _read_curve_metadata(self, trace: Trace, fields: Iterable[str]) -> Mapping[str, Tuple[str, str]]:
        sources = resolve_curve_metadata_sources(
            getattr(self.app_context, "project_session", None), getattr(self.app_context, "pool", None))
        if sources is None:
            return {}
        schema, identity_context = sources
        return read_curve_metadata(
            trace, fields, schema, identity_context.sources_by_path, identity_context.result_set_labels,
        )

    def _follow_legend_toggle(self) -> None:
        """Report a legend visibility change without choosing which tools to restore."""
        self._update_graph(GraphUpdate.LEGEND_VISIBILITY)

    def all_traces(self) -> List[Trace]:
        """
        Same visibility decision as `visible_traces()` (X-domain fit,
        third-axis drop) but with the Trace filter mask always passing --
        the dock adapter's input when Evaluation's "Respect Trace filter"
        toggle is off. The mask is the only
        thing skipped: it is the one CONTEXT.md calls the Trace filter, not
        the other two structural reasons a curve can't be drawn.
        """
        return self.content.all_traces()

    def _on_curves_changed(self, change: CurvesChange) -> None:
        """The one place a change to self.content reaches the screen, and the one
        place the dock's two signals are emitted -- each once, after the
        drawing is settled. A connected slot can call set_trace_filter
        synchronously, which redraws the whole model; emitting before the draw
        finished let that redraw land and then drew the same curve a second
        time (every fresh curve twice in the legend). What landed fills in
        the Graph recipe's details first (`GraphRecipe.apply_landed`)."""
        self.graph_recipe.apply_landed(self.content.channel_records())
        self._update_graph(change)

    def _update_graph(self, change: CurvesChange | GraphUpdate) -> None:
        """Own the transition from a reason to a settled image and tools (§1.386).

        Content notifications leave here only after immediate drawing and tool
        restoration; a reentrant Trace filter therefore sees the committed canvas.
        A cheap append preserves its deferred Track refresh and clipping sweep.
        The grey rows of what is missing go on the legend here alone: after a
        decision of the Graph recipe (`GraphUpdate.MISSING_ROWS`) and after
        every draw that cleared the canvas (#1295).
        """
        if change is GraphUpdate.MISSING_ROWS or self._settle_image(change):
            self.show_missing()

    def _settle_image(self, change: CurvesChange | GraphUpdate) -> bool:
        """`_update_graph`'s image and tools for ``change``; whether the canvas
        was drawn anew (and so cleared)."""
        if change is GraphUpdate.UNIT_PREFERENCES:
            for side in ("bottom", "left", "right"):
                self.plot_widget.getAxis(side).update_display_prefix()
            self._canvas.color_bar_axis.update_display_prefix()
            # Rebuilding reports its content change through this same protocol.
            self.rebuild_with_display_settings(
                settings=replace(self.content.display_settings, prefs=self._unit_preferences()))
            self._restore_graph_tools(_GraphRestore.READOUTS)
            return False
        if change is GraphUpdate.LEGEND_VISIBILITY:
            self._restore_graph_tools(_GraphRestore.READOUTS)
            return False
        if change in (GraphUpdate.LOG_X, GraphUpdate.LOG_Y):
            if self.content.model is None:
                return False
            kept_x_range = (tuple(self.plot_widget.plotItem.vb.viewRange()[0])
                            if change is GraphUpdate.LOG_Y else None)
            self.secondary_axis.apply_logarithmic_axes(self.x_screen_rule(), self.y_screen_rule())
            for side in ("bottom", "left", "right"):
                self.plot_widget.getAxis(side).update_display_prefix()
            self.refresh_band_rms_cursors()
            if kept_x_range is None:
                self._place_x_range()
            else:
                self.plot_widget.setXRange(*kept_x_range, padding=0)
            self._restore_graph_tools(_GraphRestore.AXES)
            return False
        if change is GraphUpdate.X_AXIS_UNIT:
            if not self.content.has_curves and self.content.spectrogram_model is None:
                return False
            self.plot_widget.enableAutoRange()
            self._draw_all(False)
            self._restore_graph_tools(_GraphRestore.FULL)
            return True

        self._offer_logarithmic_axes()
        if isinstance(change, BandRmsBandMoved):
            self._show_band_rms_readout()
            return False
        trace_added = False
        full = False
        appended = False
        first_curve = False
        cleared = isinstance(change, CurvesCleared)
        if cleared:
            self._remove_band_rms_cursors()
            full = True
        elif isinstance(change, SpectrogramsChanged):
            model = self.content.spectrogram_model
            loading = self.content.shown_spectrogram is not None and model is None
            drawn_model = self._drawn_graph.spectrogram_model
            if ((model is not None and model is drawn_model)
                    or (loading and drawn_model is not None)):
                self._show_title()
            else:
                full = True
        elif isinstance(change, CurvesReplaced):
            full = True
            first_curve = change.first_curve
            trace_added = change.curves_added
        elif isinstance(change, CurveAppended):
            trace_added = True
            if change.outcome is AcceptOutcome.HIDDEN_MASK:
                self._show_title()
            elif (change.outcome is AcceptOutcome.NEEDS_RENDER
                    or len(self.content.visible.draw) == self._LEGEND_CURVE_LIMIT + 1
                    or (self._rendering_mode is RenderingMode.RASTER
                        and resolve_rendering_mode([change.trace]) is RenderingMode.OPENGL)):
                full = True
            else:
                with benchmark_step("draw"):
                    self._draw_trace(change.trace)
                    self._show_title()
                appended = True
        else:
            raise TypeError(f"unhandled graph update: {change!r}")
        if full:
            with benchmark_step("draw"):
                self._draw_all(first_curve)
        self._restore_graph_tools(
            _GraphRestore.FULL if full else _GraphRestore.APPEND if appended else _GraphRestore.NONE)
        if cleared:
            self._clear_cursor()
        self._list_spectrograms()
        if trace_added:
            self.sig_trace_added.emit()
        self.sig_content_or_mask_changed.emit()
        return full

    def _restore_graph_tools(self, restoration: _GraphRestore) -> None:
        """Restore tools in the protocol's order; append keeps Track coalesced."""
        if restoration is _GraphRestore.NONE:
            return
        if restoration is _GraphRestore.APPEND:
            self._track_cursor_refresh.start()
            self.apply_viewport_clipping()
            return
        if restoration is _GraphRestore.FULL:
            self.refresh_band_rms_cursors()
        if restoration is _GraphRestore.AXES:
            self.refresh_track_cursor()
        self.refresh_cursor_box()
        if restoration is not _GraphRestore.AXES:
            self.refresh_track_cursor()
        if restoration is _GraphRestore.FULL:
            self.apply_viewport_clipping()

    def _draw_all(self, is_first_trace: bool = False) -> None:
        """
        Draw content.model onto the canvas -- the one place curves, axes, title,
        locked X range and the secondary axis are put on screen.

        add_curve hands blocks to self.content, which builds the model.
        """
        # The one visibility decision (issue #70): mask -> AxisFrame fit ->
        # drop a third secondary unit, taken by self.content. An appended curve
        # is checked against this same result rather than re-deriving a subset.
        visible = self.content.visible

        self.forget_highlight_items()
        # Picked before drawing: the pens follow the mode. The
        # previous plot is cleared by draw_graph, secondary axis included --
        # else its curves survive a replot, e.g. after a global unit change.
        # A graph holding spectrograms alone has no curve to decide it by.
        if visible is not None:
            self._apply_rendering_mode(resolve_rendering_mode(visible.draw))
        drawn = draw_graph(self._canvas, self.content, self.content.axis_frame, prefs=self._unit_preferences(),
                           pen_of=self._curve_pen, logarithmic=self._logarithmic_axes(),
                           legend_limit=self._LEGEND_CURVE_LIMIT)
        self._drawn_graph = drawn
        self._curve_metadata = DrawnCurveMetadata(self._read_curve_metadata)
        for trace, item, pen in drawn.curves:
            self._remember_drawn(trace, item, pen)

        if is_first_trace:
            self.plot_widget.plotItem.showAxis('left')
            self.plot_widget.plotItem.showAxis('bottom')

    def _list_spectrograms(self) -> None:
        """The spectrogram list: the ones the Trace filter lets through, by
        their Curve names, the Shown one marked; shown while more than one is held."""
        listing = self.content.spectrogram_listing()
        self.spectrogram_list.show_listing(listing.names, listing.shown_row)
        self.spectrogram_list.setVisible(listing.visible)

    def _pick_listed(self, row: int) -> None:
        """Pass the picked row to its content owner."""
        self.content.show_listed_spectrogram(row)

    def _draw_trace(self, trace: Trace) -> None:
        """One curve on screen -- primary axis via plot_widget.plot, an
        incompatible unit onto the secondary ViewBox with its own range sync."""
        pen = self._curve_pen(trace)
        item = draw_graph_curve(self._canvas, trace, pen, x_axis=self._x_axis, in_legend=self._legend_shown,
                                x_rule=self.x_screen_rule(), y_rule=self.y_screen_rule(),
                                axis_frame=self.content.axis_frame)
        if item is not None:
            self._drawn_graph.curves.append((trace, item, pen))
            self._remember_drawn(trace, item, pen)

    def _remember_drawn(self, trace: Trace, item: Any, pen: Any) -> None:
        """What the dock layers on a drawn curve: Highlight, and following a
        legend sample click -- the only thing that shows or hides a drawn item (#1098)."""
        self.remember_highlight_item(trace, item, pen)
        item.visibleChanged.connect(self._follow_legend_toggle)

    def _curve_pen(self, trace: Trace) -> Any:
        """The Qt pen ``trace`` is drawn with in the dock's rendering mode."""
        return build_curve_pen(trace, self._rendering_mode)

    def _apply_rendering_mode(self, mode: RenderingMode) -> None:
        """Switch the viewport to ``mode``. Rebuilds the viewport
        widget, so only on a change; the Cursor and Highlight watch the
        viewport for the mouse leaving and are put on the new one."""
        if mode is self._rendering_mode:
            return
        self._rendering_mode = mode
        self.plot_widget.useOpenGL(mode is RenderingMode.OPENGL)
        self._install_hover_viewport_filter()

    def _show_title(self) -> None:
        """Put the graph's title up: the one the curves give (view.title) and,
        when something is hidden, why -- after a full draw and after an append,
        whose new curve can change what the title names (#1072)."""
        set_plot_title(self.plot_widget, build_graph_title(self.content, self._LEGEND_CURVE_LIMIT))
        title = self.content.spectrogram_title
        if self.drawn_spectrogram is not None and self.drawn_spectrogram.title != title:
            self._drawn_graph = replace(
                self._drawn_graph, spectrogram=replace(self.drawn_spectrogram, title=title))

    def _adopt_kind_of(self, block: Optional[Any]) -> None:
        """A spectrum block onto an empty dock makes it a spectrum dock (#454),
        set before drawing so the signals and _display_settings() already see
        it: the first curve's block decides, by the rule its graph's kind is
        decided by (rebuild_with_first_curve_axes). A graph holding spectrograms keeps
        its kind: a curve over them never makes it another tab (#1204)."""
        if (resolve_curve_analysis_kind(getattr(block, "kind", None)) == ANALYSIS_SPECTRUM
                and not self.content.spectrograms):
            self.analysis_kind = ANALYSIS_SPECTRUM

    def clear_plot(self, title: str = ""):
        """
        Empties this dock without drawing anything in place of what was there.

        Resets the secondary axis too: its ViewBox sits on the scene rather
        than in plot_widget.items, so clear() alone
        would leave its curves behind.
        """
        self.content.clear()
        set_plot_title(self.plot_widget, title)

    def add_curve(
        self,
        *,
        x: Optional[np.ndarray] = None,
        y: Optional[np.ndarray] = None,
        source_label: str = "",
        incoming_unit: str = "",
        source_meta: Optional[Dict[str, Any]] = None,
        block: Optional[Any] = None,
        compute_spec: Optional[Dict[str, Any]] = None,
        x_quantity: str = "",
        result_set_id: str = "",
    ) -> Trace:
        """Adds one curve to this dock via self.content.add_curve (#276).

        When empty, the curve puts up the graph's axes and grid; when not
        empty, it is appended. A loop adding
        many curves wraps itself in self.content.coalesce_changes(), so the batch draws and
        sweeps viewport clipping once.
        """
        if not self.content.has_curves:
            self._adopt_kind_of(block)
        return self.content.add_curve(
            x=x,
            y=y,
            source_label=source_label,
            incoming_unit=incoming_unit,
            source_meta=source_meta,
            compute_spec=compute_spec,
            x_quantity=x_quantity,
            result_set_id=result_set_id,
            block=block,
            settings=self._display_settings(),
        )

    def land_channel(self, descriptor: dict, block: NVHDataBlock, tacho_block=None, *,
                     only_if_held: bool = False, location=None) -> bool:
        """The computed waterfall of a dropped channel, in this dock's display
        settings (``GraphContent.land_spectrogram``); True when it landed.
        ``location`` is where a reference found in a result set reads its values."""
        self._clear_cursor()
        return self.content.land_spectrogram(descriptor, block, self._display_settings(),
                                             location=location, tacho_block=tacho_block,
                                             only_if_held=only_if_held) is not None

    def iter_all_plot_items(self) -> List[Any]:
        """Every plot item on this dock -- primary axis plus the secondary one.

        The secondary ViewBox sits on the scene rather than in
        plot_widget.plotItem.items, so a caller that only walks the latter (the
        runtime downsample sweep in Workspace) would silently miss the
        right-axis curves.
        """
        items = list(self.plot_widget.plotItem.items)
        items += self.secondary_axis.iter_curves()
        return items

    def apply_viewport_clipping(self) -> None:
        """Sweep clipping/downsampling across all curves on this dock if geometry has been
        initialized (#276). The one GUI application of ``resolve_curve_decimation``: a resize
        and a Settings change both end here (#665 C27)."""
        if not self._geometry_initialized:
            return
        self._sweep_clip_flag(self.iter_all_plot_items())

    def _sweep_clip_flag(self, items):
        ctx = self.app_context
        prefs = dict(
            render_screen_only=getattr(ctx, "perf_render_screen_only", True),
            downsample_enabled=getattr(ctx, "perf_downsample_enabled", True),
            auto_mode=getattr(ctx, "perf_auto_mode_active", True),
            manual_factor=getattr(ctx, "perf_manual_factor", 1),
        )
        for item in items:
            if not isinstance(item, pg.PlotDataItem):
                continue
            x_data = item.xData
            rule = resolve_curve_decimation(0 if x_data is None else len(x_data), **prefs)
            if (item.opts.get('clipToView') == rule.clip and item.opts.get('autoDownsample') == rule.auto
                    and item.opts.get('downsample') == rule.factor):
                continue  # already in the right state -- updateItems() would be pure waste
            item.setDownsampling(rule.factor, auto=rule.auto, method=None)
            item.setClipToView(rule.clip)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() > 10 and event.size().height() > 10:
            self._geometry_initialized = True
            # `self` as the receiver context, not just the callable: closing the
            # tab within these 50 ms would otherwise fire the timer at an
            # already-deleted C++ widget, which surfaces to the user as the
            # global crash dialog for a purely cosmetic redraw.
            QTimer.singleShot(50, self, self.apply_viewport_clipping)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not (event.buttons() & Qt.MouseButton.LeftButton) or not self.content.has_curves:
            super().mouseMoveEvent(event)
            return

        if (event.position().toPoint() - self._drag_start_pos).manhattanLength() < QApplication.startDragDistance():
            super().mouseMoveEvent(event)
            return

        payload_list = self.content.channel_drop_descriptors()

        if not payload_list:
            super().mouseMoveEvent(event)
            return

        mime_data = QMimeData()
        mime_data.setData(CHANNEL_DRAG_MIME, json.dumps(payload_list).encode("utf-8"))

        drag_session = QDrag(self)
        drag_session.setMimeData(mime_data)
        drag_session.exec(Qt.DropAction.CopyAction)
        event.accept()
