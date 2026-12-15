"""
The graphs the Agent's tools draw off screen (mcp-tools §1.353 b.6): what
`export` puts in its CSV and PNGs and a Report on its slides.

`run_composed_graph`: the curves of `CurveSources` the pick keeps
(`run_picked_curves`) on one graph of their own, as a new tab of the first
one's kind holds them -- the user's settings with a `GraphDisplay` over
them, a legend, fresh pens -- and the spectrograms beside it.
`keep_drawn_curves` narrows evaluate's curves to the ones that graph draws
(§1.418), so a table never holds a curve its PNG cannot show.

`run_graph_pngs`: that graph as PNGs, grouped by a `GraphGrouping` -- one
graph, one per measurement and channel (export's `per_channel`), or one
per channel and curve holding that curve of every measurement (a Report's
comparison) -- and a PNG per spectrogram, each map read, drawn and released
before the next is read. The curves are read on the job's runner; the
graphs and PNGs are made on the owning thread, which owns the renderer's
`QApplication`.
"""

import dataclasses
import itertools
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from core.block_kinds import KIND_ORDER_CUT
from core.data_block import NVHDataBlock
from core.item_location import ResultSetShard
from core.legend_config import LegendConfig
from core.units import UnitPreferences
from orchestration.trace_filter import build_curve_metadata_records
from selection.channel_identity import format_channel_name, strip_file_prefix
from session.settings import build_unit_preferences, resolve_legend_default
from view_models.agent_tools import EVALUATE, EXPORT, PNG_HEIGHT, PNG_WIDTH, REFUSED, build_channel_file_stem, build_tool_error
from view_models.analysis_kinds import (
    ANALYSIS_ORDERS,
    ANALYSIS_OVERALL_LEVEL,
    ANALYSIS_SPECTROGRAM,
    ANALYSIS_SPECTRUM,
    resolve_imported_analysis_kind,
)
from view_models.plot import (
    DisplaySettings,
    GraphContent,
    PlotModel,
    ReportGraphLook,
    Spectrogram,
    Trace,
    resolve_display_settings,
)
from view_models.trace_filter import identity_for_item

from ._agent_host import AgentHost
from ._agent_jobs import AgentJob
from ._curve_pick import resolve_item_header
from ._curve_reads import CurveSources, PickedCurves, run_picked_curves, run_spectrogram_processing
from ._tool_call import ToolError


# ---- how the graphs look ----------------------------------------------------

@dataclasses.dataclass(frozen=True)
class GraphDisplay:
    """What a tool sets over the user's display settings (None: the user's own): the Format,
    the Amplitude, dB, and the spectrogram's colour scale."""

    spectrum_format: Optional[str] = None
    amplitude: Optional[str] = None
    db: Optional[bool] = None
    color_scale: Optional[str] = None

    def overrides(self) -> Dict[str, Any]:
        """These as DisplaySettings fields."""
        overrides: Dict[str, Any] = {}
        if self.spectrum_format is not None:
            overrides["spectrum_format"] = self.spectrum_format
        if self.amplitude is not None:
            overrides["spectrum_amplitude_mode"] = overrides["amplitude_mode"] = self.amplitude
        if self.db is not None:
            overrides["decibel_scale"] = self.db
        if self.color_scale is not None:
            overrides["color_scale"] = self.color_scale
        return overrides


def resolve_tab_display_settings(host: AgentHost, prefs: UnitPreferences, analysis_kind: str
                                 ) -> DisplaySettings:
    """
    The display settings a new graph tab of `analysis_kind` gets: the
    Format, Amplitude, dB and colour scale of the user's ribbon, in `prefs`.
    The caller re-reads the DSP parameters first.
    """
    configs = {kind: host.dsp_parameters.build_config(kind)
               for kind in (ANALYSIS_SPECTRUM, ANALYSIS_SPECTROGRAM, ANALYSIS_ORDERS, ANALYSIS_OVERALL_LEVEL)}
    return resolve_display_settings(
        analysis_kind, prefs=prefs, spectrum=configs[ANALYSIS_SPECTRUM],
        spectrogram=configs[ANALYSIS_SPECTROGRAM], order_tracking=configs[ANALYSIS_ORDERS],
        overall_level=configs[ANALYSIS_OVERALL_LEVEL])


def require_png_renderer(host: AgentHost, written: str, next_step: str) -> None:
    """A `refused` when this Spectra server draws no PNG."""
    if host.png_renderer is None:
        raise ToolError(build_tool_error(REFUSED, "This Spectra server draws no PNG.", project=written,
                                         next_step=next_step))


