"""
The one owner of what a single graph holds, its Graph content (CONTEXT.md
"Graph content", dock §1.378 b.2): its items, their Trace filter mask and the
result sets loaded onto it. Its items are Curves (``Trace``) and Spectrograms
(``Spectrogram``), two shapes of item it holds side by side; of the
spectrograms exactly one, the Shown spectrogram, is drawn, and only it holds
its values (dock §1.378 b.3, b.5, b.6; results §1.379 b.1). ADRs before
§1.378 call it by its old name, ``GraphCurves``.

Which result sets it holds, and every step they take, is its
``result_sets`` (``GraphResultSets``), built here so a graph has one of each.

The spectrograms it holds, the Shown one and its model are kept by a
``HeldSpectrograms``; this class hands it the Trace filter and display
settings, and reports what it changed -- the one place where the curves follow
an Axis frame the Shown spectrogram moved.

A ``GraphContent`` keeps the ``PlotModel`` a dock draws, the Trace filter mask
and the visibility decision taken through it, how many further curves are drawn,
and the mask key the Filters panel last applied. No curve has a role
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

from core.channel_drop import TACHO_KEY, build_channel_address
from core.item_location import ItemLocation
from core.legend_config import LegendConfig
from selection.channel_identity import ChannelKey, ChannelRecord
from view_models.analysis_kinds import ANALYSIS_SPECTROGRAM, ANALYSIS_SPECTRUM
from view_models.tab_label import TabSource

from ._curve_identity import resolve_curve_channel_key
from ._display_settings import DisplaySettings
from ._legend_settings import legend_reads_curve_metadata
from ._moved_run import MovedRuns, build_moved_trace
from ._graph_colours import HeldPens
from ._plot_model import Pen, PlotModel, SpectrogramModel, Trace
from ._display_rebuild import (
    build_trace_with_block_numbers,
    rebuild_in_display_settings,
    rebuild_with_domain,
    rebuild_with_first_curve_axes,
    rebuild_with_legend,
)
from ._plot_model_builder import (
    CurveInput,
    build_curve_trace,
    traces_kept_after_unload,
)
from ._graph_result_sets import GraphResultSets
from ._axis_frame import AxisFrame, resolve_axis_frame
from ._graph_title import build_item_tab_source, resolve_graph_title
from ._held_spectrograms import HeldSpectrograms, SpectrogramListing
from ._curve_placement import _Placing, _Replacement, _curve_slot, build_pen_records
from ._curves_change import (
    BandRmsBandMoved, CurveAppended, CurvesChange, CurvesCleared, CurvesReplaced, SpectrogramsChanged,
)
from ._trace_descriptor import (
    _build_channel_drop_descriptor, _is_user_channel, _release_channel, build_trace_descriptor,
)
from ._spectrogram import Spectrogram, build_spectrogram_legend
from ._visible_traces import (
    AcceptOutcome,
    HiddenReason,
    Mask,
    VisibleTraces,
    resolve_visible_traces,
)


def _same_drawing(before: Optional[VisibleTraces], after: VisibleTraces) -> bool:
    """Whether two visibility decisions put the same picture on screen: the
    same curves in the same order, hidden for the same reason and counts."""
    return (
        before is not None
        and len(before.draw) == len(after.draw)
        and all(old is new for old, new in zip(before.draw, after.draw, strict=True))
        and (before.hidden_reason, before.total, before.mask_passed, before.format_dropped,
             before.format_reasons, before.third_axis_dropped, before.axis_frame_dropped)
        == (after.hidden_reason, after.total, after.mask_passed, after.format_dropped,
            after.format_reasons, after.third_axis_dropped, after.axis_frame_dropped)
    )


def _same_items(before: Sequence[Any], after: Sequence[Any]) -> bool:
    """Whether two lists hold the same items, one object each, in the same order."""
    return len(before) == len(after) and all(old is new for old, new in zip(before, after, strict=True))


def _weak_listener(callback: Optional[Callable[..., Any]]) -> Optional[Callable[..., Any]]:
    """Wraps a bound-method listener weakly so passing it does not form a circular reference."""
    if isinstance(callback, types.MethodType):
        method = weakref.WeakMethod(callback)

        def call(*args: Any, **kwargs: Any) -> Any:
            bound = method()
            return bound(*args, **kwargs) if bound is not None else None
        return call
    return callback


@dataclass
class _Batch:
    """What an open ``coalesce_changes`` block has gathered so far.

    ``pens`` are the held curves' pens, kept across the block's appends so a
    set of N curves picks its pens in O(N), not O(N^2) (#442); any other
    write drops them."""

    held_before: int
    changed: bool = False
    spectrograms_changed: bool = False
    first_curve: bool = False
    pens: Optional[HeldPens] = None


CurveMetadataSource = Callable[[Sequence[Trace]], Sequence[Mapping[str, Any]]]


class GraphContent:
    """What one graph holds -- its curves and result sets -- and every change to them."""

    def __init__(self, on_change: Optional[Callable[[CurvesChange], None]] = None) -> None:
        self._on_change = _weak_listener(on_change)
        # The result sets loaded onto the graph or still being read (dock §1.378 b.8).
        self.result_sets = GraphResultSets(self)
        self._model: Optional[PlotModel] = None
        self._mask: Mask = None
        self._visible: Optional[VisibleTraces] = None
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
        # The spectrograms held and the Shown one among them (dock §1.378 b.3).
        self._held = HeldSpectrograms()
        # The Shown spectrogram changed the Axis frame since the last report: the
        # curves were resolved again, so the next one redraws them too.
        self._axis_frame_moved = False

    # ------------------------------------------------------------------ reads

    @property
    def model(self) -> Optional[PlotModel]:
        """The snapshot a dock draws. Read-only by contract, not by copy."""
        return self._model

    @property
    def is_empty(self) -> bool:
        """No Graph item is held, regardless of the Trace filter or value reads."""
        return not self.has_curves and not self._held.items

    @property
    def has_curves(self) -> bool:
        """At least one curve is held, including curves not currently drawn."""
        return self._model is not None and bool(self._model.traces)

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
    def axis_frame(self) -> AxisFrame:
        """The graph's Axis frame (``resolve_axis_frame``): the Shown spectrogram's axes
        once its values are read, else the curves'. While a newly Shown one is read
        it stays the one a spectrogram read before set (dock §1.386, #1299)."""
        return self._held.axis_frame() or resolve_axis_frame(self._model)

    def visible_traces(self) -> List[Trace]:
        """The curves drawn right now, through the Trace filter mask."""
        return list(self._visible.draw) if self._visible is not None else []

    def all_traces(self) -> List[Trace]:
        """Every curve that could be drawn if the Trace filter let all of them
        through -- the Axis frame fit and the third-axis drop still apply."""
        if self._model is None:
            return []
        return list(resolve_visible_traces(self._model, None, self.axis_frame).draw)

    @property
    def first_trace(self) -> Optional[Trace]:
        """The first curve the graph holds, or None when no curve is held."""
        if not self.has_curves:
            return None
        return self._model.traces[0]

    @property
    def band_rms_curve(self) -> Optional[Trace]:
        """The curve Band RMS measures: the first curve of a spectrum graph,
        until the user can pick one; None when the graph holds nothing it
        could measure."""
        if not self.has_curves or self._model.analysis_kind != ANALYSIS_SPECTRUM:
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

    @property
    def spectrograms(self) -> Tuple[Spectrogram, ...]:
        """Every spectrogram held, in content order, hidden ones too."""
        return self._held.items

    @property
    def shown_spectrogram(self) -> Optional[Spectrogram]:
        """The one spectrogram drawn, always one the Trace filter lets through;
        None when none is held or the filter lets none through. When it holds
        no values yet (``holds_values``), the dock reads them from its
        ``location`` and hands them to ``land_spectrogram_values``."""
        return self._held.shown

    @property
    def spectrogram_model(self) -> Optional[SpectrogramModel]:
        """What the dock draws as the background: the Shown spectrogram in the
        display settings last applied; None while it has no values or there is none."""
        return self._held.model

    def visible_spectrograms(self) -> List[Spectrogram]:
        """The spectrograms the Trace filter lets through, in content order:
        the ones the user can pick the Shown spectrogram from."""
        return self._held.visible(self._lets_through)

    def spectrogram_listing(self) -> SpectrogramListing:
        """The complete panel presentation, naming all held items before
        narrowing to the Trace filter's visible rows. Runs synchronously;
        only names are built here, never values read from disk.
        """
        return self._held.listing(self.spectrogram_names(), self._lets_through)

    def show_listed_spectrogram(self, row: int) -> bool:
        """Pick the current visible row; an invalid row changes nothing.
        Resolve at the time of the pick, since held objects can be replaced.
        """
        visible = self.visible_spectrograms()
        if not 0 <= row < len(visible):
            return False
        return self.show_spectrogram(visible[row])

    @property
    def spectrogram_hidden_reason(self) -> HiddenReason:
        """Why no spectrogram is shown although the graph holds some: the
        Trace filter lets none through (dock §1.378 b.6)."""
        return HiddenReason.MASK if self._held.items and self._held.shown is None else HiddenReason.NONE

    @property
    def spectrogram_title(self) -> str:
        """The title over the background: named after the Shown spectrogram
        (``resolve_graph_title``), or why the background is empty although
        spectrograms are held."""
        shown, held_items = self._held.shown, self._held.items
        if shown is not None:
            names = self.spectrogram_names()
            name = next((name for held, name in zip(held_items, names, strict=True) if held is shown), "")
            return resolve_graph_title(ANALYSIS_SPECTROGRAM, self.items(), name)
        if self.spectrogram_hidden_reason is HiddenReason.MASK:
            n = len(held_items)
            return f"Spectrogram — Filter hid {n} of {n} spectrograms"
        return ""

    def spectrogram_names(self) -> List[str]:
        """The Curve name of every spectrogram held, in content order
        (``build_spectrogram_legend``): by this graph's legend configuration,
        its metadata parts read off the Curve metadata records of all of them
        at once, as a graph's curves are named (Parameter sets are labelled
        across the batch)."""
        spectrograms = self._held.items
        records: Sequence[Optional[Mapping[str, Any]]] = (
            self._curve_metadata_source(spectrograms)  # pyright: ignore[reportArgumentType]
            if spectrograms and self._reads_curve_metadata() else [None] * len(spectrograms))
        prefs = self._applied_settings.prefs
        return [build_spectrogram_legend(held, prefs, self._legend_config, record)
                for held, record in zip(spectrograms, records, strict=True)]

    def tab_sources(self) -> List[TabSource]:
        """Every item held as the Tab label counts it (``build_item_tab_source``),
        curves and spectrograms alike, hidden ones too."""
        return [build_item_tab_source(item) for item in self.items()]

    def items(self) -> List[Union[Trace, Spectrogram]]:
        """Every item held, hidden ones too: the curves, then the spectrograms
        -- what the Trace filter is planned over (dock §1.378 b.6)."""
        traces = list(self._model.traces) if self._model is not None else []
        return [*traces, *self._held.items]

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
        of them (§1.326, #926); a curve only a result set holds names no channel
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
        pens (#1062), then every spectrogram the user dropped (#1063)."""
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
        for held in self._held.user_spectrograms():
            records.append(ChannelRecord(
                file_path=str(held.descriptor.get("file_path", "")),
                channel_index=int(held.descriptor.get("channel_index", 0)),
                channel_name=str(held.descriptor.get("channel_name", "")),
                compute_spec=held.compute_spec,
                tacho=dict(held.descriptor[TACHO_KEY]) if held.descriptor.get(TACHO_KEY) else None,
                shown=held is self._held.shown,
            ))
        return records

    def user_channel_keys(self) -> FrozenSet[ChannelKey]:
        """The channel (``build_channel_key``) of every curve the user dropped
        or opened the graph on, an Adopted curve's too: what a drop of the
        same channel recomputes in place (#1058)."""
        traces = self._model.traces if self._model is not None else []
        return frozenset(
            [resolve_curve_channel_key(t) for t in traces if _is_user_channel(t)]
            + [held.key for held in self._held.user_spectrograms()])

    def user_channel_drop_descriptors(self) -> List[Dict[str, Any]]:
        """The channel-drop payload of every ``user_channel_traces`` curve, then
        the address of every spectrogram the user dropped, its tacho included."""
        return ([_build_channel_drop_descriptor(trace) for trace in self.user_channel_traces()]
                + [dict(held.descriptor) for held in self._held.user_spectrograms()])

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
        """Name every item, held now or added later, by ``config`` (Legend Settings, plot §1.296)."""
        changed = config != self._legend_config
        self._legend_config = config
        if self._model is not None and self._model.legend_config != config:
            self.replace(self._model)
        if changed and self._held.items:
            self._notify(SpectrogramsChanged())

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
        """Add one curve to the graph (CONTEXT.md "Graph content", #272, #276),
        built as every curve is (``build_curve_trace``, dock §1.331).

        With no curve held, the curve is the first and gives the graph its axes
        (``rebuild_with_first_curve_axes``), notifying CurvesReplaced(first_curve=True,
        curves_added=True) so the dock sets up axes and grid. Otherwise, the
        curve is appended, placed against the primary axis, notifying
        CurveAppended. Either way it takes the lowest free carousel pen.
        """
        if block is not None:
            x = block.primary_axis.values if x is None else x
            y = block.values if y is None else y
            incoming_unit = incoming_unit or block.value_unit
            source_meta = source_meta or block.display_meta()
            source_label = source_label or block.name
        curve = CurveInput(x=x, y=y, source_label=source_label, incoming_unit=incoming_unit,
                           source_meta=source_meta, compute_spec=compute_spec, x_quantity=x_quantity,
                           result_set_id=result_set_id, block=block)
        self._applied_settings = settings

        if not self.has_curves:
            first = build_curve_trace(PlotModel(legend_config=self._legend_config), curve,
                                      pen_slot=0, settings=settings)
            if self._placing is not None:
                self._places[resolve_curve_channel_key(first)] = self._placing.place
                first = self._place(first)
            self.replace(rebuild_with_first_curve_axes(PlotModel(traces=[first], legend_config=self._legend_config)))
            return self._model.traces[0]

        return self._append_curve(curve, settings)

    @contextmanager
    def coalesce_changes(self) -> Iterator[None]:
        """Every change made inside the block reaches ``on_change`` as one, at
        the end: ``CurvesReplaced`` (``first_curve`` kept if any change had it),
        or ``CurvesCleared`` when no curve and no spectrogram is left, or
        ``SpectrogramsChanged`` when only spectrograms changed. A result set of thousands of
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
            if batch.changed and self._model is not None:
                self._settle()
                self._notify(CurvesReplaced(
                    first_curve=batch.first_curve,
                    curves_added=self._held_count() > batch.held_before,
                ))
            elif batch.changed:
                self._notify_curves_gone()
            elif batch.spectrograms_changed:
                self._notify(SpectrogramsChanged())

    @contextmanager
    def replacing_channel(self, channel_key: ChannelKey) -> Iterator[bool]:
        """Every curve added inside is a newer compute of the user's channel
        ``channel_key`` (``build_channel_key``): it takes the place in the
        legend and the pen of the held curve of that channel it stands for --
        the same block kind and order -- and the channel's held curves none
        took leave at the end (#1058). A curve
        with no held counterpart is added as usual. An Adopted curve of the
        channel gives the channel up and stays as its set's curve, which the
        newer curve may merge into again (channel-drop §1.241); a curve only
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
    def placing(self, place: int, pens: Optional[Mapping[tuple, Optional[int]]] = None,
                shown: Optional[bool] = None) -> Iterator[None]:
        """Every curve added inside is a curve of a channel a reopened tab gives
        back at its saved ``place`` in the legend (#1062): it goes before every
        curve placed later and after every other one, so the legend comes back
        whatever order the computes land in. It takes the pen saved for it in
        ``pens`` (by ``_curve_slot``: a carousel slot); a curve with none
        saved takes the next free one. A spectrogram landed inside is shown
        when ``shown`` says the tab was saved showing it -- or, for None, when
        no channel saved after it has landed yet. Inside a ``coalesce_changes``
        block of its own, so the channel lands as one change."""
        if self._placing is not None:
            raise RuntimeError("placing blocks do not nest")
        with self.coalesce_changes():
            self._placing = _Placing(place, pens, shown)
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
                self._notify_curves_gone()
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
        # The new first curve puts up the axes it would on an empty graph, the X
        # domain the others are projected onto included (#1058).
        self._model = rebuild_in_display_settings(model, self._applied_settings)
        self._notify(CurvesReplaced())

    def clear(self) -> None:
        """Drop every item, curves and spectrograms. The mask and the applied
        mask key outlive it -- they describe the graph, not its items."""
        self._model = None
        self._visible = None
        self._held.clear()
        self._notify(CurvesCleared())

    # ------------------------------------------------------- spectrograms

    def land_spectrogram(self, descriptor: Mapping[str, Any], block: Any,
                         settings: Optional[DisplaySettings] = None, *,
                         location: Optional[ItemLocation] = None, tacho_block: Any = None,
                         only_if_held: bool = False) -> Optional[Spectrogram]:
        """The computed ``block`` of the channel ``descriptor`` names, a
        spectrogram the user dropped or opened the graph on; the one held, or
        None when it did not land.

        It is added beside the spectrograms held and becomes the Shown
        spectrogram, the one shown before stays held (dock §1.378 b.5) -- unless
        the Trace filter hides it, then it waits like a hidden curve. A newer
        compute of a channel held takes its place; an Adopted one of the
        channel gives the channel up and stays as its set's (§1.241).
        ``only_if_held`` is a recompute: a channel no longer held does not come
        back (#1068). ``location`` is where its values are read again (its Tab
        cache file); without one it keeps them. ``tacho_block`` is kept only
        with a tacho the user dropped (``TACHO_KEY``). A block the image cannot
        show (an uneven rpm axis) raises before anything changed. Without
        ``settings`` it is shown in the display settings last applied."""
        address = build_channel_address(dict(descriptor))
        landed = Spectrogram(block, location, address, tacho_block if address.get(TACHO_KEY) else None)
        settings = self._applied_settings if settings is None else settings
        placing = self._placing
        landed = self._held.land(landed, settings, self._lets_through, only_if_held=only_if_held,
                                 place=placing.place if placing is not None else None,
                                 saved_shown=placing.shown if placing is not None else None,
                                 places=self._places)
        if landed is None:
            return None
        self._applied_settings = settings
        self._report_spectrograms()
        return landed

    def show_spectrogram(self, spectrogram: Spectrogram) -> bool:
        """The user picked ``spectrogram`` to be shown. True when it is now --
        it must be held and let through by the Trace filter; the pick is not
        remembered beyond that (dock §1.378 b.6), and a reopened tab's saved
        one does not take its place when its set lands."""
        self.result_sets.forget_saved_shown()
        if spectrogram is self._held.shown:
            return True
        if not self._held.holds(spectrogram) or not self._lets_through(spectrogram):
            return False
        self._held.show(spectrogram, self._applied_settings, self._lets_through)
        self._report_spectrograms()
        return True

    def land_spectrogram_values(self, spectrogram: Spectrogram, block: Any) -> bool:
        """The values of ``spectrogram``, read from its location, arrived. Taken
        only while it is still the Shown spectrogram -- the user may have
        picked another meanwhile. True when taken."""
        if not self._held.land_values(spectrogram, block, self._applied_settings):
            return False
        self._report_spectrograms()
        return True

    def locate_spectrogram(self, block: Any, location: ItemLocation) -> bool:
        """The values of the spectrogram holding ``block``, computed live,
        can be read again from ``location`` now -- its Tab cache file landed
        (results §1.379 b.3). Unless it is the Shown spectrogram, it lets its
        values go. Nothing on screen changes, so nothing is reported. True
        when a spectrogram held ``block`` without a location."""
        return self._held.locate(block, location)

    def hold_set_spectrograms(self, spectrograms: Sequence[Spectrogram]) -> None:
        """Hold ``spectrograms``, read off a result set, after the ones held.
        The Shown spectrogram stays; a graph showing none shows the first of
        them the Trace filter lets through (dock §1.378 b.5)."""
        if not spectrograms:
            return
        self._held.hold(spectrograms, self._applied_settings, self._lets_through)
        self._report_spectrograms()

    def move_band_rms_band(self, start: float, stop: float) -> None:
        """Remember the band the user dragged; only a drag writes it, so clamping
        the band to a narrower spectrum never overwrites it."""
        self._band_rms_band = (start, stop)
        self._notify(BandRmsBandMoved())

    def set_trace_filter(self, mask: Mask, *, key: Optional[tuple] = None) -> None:
        """Draw through ``mask`` (None = no mask), applied under ``key``. The
        curves themselves stay. A mask that leaves the same curves drawn is
        not reported: the picture would be redrawn identically (#505). One
        that changes which spectrograms it lets through is, even with the
        shown one kept: the spectrogram list follows that report. What it let
        through before is the remembered ``HeldSpectrograms.listed`` -- the mask reads the live
        Filter selection, so asking it again would answer by the new checks."""
        self._mask = mask
        self._applied_mask_key = key
        shown_before = self._held.shown
        self._held.show(shown_before, self._applied_settings, self._lets_through)
        self._follow_axis_frame()
        background = (self._held.shown is not shown_before
                      or not _same_items(self._held.listed, self.visible_spectrograms()))
        if self._model is None:
            if background:
                self._notify(SpectrogramsChanged())
            return
        before = self._visible
        self._resolve()
        if not _same_drawing(before, self._visible):
            self._notify(CurvesReplaced())
        elif background:
            self._notify(SpectrogramsChanged())

    def _append_curve(self, curve: CurveInput, settings: DisplaySettings) -> Trace:
        """Build one curve after the first and append it, checked against what is
        already drawn instead of re-resolving the whole list.

        ``build_curve_trace`` gets the model and the pen slot from here. The
        curve is held even when hidden: hiding is a property of the view. Inside a
        ``coalesce_changes`` block it is only appended -- the block's end
        resolves what is drawn once for the whole batch."""
        batch = self._batch
        pens = batch.pens if batch is not None and batch.pens is not None else self._collect_pens()

        trace = build_curve_trace(self._model, curve, pen_slot=pens.free_index(), settings=settings)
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

        outcome = self._visible.accepts(trace, self._mask, self.axis_frame)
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

    @property
    def display_settings(self) -> DisplaySettings:
        """The display settings the curves and the Shown spectrogram were last
        built in -- a change of one setting starts from these."""
        return self._applied_settings

    def rebuild_display(self, settings: DisplaySettings) -> None:
        """Every curve and the Shown spectrogram again in ``settings``, from
        their raw data -- the one rebuild after a Format, Amplitude, dB, colour
        scale or Display unit change; no disk, no DSP."""
        self._applied_settings = settings
        if self._held.rebuild_image(settings) and self._model is None:
            self._notify(SpectrogramsChanged())
        if self._model is not None:
            self.replace(rebuild_in_display_settings(self._model, settings))

    def rebuild_domain(self, to_quantity: str) -> None:
        """Every curve again against the X quantity ``to_quantity``, projected
        from its raw X; one that cannot be projected is held but not drawn."""
        if self._model is not None:
            self.replace(rebuild_with_domain(self._model, to_quantity))

    def apply_moved_runs(self, moved: MovedRuns) -> bool:
        """Every curve of a file that moved names the run it moved to
        (``build_moved_trace``) and is named again in the legend; the numbers
        stay. True when a curve changed."""
        if not moved:
            return False
        spectrograms_moved = self._held.apply_moved_runs(moved)
        if spectrograms_moved:
            self._notify(SpectrogramsChanged())
        if self._model is None:
            return spectrograms_moved
        traces = [build_moved_trace(trace, moved) for trace in self._model.traces]
        if all(new is old for new, old in zip(traces, self._model.traces, strict=True)):
            return spectrograms_moved
        self.replace(rebuild_with_legend(replace(self._model, traces=traces), self._legend_config))
        return True

    def drop_result_set_items(self, ref_ids: Iterable[str]) -> bool:
        """Drop every item only the result sets ``ref_ids`` hold
        (``result_set_id``), the first curve and the Shown spectrogram too; an
        Adopted item stays as the user's own (§1.241). A Shown spectrogram that
        left is followed by the first one the filter lets through. The curves left keep their place and pen; when
        the first one left, every curve is rebuilt from its raw data in the
        display settings last applied, placed around the new first one as if
        added that way (#693, #757). Which sets are loaded is
        ``GraphResultSets``' (dock §1.378 b.8).
        True when that leaves the graph without a curve and without a
        spectrogram: the curves are left as they were and the caller empties
        the canvas rather than rendering a model with none. With spectrograms
        left, the curves go and the background stays."""
        if self._held.drop_result_sets(set(ref_ids), self._applied_settings, self._lets_through):
            self._report_spectrograms()
        if self._model is None:
            return False
        kept = traces_kept_after_unload(self._model.traces, set(ref_ids))
        if len(kept) == len(self._model.traces) and all(a is b for a, b in zip(kept, self._model.traces, strict=True)):
            return False
        if not kept and not self._held.items:
            return True
        if not kept:
            self._model = None
            self._visible = None
            self._notify_curves_gone()
            return False
        self._hold(kept, self._model.traces[0])
        return False

    def merge_into_held_set(self, landed: Union[Trace, Spectrogram],
                            set_curve: Optional[Union[Trace, Spectrogram]]) -> bool:
        """The item ``landed``, just computed, came after the result set that holds it as
        ``set_curve``: that item becomes an Adopted one -- the channel of
        ``landed`` is its too -- and ``landed`` is not kept, so the graph shows the
        set's numbers once (#923, §1.241). An adopted spectrogram is shown, as
        the dropped one was. True when it merged; no ``set_curve`` merges nothing."""
        if isinstance(landed, Spectrogram) or isinstance(set_curve, Spectrogram):
            if not self._held.merge(landed, set_curve, self._applied_settings, self._lets_through):
                return False
            self._report_spectrograms()
            return True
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

    def adopt_into_result_set(self, held_and_stored: Iterable[Tuple[Any, Any]],
                              result_set_id: str) -> None:
        """Count each held item, computed live, as held by ``result_set_id`` too
        from now on (#116): an Adopted item. A curve takes the numbers of the
        stored curve the set holds it as, its pen and channel untouched (§1.241); a spectrogram keeps its own block and location, so the one shown
        stays on screen. It stays the user's when the set leaves (§1.241). A
        no-op when none is held."""
        pairs = list(held_and_stored)
        if self._held.adopt([held for held, _ in pairs if isinstance(held, Spectrogram)], result_set_id,
                            self._applied_settings, self._lets_through):
            self._report_spectrograms()
        if self._model is None:
            return
        stored_by_trace = {id(trace): stored for trace, stored in pairs if isinstance(trace, Trace)}
        kept = []
        for held in self._model.traces:
            if id(held) in stored_by_trace:
                block = stored_by_trace[id(held)].block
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

    def _lets_through(self, spectrogram: Spectrogram) -> bool:
        """Whether the Trace filter lets ``spectrogram`` through; the mask reads
        it by the same identity it reads a curve by (dock §1.378 b.6)."""
        return self._mask is None or bool(self._mask(spectrogram))  # pyright: ignore[reportArgumentType]

    def _report_spectrograms(self) -> None:
        """The spectrograms held, or which one is shown, changed: the curves
        follow a moved Axis frame, then the change is reported."""
        self._follow_axis_frame()
        self._notify(SpectrogramsChanged())

    def _follow_axis_frame(self) -> None:
        """When the Shown spectrogram moved the Axis frame, resolve the curves
        again so the next report redraws them."""
        if self._held.take_axis_frame_moved() and self._model is not None:
            self._resolve()
            self._axis_frame_moved = True

    def _notify_curves_gone(self) -> None:
        """The last curve left: ``CurvesCleared`` when no spectrogram is held
        either, else ``CurvesReplaced`` -- the curves go, the background stays."""
        self._notify(CurvesReplaced() if self._held.items else CurvesCleared())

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
        title = resolve_graph_title(model.analysis_kind, model.traces)
        if title == model.view.title:
            return False
        self._model = replace(model, view=replace(model.view, title=title))
        return True

    def _resolve(self) -> None:
        self._visible = resolve_visible_traces(self._model, self._mask, self.axis_frame)

    def _notify(self, change: CurvesChange) -> None:
        if isinstance(change, SpectrogramsChanged) and self._axis_frame_moved:
            change = CurvesReplaced()  # the curves followed the Axis frame: redraw them too
        self._axis_frame_moved = False
        batch = self._batch
        if batch is not None and isinstance(change, SpectrogramsChanged):
            batch.spectrograms_changed = True
            return
        if batch is not None:
            batch.changed = True
            batch.first_curve |= isinstance(change, CurvesReplaced) and change.first_curve
            batch.pens = None  # a write other than _append_curve's append
            return
        # Every report redraws the spectrogram list: what it lists from now on.
        self._held.remember_listed(self._lets_through)
        if self._on_change is not None:
            self._on_change(change)
