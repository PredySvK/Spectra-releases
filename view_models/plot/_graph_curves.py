"""
The one owner of which curves a single graph holds (CONTEXT.md "Graph curves").

A ``GraphCurves`` keeps the ``PlotModel`` a dock draws, the Trace filter mask
and the visibility decision taken through it, how many further curves are drawn,
which result sets were loaded onto the
graph, and the mask key the Filters panel last applied. No curve has a role
of its own (#1072): the first curve held puts up the primary axis the others
are placed against, and the title names every curve held. Every change goes
through one of its operations and ends in exactly one ``on_change`` call, so a
dock draws what changed and never edits the curves itself.

Settings (unit preferences, spectrum format, amplitude mode, dB) arrive as
one ``DisplaySettings``: which settings object belongs to which analysis kind is a GUI
question, and a plain test needs no fake settings to call an operation.

``model`` is handed out for reading without a copy -- the arrays behind it are
large. Only this class writes to it.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
import types
from typing import (
    Any, Callable, Dict, FrozenSet, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple, Union,
)
import weakref

import numpy as np

from core.block_kinds import PARAM_ORDER
from core.channel_drop import build_drop_descriptor
from core.data_block import read_display_meta
from core.legend_config import LegendConfig
from core.units import UnitPreferences
from selection.channel_identity import ChannelKey
from view_models.analysis_kinds import ANALYSIS_SPECTRUM

from ._channel_record import ChannelRecord
from ._curve_identity import resolve_curve_channel_key
from ._display_settings import DisplaySettings
from ._legend_settings import legend_reads_curve_metadata
from ._moved_run import MovedRuns, build_moved_trace
from ._graph_colours import HeldPens
from ._plot_model import Pen, PlotModel, Trace
from ._display_rebuild import (
    build_trace_with_block_numbers,
    rebuild_amplitude_mode_display,
    rebuild_spectrum_with_display_settings,
    rebuild_around_first,
    rebuild_with_domain,
    rebuild_with_legend,
    rebuild_with_units,
)
from ._plot_model_builder import (
    build_first_curve_model,
    build_added_curve_trace,
    traces_kept_after_unload,
)
from ._graph_title import resolve_graph_title
from ._visible_traces import (
    AcceptOutcome,
    Mask,
    VisibleTraces,
    resolve_visible_traces,
)


@dataclass(frozen=True)
class CurvesReplaced:
    """The curve list or its visibility changed as a whole -- redraw everything.

    ``first_curve`` is True when the graph went from holding no model at all to
    holding one, the moment a Local Filter card's Channel facet first has
    something to default onto. ``curves_added`` is True when the change ends
    holding more curves than it started with -- the first curve onto an empty
    graph is an added curve like any other."""

    first_curve: bool = False
    curves_added: bool = False


@dataclass(frozen=True)
class CurveAppended:
    """One curve was added without resolving the rest again.

    ``outcome`` says what the incremental path decided: draw just this curve,
    skip it (the mask hid it while others still show), or -- when a full pass
    is needed to explain why something is hidden -- the visibility was already
    re-resolved and everything must be redrawn."""

    trace: Trace
    outcome: AcceptOutcome


@dataclass(frozen=True)
class CurvesCleared:
    """The graph holds no curves any more."""


@dataclass(frozen=True)
class BandRmsBandMoved:
    """The user dragged the Band RMS band. The curves are untouched: a full redraw
    would take the band's lines away from under the mouse."""


CurvesChange = Union[CurvesReplaced, CurveAppended, CurvesCleared, BandRmsBandMoved]


def build_trace_descriptor(trace: Trace) -> Dict[str, Any]:
    """The drag/persistence descriptor of one curve: what the graph shows it
    as and where it came from -- the same for every curve, the first one too."""
    return {
        "label": f"[{trace.file_name}] {trace.channel_name}".strip(),
        "unit": trace.unit,
        "meta_ref": trace.meta_ref,
        "result_set_id": trace.result_set_id,
    }


def _build_channel_drop_descriptor(trace: Trace) -> Dict[str, Any]:
    """The channel-drop payload (a Data Pool drag's shape) that reads the
    channel behind ``trace`` again.

    The name is the channel's own, never the curve's display one: the drop
    finds the channel in the Data Pool by it, and the legend "[file] channel"
    would otherwise gain a second file prefix (#377).

    A curve only a result set holds names its measurement under ``source_path``
    (§1.103); the payload still needs it as the file to read.
    """
    meta = trace.meta_ref or {}
    if not meta.get("file_path"):
        meta = {**meta, "file_path": meta.get("source_path") or ""}
    block = trace.block
    source = getattr(block, "source", None)
    channel_name = getattr(source, "channel_name", "") or trace.channel_name
    return build_drop_descriptor(*read_display_meta(meta, channel_name))


@dataclass(frozen=True)
class ResultSetLanding:
    """What a landed result-set read leaves to draw: ``to_draw`` curves, and
    how many held live curves the set ``adopted`` instead (#116)."""

    to_draw: List[Dict[str, Any]]
    adopted: int