# ---- the composed graph -----------------------------------------------------

@dataclasses.dataclass
class ComposedGraph:
    """The one graph of curves a tool draws, the spectrograms beside it, in `prefs`."""

    graph: GraphContent
    spectrograms: List["NamedSpectrogram"]
    prefs: UnitPreferences
    spectrogram_settings: DisplaySettings
    curve_metadata: Callable[[Sequence[Any]], Sequence[Mapping[str, Any]]]  # GraphContent's metadata source


@dataclasses.dataclass(frozen=True)
class NamedSpectrogram:
    """One spectrogram to draw: its reference (its channel there) and the measurement's Source ID ("" when unknown)."""

    source_id: str
    reference: Spectrogram


def run_composed_graph(job: AgentJob, host: AgentHost, written: str, sources: CurveSources,
                       display: GraphDisplay, composed: Callable[[ComposedGraph, List[str]], None],
                       *, tool: str, legend: Optional[LegendConfig] = None) -> None:
    """
    The curves of `sources` its pick keeps (`run_picked_curves`) on one
    graph of their own, as a new tab of the first one's kind holds them --
    fresh pens, the user's settings (re-read now: the window may have
    changed them) with `display` over them, curves named by `legend` (the
    user's Default legend when None); the spectrograms aside, each with its
    Source ID and channel. Read on `job`'s runner; `composed(graph,
    warnings)` gets it on the owning thread.
    """
    def read(picked: PickedCurves) -> None:
        composed(build_composed_graph(host, picked, display, legend=legend), list(picked.warnings))

    run_picked_curves(job, host, written, sources, read, tool=tool)


def build_composed_graph(host: AgentHost, picked: PickedCurves, display: GraphDisplay, *,
                         legend: Optional[LegendConfig] = None) -> ComposedGraph:
    """`run_composed_graph`'s graph of the curves `picked` holds, on the owning thread."""
    session = host.session
    host.settings.reload()
    host.dsp_parameters.reload()
    prefs = build_unit_preferences(host.settings, session.x_axis_unit)
    overrides = display.overrides()

    def settings_of(analysis_kind: str) -> DisplaySettings:
        return dataclasses.replace(resolve_tab_display_settings(host, prefs, analysis_kind), **overrides)

    def curve_metadata(items: Sequence[Any]) -> Sequence[Mapping[str, Any]]:
        return build_curve_metadata_records(session, host.pool, items)

    graph = GraphContent()
    graph.set_legend_config(legend if legend is not None else resolve_legend_default(host.settings))
    graph.set_curve_metadata_source(curve_metadata)
    if picked.curves:
        # As a new tab: the first curve's kind is the graph's, its settings every curve's.
        settings = settings_of(resolve_imported_analysis_kind(picked.curves[0].kind) or "")
        for curve in picked.curves:
            graph.add_curve(**curve.arguments, settings=settings)
    return ComposedGraph(graph, [NamedSpectrogram(_spectrogram_source_id(session, spectrogram), spectrogram)
                                 for spectrogram in picked.spectrograms],
                         prefs, settings_of(ANALYSIS_SPECTROGRAM), curve_metadata)


def keep_drawn_curves(host: AgentHost, picked: PickedCurves, display: GraphDisplay,
                      warnings: List[str]) -> PickedCurves:
    """
    `picked` with only the curves its composed graph draws (mcp-tools
    §1.418): what a graph tab of them cannot draw is not evaluated either,
    named in `warnings` as export names it. The spectrograms all stay -- each
    has a PNG of its own.
    """
    graph = build_composed_graph(host, picked, display).graph
    note_hidden_curves([graph], "table", warnings, tool=EVALUATE)
    drawn = {id(trace.block) for trace in graph.visible_traces()}
    return dataclasses.replace(picked, curves=[curve for curve in picked.curves
                                               if id(curve.arguments["block"]) in drawn])


def resolve_trace_source_id(session: Any, trace: Trace) -> str:
    """The Source ID of the measurement `trace` is a curve of, "" for one the project does not know."""
    meta = trace.meta_ref or {}
    return _source_id_of(session, meta.get("source_path") or meta.get("file_path"))


def note_hidden_curves(graphs: Sequence[GraphContent], written_to: str, warnings: List[str], *,
                       tool: str = EXPORT) -> None:
    """A warning for the curves `graphs` hold but do not draw, and so are not in `written_to`;
    `tool` is the one to call for them on their own."""
    hidden = sum(len(graph.model.traces) - len(graph.visible.draw) for graph in graphs if graph.model is not None)
    if hidden:
        warnings.append(f"{hidden} curve(s) the graph does not draw -- another X axis, a Format they "
                        f"have no view in, or a third Y unit -- are not in the {written_to}; {tool} "
                        f"them on their own.")


