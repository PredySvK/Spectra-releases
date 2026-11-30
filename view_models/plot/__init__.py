"""
view_models.plot -- The curves a graph holds, the plot models they are drawn from,
legend formatting and palette configuration.

Architecture:
- View-model floor (Floor 3): How should a plot/spectrogram/curve be shown, without Qt?
- Graph curves: GraphCurves owns which curves one graph holds and is the one way
  a graph is built: it adds curves (add_curve), the first one's plot model picked
  from its block's kind, owns the result-set lifecycle (request_result_sets,
  land_result_set, abandon_result_sets, unload_result_sets), rebuilds them
  (rebuild_units, rebuild_domain, rebuild_*_display) and reports every change
  (CurvesReplaced, CurveAppended, CurvesCleared, BandRmsBandMoved) to the dock that draws them.
  A reopened tab's channel lands at its saved place with its saved pens
  (GraphCurves.placing; build_pen_records / resolve_saved_pens).
- Display settings: DisplaySettings is the one value a graph or a spectrogram is
  built and rebuilt in (unit prefs, spectrum format / amplitude / dB, colour scale,
  order & Overall Level amplitude); resolve_display_settings reads it from the ribbon
  tabs' configs for a dock's Analysis kind (#833), its own RMS/Peak included (ADR §1.62
  point 22).
- Plot models (PlotModel, SpectrogramModel, Trace, Pen, ViewSpec, Annotation):
  the snapshot a dock draws. Mask, HiddenReason and AcceptOutcome describe
  what GraphCurves decided is visible.
- Graph spectrogram: GraphSpectrogram owns the spectrogram one graph holds --
  GraphCurves' counterpart for a 2D map: it holds its channels as a list with the
  Analysis kind's limit (SpectrogramChannel; land_channel), builds the model from a
  block (show_block), rebuilds it in other display settings (rebuild_display) and
  hands every new model to the dock that draws it (#301, #1063). It reads its
  channels as GraphCurves does (user_channel_keys, user_channel_drop_descriptors,
  channel_records -> ChannelRecord), so a Save and a Refresh are one code for both.
- Moved files: a file of the project that moved (Locate, a rename the index pass
  followed) re-points the curves of both at the pool's run of where it sits now
  (GraphCurves.apply_moved_runs, GraphSpectrogram.apply_moved_runs, MovedRuns);
  resolve_moved_run says which run a path moved to (S63-1).
- Band RMS: resolve_band_rms_span says where the band stands on a spectrum,
  build_band_rms_readout what the text beside it says; the dock only draws them.
- Questions the GUI asks about curves it holds: overall_level_band_differs_from_dock,
  traces_kept_after_unload, build_trace_descriptor; build_curve_tab_source gives one
  curve as the TabSource both the Tab label and the graph's title count (#1072).
- Drawn spectrogram: build_drawn_spectrogram turns a SpectrogramModel and the global
  X axis unit into the DrawnSpectrogram -- ascending axes in the displayed unit, the
  matrix in the same order, image extents, axis labels and the colour (Z) unit. The
  dock draws it and the Cursor reads the cell under the mouse from the same one (#893).
  resolve_image_axis_extent gives the span of one image axis (half a bin past each
  end, +-0.5 for a single bin, #665 C28).
- Presentation styling & legend text: base_display_unit, format_display_unit, resolve_carousel_colour;
  legend_reads_curve_metadata and format_curve_metadata_value (a Curve metadata value as text,
  shared with the Cursor Box).
- resolve_ordinate_quantity: "rpm" for a speed curve's Y values, so the Display prefix
  puts a Hz ordinate on the Speed row.
- Rendering mode & curve look: resolve_rendering_mode picks OpenGL or raster
  from the drawn curves (LARGE_CURVE_POINTS); resolve_curve_look turns a Pen's carousel
  slot into a CurveLook (colour + one of LINE_STYLES) for that mode.
- Clipping & downsampling: resolve_curve_decimation turns a curve's point count and the
  Graph Rendering preferences into a CurveDecimation (clip / auto / factor); small curves
  are never decimated, preferences can only switch it off (#665 C27).

The builders behind GraphCurves and GraphSpectrogram are private: which one a
block gets is their decision, not the caller's (#297, #301).

What does NOT belong here: Qt widgets or drawing calls (gui/), deciding what
runs (orchestration/), what project is currently open (session/), which
curves are relevant (selection/), or signal processing computation (signal_processing/).
"""