def _is_user_channel(trace: Trace) -> bool:
    """Whether ``trace`` is the curve of a channel the user dropped or opened the
    graph on, an Adopted curve too: not only a set's, and it names a channel a
    drop can take again."""
    return not trace.is_set_only and bool((trace.meta_ref or {}).get("file_path"))


def _release_channel(trace: Trace) -> Trace:
    """The Adopted curve ``trace`` as a curve only its result set holds, its
    numbers and pen untouched. Its meta says ``source_path``, not ``file_path``,
    so the channel no longer counts as plotted and a re-drop is not refused."""
    meta = dict(trace.meta_ref or {})
    if "file_path" in meta:
        meta["source_path"] = meta.pop("file_path")
    return replace(trace, adopted=False, meta_ref=meta)


def _same_drawing(before: Optional[VisibleTraces], after: VisibleTraces) -> bool:
    """Whether two visibility decisions put the same picture on screen: the
    same curves in the same order, hidden for the same reason and counts."""
    return (
        before is not None
        and len(before.draw) == len(after.draw)
        and all(old is new for old, new in zip(before.draw, after.draw, strict=True))
        and (before.hidden_reason, before.total, before.mask_passed, before.format_dropped,
             before.format_reasons, before.third_axis_dropped)
        == (after.hidden_reason, after.total, after.mask_passed, after.format_dropped,
            after.format_reasons, after.third_axis_dropped)
    )


def _weak_listener(callback: Optional[Callable[..., Any]]) -> Optional[Callable[..., Any]]:
    """Wraps a bound-method listener weakly so passing it does not form a circular reference."""
    if isinstance(callback, types.MethodType):
        method = weakref.WeakMethod(callback)

        def call(*args: Any, **kwargs: Any) -> Any:
            bound = method()
            return bound(*args, **kwargs) if bound is not None else None
        return call
    return callback


def _curve_slot(trace: Trace) -> tuple:
    """Which of its channel's curves ``trace`` is: its block kind and its
    order -- an order-tracking run draws a cut per order plus an Overall Level
    and a Residual of the same channel. A saved tab files a curve's
    pen under it (``build_pen_records``)."""
    order = (trace.compute_spec or {}).get(PARAM_ORDER)
    return getattr(trace.block, "kind", None), None if order is None else float(order)


def build_pen_records(traces: Iterable[Trace]) -> List[Dict[str, Any]]:
    """The pens of one channel's curves as a saved tab writes them: per curve its
    ``_curve_slot`` and carousel slot."""
    records = []
    for trace in traces:
        kind, order = _curve_slot(trace)
        records.append({"block_kind": kind, "order": order, "slot": trace.pen.slot})
    return records


def resolve_saved_pens(records: Optional[Iterable[Mapping[str, Any]]]) -> Optional[Dict[tuple, Optional[int]]]:
    """``build_pen_records`` back as ``placing`` takes them; None for none saved
    (a project saved before #1062) or records it cannot read."""
    if not records:
        return None
    try:
        return {
            (record.get("block_kind"), None if record.get("order") is None else float(record["order"])):
                None if record.get("slot") is None else int(record["slot"])
            for record in records
        }
    except (AttributeError, TypeError, ValueError):
        return None


@dataclass
class _Replacement:
    """What an open ``replacing_channel`` block may still replace: the
    channel's held curves by ``_curve_slot``; ``first`` is the graph's first
    curve when the block began, so its end knows whether another one became first."""

    held: Dict[tuple, Trace]
    first: Optional[Trace] = None

    def take(self, trace: Trace) -> Optional[Trace]:
        return self.held.pop(_curve_slot(trace), None)


@dataclass(frozen=True)
class _Placing:
    """What an open ``placing`` block puts its curves at: the channel's saved
    ``place`` in the legend and its saved pens by ``_curve_slot`` -- a slot;
    a curve with none saved, or None (the first channel of a project saved
    before #1072), keeps the next free one."""

    place: int
    pens: Optional[Mapping[tuple, Optional[int]]]


@dataclass
class _Batch:
    """What an open ``coalesce_changes`` block has gathered so far.

    ``pens`` are the held curves' pens, kept across the block's appends so a
    set of N curves picks its pens in O(N), not O(N^2) (#442); any other
    write drops them."""

    held_before: int
    changed: bool = False
    first_curve: bool = False
    pens: Optional[HeldPens] = None


CurveMetadataSource = Callable[[Sequence[Trace]], Sequence[Mapping[str, Any]]]


