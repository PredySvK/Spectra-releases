"""
view_models.plot -- What a graph holds, the plot models it is drawn from,
legend formatting and palette configuration.

Architecture:
- View-model floor (Floor 3): How should a plot/spectrogram/curve be shown, without Qt?
- Graph content: GraphContent owns what one graph holds (CONTEXT.md "Graph content"):
  Curves and Spectrograms (Spectrogram, the second item shape), of which one is the
  Shown spectrogram -- dropped ones are shown (land_spectrogram), a loaded set's wait
  (hold_set_spectrograms), the Trace filter promotes the first it lets through, and
  only the shown one holds its values (land_spectrogram_values; dock §1.378,
  results §1.379; a change to them alone is SpectrogramsChanged). It is the one way
  a graph is built: it adds curves (add_curve), each by the one curve builder, the
  first one putting up the graph's axes and kind (dock §1.331), rebuilds them
  (rebuild_display, rebuild_domain) and reports every change
  (CurvesReplaced, CurveAppended, CurvesCleared, BandRmsBandMoved) to the dock that draws them.
  A reopened tab's channel lands at its saved place with its saved pens
  (GraphContent.placing; build_pen_records / resolve_saved_pens).
- Graph result sets: GraphResultSets is the one lifecycle of the result sets a graph
  holds (dock §1.378 b.8), GraphContent.result_sets: which are loaded or pending, and
  request / land (ResultSetLanding) / abandon / unload -- over its GraphContent, which adopts a held live curve
  (adopt_into_result_set) and drops a set's curves (drop_result_set_items).
- Display settings: DisplaySettings is the one value a graph or a spectrogram is
  built and rebuilt in (unit prefs, spectrum format / amplitude / dB, colour scale,
  order & Overall Level amplitude); resolve_display_settings reads it from the ribbon
  tabs' configs for a dock's Analysis kind (#833), its own RMS/Peak included (ADR §1.62
  point 22).
- Plot models (PlotModel, SpectrogramModel, Trace, Pen, ViewSpec, Annotation):
  the snapshot a dock draws. Mask, HiddenReason and AcceptOutcome describe
  what GraphContent decided is visible; AxisFrame (resolve_axis_frame) is the pair of
  quantities its axes show, a curve outside it hidden (dock §1.378 b.4).
- Moved files: a file of the project that moved (Locate, a rename the index pass
  followed) re-points a graph's curves and spectrograms at the pool's run of where
  it sits now (GraphContent.apply_moved_runs, MovedRuns);
  resolve_moved_run says which run a path moved to (S63-1).
- Shown values: resolve_shown_values is the one chain from a curve to the values
  and Unit label the user sees -- its block's Format x Amplitude (the one RMS/Peak
  rule), the global Display unit, dB last; the graph's curves take the same steps,
  the spectrogram and Evaluation call it (#1143); resolve_shown_unit is its Unit
  label alone, for a curve not read yet.
- Band RMS: resolve_band_rms_span says where the band stands on a spectrum,
  build_band_rms_readout what the text beside it says; the dock only draws them.
- Questions the GUI asks about curves it holds: overall_level_band_differs_from_dock,
  traces_kept_after_unload, build_trace_descriptor; build_item_tab_source gives one
  curve as the TabSource both the Tab label and the graph's title count (#1072).
- Drawn spectrogram: build_drawn_spectrogram turns a SpectrogramModel and the global
  X axis unit into the DrawnSpectrogram -- ascending axes in the displayed unit, the
  matrix in the same order, image extents, axis labels and the colour (Z) unit. The
  dock draws it and the Cursor reads the cell under the mouse from the same one (#893).
  Drawn curves: DrawnCurves is what a graph has on screen for the tools that read its
  curves -- the curves left visible, the Shown spectrogram as drawn, the Axis frame and
  bottom axis they were drawn in -- with DrawnCurveMetadata, the image's Curve metadata
  read once per curve and field; the Cursor and the Track cursor both read it (cursors §1.261).
  resolve_image_axis_extent gives the span of one image axis (half a bin past each
  end, +-0.5 for a single bin, #665 C28).
- Report graph look: ReportGraphLook is how a graph is drawn for a slide (Light Graph
  theme, larger fonts, centred black title, thicker curves, the legend beside the plot) --
  an input of the one PNG renderer (spec #1206, #1239).
- Presentation styling & legend text: base_display_unit, format_display_unit, resolve_carousel_colour;
  legend_reads_curve_metadata and format_curve_metadata_value (a Curve metadata value as text,
  shared with the Cursor Box).
- Missing rows: build_missing_rows gives the grey legend row of each channel or result
  set a graph holds but cannot show now, with its reason (dock §1.413 b.4).
- resolve_ordinate_quantity: "rpm" for a speed curve's Y values, so the Display prefix
  puts a Hz ordinate on the Speed row.
- Rendering mode & curve look: resolve_rendering_mode picks OpenGL or raster
  from the drawn curves (LARGE_CURVE_POINTS); resolve_curve_look turns a Pen's carousel
  slot into a CurveLook (colour + one of LINE_STYLES) for that mode.
- Clipping & downsampling: resolve_curve_decimation turns a curve's point count and the
  Graph Rendering preferences into a CurveDecimation (clip / auto / factor); small curves
  are never decimated, preferences can only switch it off (#665 C27).

The builders behind GraphContent are private: which one a block gets is its
decision, not the caller's (#297, #301).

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
    resolve_display_overrides,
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
from ._graph_result_sets import GraphResultSets, ResultSetLanding
from ._held_spectrograms import SpectrogramListing
from ._curve_placement import build_pen_records, resolve_saved_pens
from ._curves_change import (
    BandRmsBandMoved,
    CurveAppended,
    CurvesChange,
    CurvesCleared,
    CurvesReplaced,
    SpectrogramsChanged,
)
from ._graph_content import GraphContent
from ._trace_descriptor import build_trace_descriptor
from ._drawn_curves import DrawnCurveMetadata, DrawnCurves, MetadataReader
from ._drawn_spectrogram import (
    DrawnSpectrogram,
    build_drawn_spectrogram,
)
from ._missing_rows import (
    NOTHING_SHOWN_TITLE,
    MissingRow,
    build_missing_rows,
)
from ._graph_title import (
    build_item_tab_source,
)
from ._spectrogram import Spectrogram, build_stored_spectrogram
from ._image_extent import (
    resolve_image_axis_extent,
)
from ._legend_settings import (
    base_display_unit,
    format_display_unit,
    legend_reads_curve_metadata,
    format_curve_metadata_value,
)
from ._axis_frame import AxisFrame, is_logarithmic_axis_offered, resolve_axis_frame, resolve_trace_axis
from ._graph_x_axis import (
    resolve_graph_x_axis,
)
from ._shown_values import (
    resolve_shown_unit,
    resolve_shown_values,
)
from ._moved_run import (
    MovedRuns,
    resolve_moved_run,
)
from ._report_graph_look import ReportGraphLook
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
    build_stored_curve_arguments,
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
    VisibleTraces,
)

__all__ = [
    # Graph curves -- the one owner of a graph's curves
    "BandRmsBandMoved",
    "CurveAppended",
    "CurvesChange",
    "CurvesCleared",
    "CurvesReplaced",
    "GraphContent",
    "GraphResultSets",
    "Spectrogram",
    "SpectrogramsChanged",
    "SpectrogramListing",
    "ResultSetLanding",
    "build_item_tab_source",
    "build_pen_records",
    "resolve_saved_pens",
    "build_trace_descriptor",
    # Order-curve identity -- (file, channel index, order), one composition
    "resolve_curve_channel_key",
    "resolve_order_curve_identity",
    # One channel a graph holds, as a Save writes it -- curves and spectrogram alike
    # A file that moved -- the run its curves name from now on
    "MovedRuns",
    "resolve_moved_run",
    # Band RMS -- where the band stands and what its readout says
    "BandRmsSpan",
    "build_band_rms_readout",
    "resolve_band_rms_span",
    # Shown values -- the one chain from a curve to the values and unit the user sees
    "resolve_shown_unit",
    "resolve_shown_values",
    # The bottom axis of a graph as drawn
    "resolve_graph_x_axis",
    "AxisFrame",
    "resolve_axis_frame",
    "resolve_trace_axis",
    "is_logarithmic_axis_offered",
    # Display settings -- how a graph shows its curves
    "DisplaySettings",
    "resolve_display_settings",
    "resolve_display_overrides",
    # Plot models
    "Annotation",
    "Pen",
    "PlotModel",
    "ReportGraphLook",
    "SpectrogramModel",
    "Trace",
    "ViewSpec",
    # The one block -> Trace.compute_spec recipe
    "build_compute_spec",
    # A loaded Result set curve as add_curve takes it
    "build_stored_curve_arguments",
    "build_stored_spectrogram",
    # Visibility
    "AcceptOutcome",
    "HiddenReason",
    "Mask",
    "VisibleTraces",
    # Questions about held curves
    "overall_level_band_differs_from_dock",
    "traces_kept_after_unload",
    # Drawn spectrogram -- what the image, colour bar and Cursor all read (#893)
    "DrawnSpectrogram",
    "build_drawn_spectrogram",
    "resolve_image_axis_extent",
    # Drawn curves -- the image on screen the Cursor and the Track cursor read (cursors §1.261)
    "DrawnCurveMetadata",
    "DrawnCurves",
    "MetadataReader",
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
    "NOTHING_SHOWN_TITLE",
    "MissingRow",
    "build_missing_rows",
]