def _spectrogram_source_id(session: Any, spectrogram: Spectrogram) -> str:
    """The Source ID of the measurement `spectrogram` is of: its Result set
    shard's, else the one of the file its block came from."""
    if isinstance(spectrogram.location, ResultSetShard):
        return spectrogram.location.source_id
    return _source_id_of(session, spectrogram.block.source.file_path)


def _source_id_of(session: Any, path: Optional[str]) -> str:
    """The Source ID of the measurement at `path`, "" for one the project does not know."""
    entry = session.source_location.entry_for_path(path or "")
    return entry.id if entry else ""


# ---- the PNGs ---------------------------------------------------------------

# Whether a graph comparing measurements is drawn, by its Channel name and order (None: not an order cut).
GraphFilter = Callable[[str, Optional[float]], bool]


@dataclasses.dataclass(frozen=True)
class OneGraph:
    """Every curve on the one graph."""


@dataclasses.dataclass(frozen=True)
class PerMeasurementChannel:
    """A graph per measurement and channel, of that channel's curves."""


@dataclasses.dataclass(frozen=True)
class PerChannelCurve:
    """A graph per channel and curve (an order's cuts, the Overall Level) holding that curve of
    every measurement; only those `keeps(channel, order)` keeps are drawn."""

    keeps: GraphFilter


ONE_GRAPH = OneGraph()
PER_MEASUREMENT_CHANNEL = PerMeasurementChannel()
# How the curves are split into graphs; a spectrogram has its own PNG whatever the grouping.
GraphGrouping = Union[OneGraph, PerMeasurementChannel, PerChannelCurve]


@dataclasses.dataclass(frozen=True)
class GraphPng:
    """
    One drawn PNG: the file name stem it is saved under, its bytes, how
    many curves it draws, its Channel name (None: not one channel's), the
    Source ID of the one measurement it shows (None: several, or unknown),
    the order its curves are cuts of when it compares measurements (None
    otherwise, or for the Overall Level), and whether it is a spectrogram.
    """

    stem: str
    data: bytes
    curves: int
    channel: Optional[str] = None
    source_id: Optional[str] = None
    order: Optional[float] = None
    spectrogram: bool = False


def run_graph_pngs(job: AgentJob, host: AgentHost, written: str, sources: CurveSources,
                   display: GraphDisplay, grouping: GraphGrouping,
                   made: Callable[[List[GraphPng], List[str]], None], *, tool: str,
                   legend: Optional[LegendConfig] = None, look: Optional[ReportGraphLook] = None,
                   size: Optional[Tuple[int, int]] = None) -> None:
    """
    The composed graph of `sources` (`run_composed_graph`) as PNGs: its
    curves split by `grouping`, then a PNG per spectrogram; drawn in `look`
    when given, `size` (width, height) big -- by default `look`'s, else the
    default PNG size; `made(pngs, warnings)` on the owning thread. The host
    draws PNGs (`require_png_renderer`).
    """
    def composed(graph: ComposedGraph, warnings: List[str]) -> None:
        _draw_graph_pngs(job, host, graph, grouping, warnings, made, look=look, size=size)

    run_composed_graph(job, host, written, sources, display, composed, tool=tool, legend=legend)