class GraphCurves:
    """Which curves one graph holds, and every change to them."""

    def __init__(self, on_change: Optional[Callable[[CurvesChange], None]] = None) -> None:
        self._on_change = _weak_listener(on_change)
        self._model: Optional[PlotModel] = None
        self._mask: Mask = None
        self._visible: Optional[VisibleTraces] = None
        self._loaded_result_set_ids: FrozenSet[str] = frozenset()
        self._pending_result_set_ids: FrozenSet[str] = frozenset()
        self._applied_mask_key: Optional[tuple] = None
        self._batch: Optional[_Batch] = None
        self._replacement: Optional[_Replacement] = None
        self._placing: Optional[_Placing] = None
        # The saved place of every channel a ``placing`` block put back, by
        # channel key: where the next one of them goes (#1062).
        self._places: Dict[tuple, int] = {}
        # The display settings last applied, for a rebuild that is not handed
        # any (the first curve leaving with its result set, #757).
        self._applied_settings: DisplaySettings = DisplaySettings()
        # The Band RMS band the user last dragged, in Hz: it describes the graph,
        # so a Refresh or a new first curve finds it.
        self._band_rms_band: Optional[Tuple[float, float]] = None
        # Which parts the graph's Curve names are made of: it describes the graph,
        # so it outlives its curves and is stamped on every model held (plot §1.296).
        self._legend_config: LegendConfig = LegendConfig()
        # Reads the Curve metadata records of a batch of traces, one per trace, for
        # a legend with metadata parts (#1022); set by the dock, None in a bare test.
        self._curve_metadata_source: Optional[CurveMetadataSource] = None

    # ------------------------------------------------------------------ reads

    @property
    def model(self) -> Optional[PlotModel]:
        """The snapshot a dock draws. Read-only by contract, not by copy."""
        return self._model

    @property
    def is_empty(self) -> bool:
        return self._model is None or not self._model.traces

    @property
    def trace_filter(self) -> Mask:
        return self._mask

    @property
    def applied_mask_key(self) -> Optional[tuple]:
        """The staleness key the Filters panel last applied ``trace_filter``
        under, set together with it by ``set_trace_filter``."""
        return self._applied_mask_key

    @property
    def visible(self) -> Optional[VisibleTraces]:
        """The visibility decision behind what is drawn, or None before any."""
        return self._visible

    @property
    def holds_result_content(self) -> bool:
        """Whether a result set is loaded onto this graph or queued for it.
        Ends with the last one unloaded or abandoned (#689)."""
        return bool(self._loaded_result_set_ids or self._pending_result_set_ids)

    @property
    def loaded_result_set_ids(self) -> FrozenSet[str]:
        return self._loaded_result_set_ids

    @property
    def pending_result_set_ids(self) -> FrozenSet[str]:
        """Result sets whose read has been queued but has not landed yet."""
        return self._pending_result_set_ids

    @property
    def loaded_or_pending_result_set_ids(self) -> FrozenSet[str]:
        """Loaded ids plus ones still queued -- what a second tick, or the
        Result Pool checkbox, must treat as already accounted for."""
        return self._loaded_result_set_ids | self._pending_result_set_ids

    def visible_traces(self) -> List[Trace]:
        """The curves drawn right now, through the Trace filter mask."""
        return list(self._visible.draw) if self._visible is not None else []

    def all_traces(self) -> List[Trace]:
        """Every curve that could be drawn if the Trace filter let all of them
        through -- the X-domain fit and the third-axis drop still apply."""
        if self._model is None:
            return []
        return list(resolve_visible_traces(self._model, None, self._model.x_domain).draw)

    @property
    def first_trace(self) -> Optional[Trace]:
        """The first curve the graph holds, or None when empty."""
        if self.is_empty:
            return None
        return self._model.traces[0]

    @property
    def band_rms_curve(self) -> Optional[Trace]:
        """The curve Band RMS measures: the first curve of a spectrum graph,
        until the user can pick one; None when the graph holds nothing it
        could measure."""
        if self.is_empty or self._model.analysis_kind != ANALYSIS_SPECTRUM:
            return None
        return self.first_trace

    @property
    def legend_config(self) -> LegendConfig:
        """The legend configuration this graph's Curve names are assembled from."""
        return self._legend_config

    @property
    def band_rms_band(self) -> Optional[Tuple[float, float]]:
        """The (lo, hi) band the user last dragged, in Hz; None until they do."""
        return self._band_rms_band

    def descriptors(self) -> List[Dict[str, Any]]:
        """``build_trace_descriptor`` for every curve held, hidden ones included."""
        if self._model is None:
            return []
        return [build_trace_descriptor(t) for t in self._model.traces]

    def user_channel_traces(self) -> List[Trace]:
        """The first curve of every channel the user dropped or opened the graph
        on, an Adopted curve's too, once per channel in legend order: an order
        tracking graph draws one curve per extracted order, and one re-drop
        already asks for every configured order (#379). Refresh recomputes all
        of them (§1.288, #926); a curve only a result set holds names no channel
        and comes back by its set's id (§1.31) instead."""
        return [curves[0] for curves in self.user_channel_curves()]

    def user_channel_curves(self) -> List[List[Trace]]:
        """The curves of every channel the user dropped or opened the graph on,
        an Adopted curve's too, one list per channel in legend order: what a
        Save writes, each channel at its place with its curves' pens (#1062).
        A curve only a result set holds comes back by its set's id instead."""
        if self._model is None:
            return []
        channels: Dict[tuple, List[Trace]] = {}
        for trace in self._model.traces:
            if _is_user_channel(trace):
                channels.setdefault(resolve_curve_channel_key(trace), []).append(trace)
        return list(channels.values())

    def channel_records(self) -> List[ChannelRecord]:
        """Every channel of ``user_channel_curves`` as a Save writes it, in
        legend order: its address, its first curve's recipe and its curves'
        pens (#1062) -- the record ``GraphSpectrogram`` gives too (#1063)."""
        records = []
        for curves in self.user_channel_curves():
            first = curves[0]
            meta = first.meta_ref or {}
            records.append(ChannelRecord(
                file_path=str(meta.get("file_path", "")),
                channel_index=int(meta.get("channel_index", 0)),
                channel_name=first.channel_name,
                compute_spec=first.compute_spec,
                pens=build_pen_records(curves),
            ))
        return records

    def user_channel_keys(self) -> FrozenSet[ChannelKey]:
        """The channel (``build_channel_key``) of every curve the user dropped
        or opened the graph on, an Adopted curve's too: what a drop of the
        same channel recomputes in place (#1058)."""
        if self._model is None:
            return frozenset()
        return frozenset(resolve_curve_channel_key(t) for t in self._model.traces if _is_user_channel(t))

    def user_channel_drop_descriptors(self) -> List[Dict[str, Any]]:
        """The channel-drop payload of every ``user_channel_traces`` curve."""
        return [_build_channel_drop_descriptor(trace) for trace in self.user_channel_traces()]

    def channel_drop_descriptors(self) -> List[Dict[str, Any]]:
        """The channel-drop payload of every curve held that has a source
        channel -- what a drag out of the graph carries."""
        if self._model is None:
            return []
        return [_build_channel_drop_descriptor(t) for t in self._model.traces if t.meta_ref]

    # ----------------------------------------------------------------- writes

    def replace(self, model: PlotModel) -> None:
        """Hold ``model`` instead of whatever was there, its Curve names in this graph's legend configuration."""
        held_before = self._held_count()
        if model.legend_config != self._legend_config and not self._reads_curve_metadata():
            model = rebuild_with_legend(model, self._legend_config)
        elif model.legend_config != self._legend_config:
            model = replace(model, legend_config=self._legend_config)  # _settle names the curves
        self._model = model
        self._settle()
        self._notify(CurvesReplaced(first_curve=held_before == 0,
                                    curves_added=self._held_count() > held_before))

    def set_legend_config(self, config: LegendConfig) -> None:
        """Name every curve, held now or added later, by ``config`` (Legend Settings, plot §1.296)."""
        self._legend_config = config
        if self._model is not None and self._model.legend_config != config:
            self.replace(self._model)

    def set_curve_metadata_source(self, source: Optional[CurveMetadataSource]) -> None:
        """Where a legend's metadata parts come from: ``source(traces)`` gives one
        Curve metadata record per trace (``build_curve_metadata``), the whole graph
        at once since Parameter sets are labelled across it. Called on every redraw
        while the legend has a metadata part, never otherwise; it must not touch
        the disk."""
        self._curve_metadata_source = source

    def add_curve(
        self,
        *,
        x: Optional[np.ndarray] = None,
        y: Optional[np.ndarray] = None,
        source_label: str = "",
        incoming_unit: str = "",
        source_meta: Optional[Dict[str, Any]] = None,
        compute_spec: Optional[Dict[str, Any]] = None,
        x_quantity: str = "",
        result_set_id: str = "",
        block: Optional[Any] = None,
        settings: DisplaySettings = DisplaySettings(),
    ) -> Trace:
        """Add one curve to the graph (CONTEXT.md "Graph curves", #272, #276).

        When empty, the curve's kind gives the graph its frame -- a fresh
        PlotModel, notifying CurvesReplaced(first_curve=True, curves_added=True) so the dock sets
        up axes and grid. When not empty, the curve is appended, placed against
        the primary axis, notifying CurveAppended. Either way it takes the
        lowest free carousel pen.
        """
        if block is not None:
            x = block.primary_axis.values if x is None else x
            y = block.values if y is None else y
            incoming_unit = incoming_unit or block.value_unit
            source_meta = block.display_meta() if source_meta is None else source_meta
            source_label = source_label or block.name
        curve = dict(x=x, y=y, source_label=source_label, incoming_unit=incoming_unit,
                     source_meta=source_meta, compute_spec=compute_spec, x_quantity=x_quantity)
        self._applied_settings = settings

        if self.is_empty:
            model = build_first_curve_model(block, settings, result_set_id=result_set_id, **curve)
            if self._placing is not None:
                self._places[resolve_curve_channel_key(model.traces[0])] = self._placing.place
                model.traces[0] = self._place(model.traces[0])
            self.replace(model)
            return self._model.traces[0]

        return self._append_curve(**curve, result_set_id=result_set_id, block=block, settings=settings)

    @contextmanager
    def coalesce_changes(self) -> Iterator[None]:
        """Every change made inside the block reaches ``on_change`` as one, at
        the end: ``CurvesReplaced`` (``first_curve`` kept if any change had it),
        or ``CurvesCleared`` when no model is left. A result set of thousands of
        curves is drawn once instead of once per curve (#440). Nested blocks
        fold into the outermost one."""
        if self._batch is not None:
            yield
            return
        batch = self._batch = _Batch(held_before=self._held_count())
        try:
            yield
        finally:
            self._batch = None
            if batch.changed:
                if self._model is None:
                    self._notify(CurvesCleared())
                else:
                    self._settle()
                    self._notify(CurvesReplaced(
                        first_curve=batch.first_curve,
                        curves_added=self._held_count() > batch.held_before,
                    ))

    @contextmanager
    def replacing_channel(self, channel_key: ChannelKey) -> Iterator[bool]:
        """Every curve added inside is a newer compute of the user's channel
        ``channel_key`` (``build_channel_key``): it takes the place in the
        legend and the pen of the held curve of that channel it stands for --
        the same block kind and order -- and the channel's held curves none
        took leave at the end (#1058). A curve
        with no held counterpart is added as usual. An Adopted curve of the
        channel gives the channel up and stays as its set's curve, which the
        newer curve may merge into again (channel-drop §1.241, §1.242); a curve only
        a set holds is never replaced. Inside a ``coalesce_changes`` block of
        its own, so the whole replacement is one change.

        It yields whether the graph still holds the channel as the user's
        (``user_channel_keys``): a compute of one the user removed meanwhile
        is not the caller's to add (#1068)."""
        if self._replacement is not None:
            raise RuntimeError("replacing_channel blocks do not nest")
        held = channel_key in self.user_channel_keys()
        with self.coalesce_changes():
            self._replacement = self._begin_replacement(channel_key)
            try:
                yield held
            finally:
                replacement, self._replacement = self._replacement, None
                self._end_replacement(replacement)

    @contextmanager
    def placing(self, place: int, pens: Optional[Mapping[tuple, Optional[int]]] = None) -> Iterator[None]:
        """Every curve added inside is a curve of a channel a reopened tab gives
        back at its saved ``place`` in the legend (#1062): it goes before every
        curve placed later and after every other one, so the legend comes back
        whatever order the computes land in. It takes the pen saved for it in
        ``pens`` (by ``_curve_slot``: a carousel slot); a curve with none
        saved takes the next free one. Inside a ``coalesce_changes``
        block of its own, so the channel lands as one change."""
        if self._placing is not None:
            raise RuntimeError("placing blocks do not nest")
        with self.coalesce_changes():
            self._placing = _Placing(place, pens)
            try:
                yield
            finally:
                self._placing = None

    def _place(self, trace: Trace, pens: Optional[HeldPens] = None) -> Trace:
        """``trace`` with the pen an open ``placing`` block saved for it -- unless
        a held curve in ``pens`` already uses that slot (an old project's first
        channel, saved with no pen, landed first and took it): then ``trace``
        keeps the next free one, so no two curves share a colour."""
        placing = self._placing
        if placing is None or placing.pens is None:
            return trace
        slot = placing.pens.get(_curve_slot(trace))
        if slot is None or (pens is not None and pens.holds(slot)):
            return trace
        return replace(trace, pen=Pen(color="", width=trace.pen.width, slot=slot))

    def _placed_index(self, trace: Trace) -> int:
        """Where a placed ``trace`` goes: before the first curve placed later."""
        place = self._placing.place
        self._places[resolve_curve_channel_key(trace)] = place
        for index, held in enumerate(self._model.traces):
            if self._places.get(resolve_curve_channel_key(held), -1) > place and _is_user_channel(held):
                return index
        return len(self._model.traces)

    def _begin_replacement(self, channel_key: ChannelKey) -> _Replacement:
        held: Dict[tuple, Trace] = {}
        if self._model is None or not self._model.traces:
            return _Replacement(held)
        traces = []
        for trace in self._model.traces:
            if _is_user_channel(trace) and resolve_curve_channel_key(trace) == channel_key:
                if trace.adopted:
                    trace = _release_channel(trace)
                    self._notify(CurvesReplaced())
                else:
                    held.setdefault(_curve_slot(trace), trace)
            traces.append(trace)
        self._model.traces = traces
        return _Replacement(held, first=traces[0])

    def _end_replacement(self, replacement: _Replacement) -> None:
        """The channel's curves no newer one took leave; when another curve
        is first now, every curve is placed again around it."""
        model = self._model
        if model is None:
            return
        leaving = {id(trace) for trace in replacement.held.values()}
        if leaving:
            kept = [t for t in model.traces if id(t) not in leaving]
            if not kept:
                self._model = None
                self._visible = None
                self._notify(CurvesCleared())
                return
            model.traces = kept
            self._notify(CurvesReplaced())
        self._place_around_first(replacement.first)

    def _place_around_first(self, first_before: Optional[Trace]) -> None:
        """When the graph's first curve is no longer ``first_before`` -- it left,
        was replaced, or another curve was put before it -- every curve is placed
        again around the new first one, as if added in this order, and the
        graph follows its X axis. The others keep their place and pen."""
        model = self._model
        if model is None or not model.traces or model.traces[0] is first_before:
            return
        self._model = rebuild_around_first(model, self._applied_settings)
        self._follow_first_domain(self._model.traces[0])
        self._notify(CurvesReplaced())

    def _follow_first_domain(self, first: Trace) -> None:
        """A first curve on another X quantity than the graph's -- an Overall
        Level recomputed against time instead of rpm -- gives the graph its X
        axis as it would have on an empty graph (``build_first_curve_model``); every
        other curve is projected onto it where it can be (#1058)."""
        model = self._model
        if model is None or not first.x_quantity or not model.x_domain or first.x_quantity == model.x_domain:
            return
        frame = build_first_curve_model(
            first.block, self._applied_settings,
            x=first.x_raw if first.x_raw is not None else first.x, y=first.y_raw,
            source_label=first.channel_name, incoming_unit=first.source_unit, source_meta=first.meta_ref,
            compute_spec=first.compute_spec, x_quantity=first.x_quantity)
        model = rebuild_with_domain(model, frame.x_domain)
        self._model = replace(model, view=replace(
            model.view, x_label=frame.view.x_label, x_unit=frame.view.x_unit, x_range=frame.view.x_range))

    def clear(self) -> None:
        """Drop every curve. The mask, the applied mask key and the result-set
        bookkeeping outlive it -- they describe the graph, not its curves."""
        self._model = None
        self._visible = None
        self._notify(CurvesCleared())

    def move_band_rms_band(self, start: float, stop: float) -> None:
        """Remember the band the user dragged; only a drag writes it, so clamping
        the band to a narrower spectrum never overwrites it."""
        self._band_rms_band = (start, stop)
        self._notify(BandRmsBandMoved())

    def set_trace_filter(self, mask: Mask, *, key: Optional[tuple] = None) -> None:
        """Draw through ``mask`` (None = no mask), applied under ``key``. The
        curves themselves stay. A mask that leaves the same curves drawn is
        not reported: the picture would be redrawn identically (#505)."""
        self._mask = mask
        self._applied_mask_key = key
        if self._model is None:
            return
        before = self._visible
        self._resolve()
        if _same_drawing(before, self._visible):
            return
        self._notify(CurvesReplaced())

    def _append_curve(self, **curve: Any) -> Trace:
        """Build one curve after the first and append it, checked against what is
        already drawn instead of re-resolving the whole list.

        ``curve`` is ``build_added_curve_trace``'s keyword arguments minus
        the model and the pen slot, which come from here. The curve is
        held even when hidden: hiding is a property of the view. Inside a
        ``coalesce_changes`` block it is only appended -- the block's end
        resolves what is drawn once for the whole batch."""
        batch = self._batch
        pens = batch.pens if batch is not None and batch.pens is not None else self._collect_pens()

        trace = build_added_curve_trace(
            self._model, pen_slot=pens.free_index(), **curve,
        )
        if self._replacement is not None and (held := self._replacement.take(trace)) is not None:
            return self._put_in_place_of(held, trace)
        if self._placing is not None:
            return self._put_at_saved_place(self._place(trace, pens), pens)
        self._model.traces.append(trace)

        if batch is not None:
            if trace.pen is not None:
                pens.hold(trace.pen.slot)
            batch.pens = pens
            batch.changed = True
            return trace

        renamed = False
        if self._reads_curve_metadata():  # outside a batch here
            # The new curve can renumber the graph's Parameter sets, so every name is read again.
            held = list(self._model.traces)
            self._name_by_curve_metadata()
            trace = self._model.traces[-1]
            renamed = any(new is not old for new, old in zip(self._model.traces[:-1], held[:-1], strict=True))
        # The new curve can change what the title says the graph holds; the
        # dock puts the title up again on an append too, so it stays an append.
        self._retitle()
        if renamed:
            self._resolve()
            self._notify(CurvesReplaced())
            return trace

        outcome = self._visible.accepts(trace, self._mask, self._model.x_domain)
        if outcome is AcceptOutcome.NEEDS_RENDER:
            self._resolve()
        self._notify(CurveAppended(trace=trace, outcome=outcome))
        return trace

    def _put_at_saved_place(self, trace: Trace, pens: HeldPens) -> Trace:
        """``trace`` at its saved place, inside the ``coalesce_changes`` block of
        ``placing``; placed before every other curve, every curve is placed
        again around it."""
        model, batch = self._model, self._batch
        if model is None or batch is None:
            raise RuntimeError("a curve takes its saved place only inside placing")
        index = self._placed_index(trace)
        first_before = model.traces[0] if model.traces else None
        model.traces.insert(index, trace)
        pens.hold(trace.pen.slot)
        batch.pens = pens
        batch.changed = True
        if index == 0:
            self._place_around_first(first_before)
            return self._model.traces[0]
        return trace

    def _put_in_place_of(self, held: Trace, trace: Trace) -> Trace:
        """``trace`` where ``held`` stands, with its pen; inside the
        ``coalesce_changes`` block of ``replacing_channel``. In the first
        curve's place, every curve is placed around it at the block's end."""
        model, replacement = self._model, self._replacement
        if model is None or replacement is None:
            raise RuntimeError("a curve takes a held curve's place only inside replacing_channel")
        index = next(i for i, t in enumerate(model.traces) if t is held)
        trace = replace(trace, pen=held.pen)
        model.traces[index] = trace
        self._notify(CurvesReplaced())
        return trace

    def rebuild_units(self, prefs: UnitPreferences) -> None:
        """Every curve again in the display units of ``prefs``, from its raw data,
        in the display settings last applied otherwise."""
        self._rebuild_in(replace(self._applied_settings, prefs=prefs), rebuild_with_units)

    def rebuild_domain(self, to_quantity: str) -> None:
        """Every curve again against the X quantity ``to_quantity``, projected
        from its raw X; one that cannot be projected is held but not drawn."""
        if self._model is not None:
            self.replace(rebuild_with_domain(self._model, to_quantity))

    def rebuild_spectrum_display(self, settings: DisplaySettings) -> None:
        """Every curve again in ``settings`` after a spectrum Format, Amplitude or dB change."""
        self._rebuild_in(settings, rebuild_spectrum_with_display_settings)

    def rebuild_amplitude_display(self, settings: DisplaySettings) -> None:
        """Every curve again in ``settings`` after an order cut / Overall Level RMS/Peak change."""
        self._rebuild_in(settings, rebuild_amplitude_mode_display)

    def apply_moved_runs(self, moved: MovedRuns) -> bool:
        """Every curve of a file that moved names the run it moved to
        (``build_moved_trace``) and is named again in the legend; the numbers
        stay. True when a curve changed."""
        if self._model is None or not moved:
            return False
        traces = [build_moved_trace(trace, moved) for trace in self._model.traces]
        if all(new is old for new, old in zip(traces, self._model.traces, strict=True)):
            return False
        self.replace(rebuild_with_legend(replace(self._model, traces=traces), self._legend_config))
        return True

    def _rebuild_in(self, settings: DisplaySettings,
                    rebuild: Callable[[PlotModel, DisplaySettings], PlotModel]) -> None:
        """Every curve rebuilt from its raw data in ``settings``, which become the
        ones a later rebuild (the first curve leaving) starts from (#757)."""
        self._applied_settings = settings
        if self._model is not None:
            self.replace(rebuild(self._model, settings))

    def request_result_sets(self, ids: Iterable[str]) -> None:
        """A read of ``ids`` has been queued: they count as accounted for
        (loaded_or_pending_result_set_ids) until ``land_result_set`` or
        ``abandon_result_sets`` -- so a second tick while the first is still
        queued submits nothing new, and an untick before it lands can still
        cancel it. The graph owns the whole lifecycle request -> land /
        abandon -> unload."""
        self._pending_result_set_ids = self._pending_result_set_ids | frozenset(ids)

    def land_result_set(
        self,
        ref_id: str,
        curves: List[Dict[str, Any]],
        split_held: Callable[[List[Dict[str, Any]], List[Trace]],
                             Tuple[List[Tuple[Trace, Dict[str, Any]]], List[Dict[str, Any]]]],
    ) -> Optional["ResultSetLanding"]:
        """The read of ``ref_id`` delivered ``curves``. None when it is no longer
        pending (unticked, or the graph's content cleared, before it landed:
        the user's later decision wins). Otherwise the set is stamped loaded and
        no longer pending, a held live curve it also carries joins it (#116,
        ``split_held`` -> (already_shown as (held, stored curve) pairs, to_draw)), and the caller draws
        ``to_draw``.

        Stamped *before* returning, hence before any curve is drawn: a draw
        repaints the Result Pool checkbox synchronously, and it must already
        read the set as loaded or the tick flips back off."""
        if ref_id not in self._pending_result_set_ids:
            return None
        self._loaded_result_set_ids = self._loaded_result_set_ids | {ref_id}
        self._pending_result_set_ids = self._pending_result_set_ids - {ref_id}
        held = self._model.traces if self._model is not None else []
        already_shown, to_draw = [], list(curves)
        if any(not trace.result_set_id for trace in held):
            already_shown, to_draw = split_held(to_draw, held)
        self._adopt_into_result_set(already_shown, ref_id)
        return ResultSetLanding(to_draw=list(to_draw), adopted=len(already_shown))

    def abandon_result_sets(self, ids: Iterable[str]) -> None:
        """Queued reads of ``ids`` failed or were cancelled."""
        self._pending_result_set_ids = self._pending_result_set_ids - set(ids)

    def unload_result_sets(self, ref_ids: Iterable[str]) -> bool:
        """Forget ``ref_ids`` (loaded and queued) and drop every curve only they
        hold (Trace.result_set_id), the first one too; an Adopted curve stays as
        the user's own (§1.243). The curves left keep their place and pen; when
        the first one left, every curve is rebuilt from its raw data in the
        display settings last applied, placed around the new first one as if
        added that way (#693, #757).
        True when that leaves the graph without a curve: the curves are left
        as they were and the caller empties the canvas rather than rendering
        a model with none."""
        ids = set(ref_ids)
        self._loaded_result_set_ids = self._loaded_result_set_ids - ids
        self._pending_result_set_ids = self._pending_result_set_ids - ids
        if self._model is None:
            return False
        kept = traces_kept_after_unload(self._model.traces, ids)
        if len(kept) == len(self._model.traces) and all(a is b for a, b in zip(kept, self._model.traces, strict=True)):
            return False
        if not kept:
            return True
        self._hold(kept, self._model.traces[0])
        return False

    def merge_into_held_set(self, landed: Trace, set_curve: Optional[Trace]) -> bool:
        """The curve ``landed``, just computed, came after the result set that holds it as
        ``set_curve``: that curve becomes an Adopted curve -- the channel of
        ``landed`` is its too -- and ``landed`` is not kept, so the graph shows the
        set's numbers once (#923, §1.242). True when it merged; no ``set_curve``
        merges nothing."""
        if self._model is None or set_curve is None:
            return False
        first_before = self._model.traces[0]
        adopted = replace(set_curve, adopted=True,
                          meta_ref={**(set_curve.meta_ref or {}), **(landed.meta_ref or {})})
        # The adopted set curve stays where it stood, the first one too.
        self._hold([adopted if t is set_curve else t for t in self._model.traces if t is not landed],
                   adopted if first_before is set_curve else first_before)
        return True

    def _hold(self, traces: List[Trace], first_before: Trace) -> None:
        """The graph holds ``traces`` now, as one change; when its first curve
        is no longer ``first_before``, every curve is placed around the new one."""
        self._model.traces = traces
        with self.coalesce_changes():
            self._place_around_first(first_before)
            self._notify(CurvesReplaced())

    def _adopt_into_result_set(self, held_and_stored: Iterable[Tuple[Trace, Dict[str, Any]]],
                               result_set_id: str) -> None:
        """Count each held curve, computed live, as held by ``result_set_id`` too
        from now on (#116): an Adopted curve, with the numbers of the stored curve
        the set holds it as and its pen and channel untouched (§1.241, §1.244). It
        stays the user's when the set leaves (§1.243). A no-op when none is held."""
        if self._model is None:
            return
        stored_by_trace = {id(trace): stored for trace, stored in held_and_stored}
        kept = []
        for held in self._model.traces:
            if id(held) in stored_by_trace:
                block = stored_by_trace[id(held)].get("block")
                if block is not None:
                    held = build_trace_with_block_numbers(self._model, held, block, self._applied_settings)
                held = replace(held, result_set_id=result_set_id, adopted=True)
            kept.append(held)
        if all(new is old for new, old in zip(kept, self._model.traces, strict=True)):
            return
        self._model.traces = kept
        self._settle()
        self._notify(CurvesReplaced())

    # --------------------------------------------------------------- internal

    def _held_count(self) -> int:
        return len(self._model.traces) if self._model is not None else 0

    def _collect_pens(self) -> HeldPens:
        """The pens of every held curve, from a full scan."""
        pens = HeldPens()
        for t in self._model.traces:
            if t.pen is not None:
                pens.hold(t.pen.slot)
        return pens

    def _reads_curve_metadata(self) -> bool:
        return self._curve_metadata_source is not None and legend_reads_curve_metadata(self._legend_config)

    def _name_by_curve_metadata(self) -> None:
        """Name every held curve by its Curve metadata record when the legend has a
        metadata part, read afresh so a metadata edit in the project shows on the
        next redraw (#1022). A curve whose name stays is kept as the same object."""
        if self._model is None or self._batch is not None or not self._reads_curve_metadata():
            return  # inside a batch the end of coalesce_changes names them once
        named = rebuild_with_legend(self._model, self._legend_config, self._curve_metadata_source(self._model.traces))
        self._model.traces = [old if old.label == new.label else new
                              for old, new in zip(self._model.traces, named.traces, strict=True)]

    def _settle(self) -> None:
        """After a change to which curves are held: their names, the title, then what is drawn."""
        self._name_by_curve_metadata()
        self._retitle()
        self._resolve()

    def _retitle(self) -> bool:
        """The title named after the curves held now (``resolve_graph_title``);
        True when it changed."""
        model = self._model
        if model is None:
            return False
        title = resolve_graph_title(model)
        if title == model.view.title:
            return False
        self._model = replace(model, view=replace(model.view, title=title))
        return True

    def _resolve(self) -> None:
        self._visible = resolve_visible_traces(self._model, self._mask, self._model.x_domain)

    def _notify(self, change: CurvesChange) -> None:
        batch = self._batch
        if batch is not None:
            batch.changed = True
            batch.first_curve |= isinstance(change, CurvesReplaced) and change.first_curve
            batch.pens = None  # a write other than _append_curve's append
            return
        if self._on_change is not None:
            self._on_change(change)