from ._band_rms_readout import (
    BandRmsSpan,
    build_band_rms_readout,
    resolve_band_rms_span,
)
from ._curve_decimation import (
    CurveDecimation,
    resolve_curve_decimation,
)
from ._curve_identity import (
    resolve_curve_channel_key,
    resolve_order_curve_identity,
)
from ._display_settings import (
    DisplaySettings,
    resolve_display_settings,
)
from ._graph_colours import (
    LARGE_CURVE_POINTS,
    LINE_STYLES,
    resolve_carousel_colour,
    CurveLook,
    HeldPens,
    RenderingMode,
    resolve_curve_look,
    resolve_rendering_mode,
)
from ._graph_curves import (
    BandRmsBandMoved,
    CurveAppended,
    CurvesChange,
    CurvesCleared,
    CurvesReplaced,
    GraphCurves,
    build_pen_records,
    build_trace_descriptor,
    resolve_saved_pens,
)
from ._drawn_spectrogram import (
    DrawnSpectrogram,
    build_drawn_spectrogram,
)
from ._channel_record import (
    ChannelRecord,
)
from ._graph_title import (
    build_curve_tab_source,
)
from ._graph_spectrogram import (
    GraphSpectrogram,
    SpectrogramChannel,
)
from ._image_extent import (
    resolve_image_axis_extent,
)
from ._legend_settings import (
    base_display_unit,
    format_display_unit,
    legend_reads_curve_metadata,
    format_curve_metadata_value,
)
from ._moved_run import (
    MovedRuns,
    resolve_moved_run,
)
from ._plot_model import (
    Annotation,
    Pen,
    PlotModel,
    SpectrogramModel,
    Trace,
    ViewSpec,
)
from ._plot_model_builder import (
    build_compute_spec,
    overall_level_band_differs_from_dock,
    traces_kept_after_unload,
)
from ._trace_display import (
    resolve_ordinate_quantity,
)
from ._visible_traces import (
    AcceptOutcome,
    HiddenReason,
    Mask,
)

__all__ = [
    # Graph curves -- the one owner of a graph's curves
    "BandRmsBandMoved",
    "CurveAppended",
    "CurvesChange",
    "CurvesCleared",
    "CurvesReplaced",
    "GraphCurves",
    "build_curve_tab_source",
    "build_pen_records",
    "resolve_saved_pens",
    "build_trace_descriptor",
    # Order-curve identity -- (file, channel index, order), one composition
    "resolve_curve_channel_key",
    "resolve_order_curve_identity",
    # Graph spectrogram -- the one owner of a graph's spectrogram and its channels
    "GraphSpectrogram",
    "SpectrogramChannel",
    # One channel a graph holds, as a Save writes it -- curves and spectrogram alike
    "ChannelRecord",
    # A file that moved -- the run its curves name from now on
    "MovedRuns",
    "resolve_moved_run",
    # Band RMS -- where the band stands and what its readout says
    "BandRmsSpan",
    "build_band_rms_readout",
    "resolve_band_rms_span",
    # Display settings -- how a graph shows its curves
    "DisplaySettings",
    "resolve_display_settings",
    # Plot models
    "Annotation",
    "Pen",
    "PlotModel",
    "SpectrogramModel",
    "Trace",
    "ViewSpec",
    # The one block -> Trace.compute_spec recipe
    "build_compute_spec",
    # Visibility
    "AcceptOutcome",
    "HiddenReason",
    "Mask",
    # Questions about held curves
    "overall_level_band_differs_from_dock",
    "traces_kept_after_unload",
    # Drawn spectrogram -- what the image, colour bar and Cursor all read (#893)
    "DrawnSpectrogram",
    "build_drawn_spectrogram",
    "resolve_image_axis_extent",
    # Legend & palette
    "base_display_unit",
    "resolve_carousel_colour",
    "HeldPens",
    "format_display_unit",
    "legend_reads_curve_metadata",
    "format_curve_metadata_value",
    # The quantity of a curve's Y values (Display prefix row for a Hz ordinate)
    "resolve_ordinate_quantity",
    # Rendering mode & curve look
    "CurveLook",
    "LARGE_CURVE_POINTS",
    "CurveDecimation",
    "resolve_curve_decimation",
    "LINE_STYLES",
    "RenderingMode",
    "resolve_curve_look",
    "resolve_rendering_mode",
]