def _draw_graph_pngs(job: AgentJob, host: AgentHost, composed: ComposedGraph, grouping: GraphGrouping,
                    warnings: List[str], made: Callable[[List[GraphPng], List[str]], None], *,
                    look: Optional[ReportGraphLook] = None, size: Optional[Tuple[int, int]] = None) -> None:
    """`run_graph_pngs` over a graph already composed: the curves' PNGs now, each spectrogram's
    read/drawn/released before the next is read."""
    renderer = host.png_renderer
    assert renderer is not None, "the caller checked require_png_renderer"
    if size is None:
        size = (look.width, look.height) if look is not None else (PNG_WIDTH, PNG_HEIGHT)
    width, height = size

    def png_of(graph: GraphContent) -> bytes:
        return renderer.render_graph(graph, composed.prefs, width=width, height=height, look=look)

    pngs: List[GraphPng] = []
    model = composed.graph.model
    if model is not None:
        graphs = []
        for part in _split(host.session, model, grouping):
            curves = _build_curves_graph(composed, part.model)
            graphs.append(curves)
            pngs.append(GraphPng(part.stem, png_of(curves), len(curves.visible_traces()),
                                 channel=part.channel, source_id=part.source_id, order=part.order))
        note_hidden_curves(graphs, "PNG", warnings)

    def process(index: int, spectrogram: Spectrogram) -> GraphPng:
        named = composed.spectrograms[index]
        # The file name keeps the channel as the graph names it; `channel` is its Channel name.
        stem = build_channel_file_stem("spectrogram", named.source_id,
                                       strip_file_prefix(named.reference.channel_name))
        shown = _build_spectrogram_graph(composed, spectrogram.block)
        return GraphPng(stem, png_of(shown), 1, channel=format_channel_name(named.reference.channel_name),
                        source_id=named.source_id or None, spectrogram=True)

    def processed(spectrograms: List[Any], unread: List[str]) -> None:
        warnings.extend(unread)
        made([*pngs, *spectrograms], warnings)

    run_spectrogram_processing(job, [item.reference for item in composed.spectrograms],
                               processed, process=process, on_owner=True)


@dataclasses.dataclass(frozen=True)
class _Part:
    """One graph of a grouping: its file name stem, its curves, and what one channel it shows."""

    stem: str
    model: PlotModel
    source_id: Optional[str] = None
    channel: Optional[str] = None
    order: Optional[float] = None


def _split(session: Any, model: PlotModel, grouping: GraphGrouping) -> List[_Part]:
    """The graphs `grouping` makes of `model`'s curves, each with fresh pens."""
    if isinstance(grouping, PerChannelCurve):
        return [_Part(build_channel_file_stem("graph", "", channel), _with_fresh_pens(model, traces),
                      None, channel, order)
                for (channel, order), traces in _curve_groups(model.traces).items()
                if grouping.keeps(channel, order)]
    if isinstance(grouping, PerMeasurementChannel):
        return [_Part(build_channel_file_stem("graph", source_id, channel), _with_fresh_pens(model, traces),
                      source_id or None, format_channel_name(channel))
                for (source_id, channel), traces in _channel_groups(session, model.traces).items()]
    return [_Part("graph", model)]


def _with_fresh_pens(model: PlotModel, traces: Sequence[Trace]) -> PlotModel:
    """`model` holding `traces` alone, their carousel pens from the first one on, as a new graph gives them."""
    slots = itertools.count()
    return dataclasses.replace(model, traces=[
        trace if trace.pen.slot is None else dataclasses.replace(trace, pen=dataclasses.replace(trace.pen, slot=next(slots)))
        for trace in traces])


def _curve_groups(traces: Sequence[Trace]) -> Dict[Tuple[str, Optional[float]], List[Trace]]:
    """`traces` by their Channel name and the order they are cuts of (None: not an order cut), in their order."""
    groups: Dict[Tuple[str, Optional[float]], List[Trace]] = {}
    for trace in traces:
        identity = identity_for_item(resolve_item_header(trace), {})
        order = identity.order if identity.result_kind == KIND_ORDER_CUT else None
        groups.setdefault((format_channel_name(trace.channel_name), order), []).append(trace)
    return groups


def _channel_groups(session: Any, traces: Sequence[Trace]) -> Dict[Tuple[str, str], List[Trace]]:
    """`traces` by the measurement (its Source ID) and channel they are curves of, in their order."""
    groups: Dict[Tuple[str, str], List[Trace]] = {}
    for trace in traces:
        groups.setdefault((resolve_trace_source_id(session, trace), trace.channel_name), []).append(trace)
    return groups


def _build_curves_graph(composed: ComposedGraph, model: PlotModel) -> GraphContent:
    """A graph of the composed graph's curves `model` alone, named in its legend."""
    content = _build_named_graph(composed)
    content.replace(model)
    return content


def _build_spectrogram_graph(composed: ComposedGraph, block: NVHDataBlock) -> GraphContent:
    """A graph showing `block` as its Shown spectrogram in the display settings a spectrogram
    tab gets, titled by its Curve name in the composed graph's legend, as a graph tab titles it."""
    content = _build_named_graph(composed)
    content.rebuild_display(composed.spectrogram_settings)
    content.hold_set_spectrograms([Spectrogram(block)])
    return content


def _build_named_graph(composed: ComposedGraph) -> GraphContent:
    """An empty graph naming its items as the composed graph does."""
    content = GraphContent()
    content.set_legend_config(composed.graph.legend_config)
    content.set_curve_metadata_source(composed.curve_metadata)
    return content
