"""
Raw arrays + a ``UnitPreferences`` in, a finished ``PlotModel`` out.

Unit scaling, unit-string sanitising, legend text and the primary-vs-secondary
axis decision live here as pure functions, so the renderer is handed a model it
only has to draw. Lives in ``view_models/plot``
because a plot model is presentation state on Floor 3, importing no Qt and no
``app_context``: the builders are exercised in a plain unit test with no
``QApplication``. Re-scaling a finished model lives in ``_display_rebuild``;
which traces are visible, in ``_visible_traces``.

Where things are, in file order:

- Channel name of a computed block -- ``_channel_identity_source`` peels the
  ``1D Spectrum(...)`` / ``Order n [...]`` wrapper, ``_legend_channel_name``.
- ``build_compute_spec`` -- a curve's ``Trace.compute_spec`` from its block;
  ``_derive_from_block`` fills what a caller left out.
- ``traces_kept_after_unload`` -- which traces survive unloading result sets.
- Trace identity -- ``_set_curve_meta``, ``_legend_meta_for_block``, ``_curve_trace``.
- Overall Level -- ``overall_level_effective_band``,
  ``overall_level_band_differs_from_dock``.
- ``CurveInput`` and ``build_curve_trace`` -- every curve of a graph, its first or a further one,
  of any block kind (dock §1.331); the axes the first one gives the graph are
  ``_display_rebuild.rebuild_with_first_curve_axes``'s.
- ``build_spectrogram_model`` -- the Shown spectrogram's model.
- ``build_stored_curve_arguments`` -- ``GraphContent.add_curve`` arguments of a
  curve read back from a result set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from core.block_kinds import (
    KIND_ORDER_CUT,
    KIND_OVERALL_LEVEL,
    KIND_TIME_RESPONSE,
    META_EFFECTIVE_F_START,
    META_EFFECTIVE_F_STOP,
    PARAM_ORDER,
    STEP_READ,
    spec_for,
)
from core.channel_types import CHANNEL_TYPE_GENERAL_DYNAMIC
from core.curve_recipe import resolve_curve_recipe
from core.dsp_configs import COLOR_SCALE_DB
from io_modules.item_location import ResultSetItem
from core.units import UnitPreferences
from selection.channel_identity import strip_file_prefix
from signal_processing.result_blocks import require_uniform_rpm_axis

from ._block_values import build_trace_shown_as, resolve_curve_values
from ._display_settings import DisplaySettings
from ._shown_values import resolve_shown_values
from ._trace_display import (
    resolve_primary_axis,
    build_trace_in_display_settings,
    build_trace_in_x_domain,
)
from ._plot_model import (
    Pen,
    PlotModel,
    SpectrogramModel,
    Trace,
)

# result_blocks names a computed block after what it was computed from --
# f"1D Spectrum({name})", f"Waterfall({name})", f"Order {n} [{name}]",
# f"Overall Level({name})" -- so a
# Trace built from one carries that wrapper as its channel_name unless it is
# peeled back off here first. Left wrapped,
# selection.channel_identity.split_channel_base_and_direction (which only
# understands a plain reader label) can't find the direction suffix buried inside the wrapper, and the
# Filter panel's Channel facet showed the whole string, e.g.
# "1D Spectrum(Time for Inverter_Cover:+Z)", as one unrecognised "channel".
_ORDER_CUT_NAME_RE = re.compile(r"^Order\s+[\d.]+\s+\[(.*)\]$")
_WRAPPED_BLOCK_NAME_PREFIXES = ("1D Spectrum(", "Waterfall(", "Overall Level(", "Residual(")


def _channel_identity_source(block_name: str) -> str:
    match = _ORDER_CUT_NAME_RE.match(block_name)
    if match:
        return match.group(1)
    for prefix in _WRAPPED_BLOCK_NAME_PREFIXES:
        if block_name.startswith(prefix) and block_name.endswith(")"):
            return block_name[len(prefix):-1]
    return block_name


def _legend_channel_name(name: str, block: Optional[Any]) -> str:
    """The channel name a curve's Trace carries for its legend: with a block the
    legend names the curve itself (build_legend_text) on the identity name;
    without one the full name is all the curve has, and a display rebuild reads
    it back off the trace -- the same as first curve, as a later one and after any
    rebuild (#755, #757)."""
    if block is None:
        return strip_file_prefix(name)
    return strip_file_prefix(_channel_identity_source(name))


def _channel_type(source_meta: Optional[Dict[str, Any]]) -> str:
    if source_meta:
        return source_meta.get("channel_type", CHANNEL_TYPE_GENERAL_DYNAMIC)
    return CHANNEL_TYPE_GENERAL_DYNAMIC


def _file_name(source_meta: Optional[Dict[str, Any]]) -> str:
    return source_meta.get("file_name", "") if source_meta else ""


def build_compute_spec(block) -> Dict[str, Any]:
    """
    ``Trace.compute_spec`` for a curve computed from ``block`` -- the one recipe
    a live and a stored curve share (#665 C19): the curve recipe the block was
    stamped with (``core.curve_recipe``), empty for a block computed without
    one, plus the order of an order cut, which its own facet and the rpm to
    frequency projection read. ``block.processing`` stays out: it is only for
    drawing (#814).

    Public because the trace filter's curve identity and the Shown
    spectrogram derive the same recipe from a block; a curve whose recipe
    differed between them lost its Order/Analysis type/Parameter set facets
    in the Local Filter.
    """
    spec = resolve_curve_recipe(block) or {}
    order = block.provenance.params.get(PARAM_ORDER) if block.provenance else None
    if order is not None:
        spec[PARAM_ORDER] = order
    return spec


def _derive_from_block(block, compute_spec, x_quantity):
    """``compute_spec``/``x_quantity`` a caller did not supply, derived from
    ``block``. Every block's X axis names its quantity -- a time_response read
    too, so it is not drawn against another Axis frame (#1300); only its
    ``compute_spec`` has nothing to derive. Every other kind has its processing
    or, as an Imported result, comes from a file."""
    if block is None:
        return compute_spec, x_quantity
    if compute_spec is None and (getattr(block, "processing", None) is not None
                                 or block.provenance.step == STEP_READ and block.kind != KIND_TIME_RESPONSE):
        compute_spec = build_compute_spec(block)
    return compute_spec, x_quantity or block.primary_axis.quantity


def traces_kept_after_unload(traces: Sequence[Trace], ref_ids) -> List[Trace]:
    """
    Which of `traces` survive removing every curve read from `ref_ids`
    (result_content.unload_result_sets_from_dock) -- a curve with no
    `result_set_id` (a dropped channel, a live compute, a curve off a
    measurement) is never touched. An Adopted curve stays as the user's own
    curve (no set, numbers and pen untouched, the channel still dropped), so
    unticking a set switches the set off, not the channel (§1.241).
    """
    ids = set(ref_ids)
    kept = []
    for t in traces:
        if t.result_set_id not in ids:
            kept.append(t)
        elif t.adopted:
            kept.append(replace(t, result_set_id="", adopted=False))
    return kept


def _set_curve_meta(meta: Optional[Dict[str, Any]], source_meta: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The ``meta_ref`` of a curve read off a result set when it is built from its
    block, whose own meta says ``file_path``: the measurement goes under
    ``source_path``, because ``file_path`` is what says a channel is already
    plotted and would refuse the drop of that channel (§1.98)."""
    merged = {**(meta or {}), **(source_meta or {})}
    file_path = merged.pop("file_path", None)
    merged["source_path"] = merged.get("source_path") or file_path
    return merged


def _legend_meta_for_block(block, source_meta):
    """Keep an Imported result's order in the trace identity across display rebuilds."""
    if (block is not None and block.kind == KIND_ORDER_CUT
            and block.provenance.step == STEP_READ):
        return {**(source_meta or block.display_meta()),
                "imported_order": block.provenance.params.get(PARAM_ORDER)}
    return source_meta


def _curve_trace(*, x: np.ndarray, y: np.ndarray, source_label: str,
                 source_meta: Optional[Dict[str, Any]], block: Optional[Any]) -> Trace:
    """
    The identity of a curve -- file, channel, channel type, meta, block -- with
    its raw ``x`` / ``y``, before it is shown: the one rule behind every curve,
    first or not (#891), so a channel has the same legend and Local Filter
    channel wherever it lands. A ``source_label`` of a channel drop,
    "[file] channel", names the file and the channel apart.
    """
    source_meta = _legend_meta_for_block(block, source_meta)
    f_name, raw_ch_name = _legend_source(source_label, source_meta)
    return Trace(
        x=x, y=y, y_raw=y, x_raw=x, channel_type=_channel_type(source_meta),
        file_name=f_name, channel_name=_legend_channel_name(raw_ch_name, block), meta_ref=source_meta,
        block=block,
    )


def overall_level_effective_band(block) -> Tuple[float, float]:
    """The (f_start, f_stop) actually integrated for `block`."""
    lo = block.metadata.get(META_EFFECTIVE_F_START)
    hi = block.metadata.get(META_EFFECTIVE_F_STOP)
    return (float(lo), float(hi))


def overall_level_band_differs_from_dock(model: PlotModel, block) -> bool:
    """
    True when `block`'s effective band differs from any Overall Level curve
    already on `model` -- the pure half of ADR §1.62 point 14 (the caller,
    the Overall Level lane of ``run_channel_drop``, decides whether and what to log
    from this). At the Full Bandwidth default (point 13) neither legend names
    a band, so two files at different sample rates would otherwise integrate
    different bands with no visible sign of it in the graph.
    """
    if block.provenance.step == STEP_READ:
        return False        # an Imported level carries no band
    new_band = overall_level_effective_band(block)
    for trace in model.traces:
        existing = trace.block
        if existing is None or getattr(existing, "kind", None) != KIND_OVERALL_LEVEL:
            continue
        if existing.provenance.step == STEP_READ:
            continue        # an Imported level carries no band to compare
        if overall_level_effective_band(existing) != new_band:
            return True
    return False


def _legend_source(source_label: str, source_meta: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """The file name and raw channel name a curve's legend is built from."""
    # "[file] channel" only when it genuinely starts with the bracketed prefix;
    # splitting on the first "]" unconditionally broke a channel whose own name
    # contains "]" (audit 02 / 9.3).
    if source_label.startswith("[") and "]" in source_label:
        f_name, raw_ch_name = source_label.split("]", 1)
        return f_name.replace("[", "").strip(), raw_ch_name
    return _file_name(source_meta), source_label


@dataclass(frozen=True)
class CurveInput:
    """What a caller hands a graph for one curve (``GraphContent.add_curve``): its
    raw ``x`` / ``y`` in ``incoming_unit``, its identity and, optionally, its block
    -- before the graph shows it."""

    x: np.ndarray
    y: np.ndarray
    source_label: str
    incoming_unit: str
    source_meta: Optional[Dict[str, Any]] = None
    compute_spec: Optional[Dict[str, Any]] = None
    x_quantity: str = ""
    result_set_id: str = ""
    block: Optional[Any] = None


def build_curve_trace(model: PlotModel, curve: CurveInput, *, pen_slot: int,
                      settings: DisplaySettings) -> Trace:
    """
    ``curve`` as ``model`` shows it -- the one builder of every curve, the
    graph's first or a further one, whatever its block kind and however it
    came (channel drop, order cut, Result Pool load, live compute; dock
    §1.331). Raw values plus an optional block, shown in ``settings`` by the one rule a curve of its block kind is shown
    by (``resolve_curve_values``), on the carousel pen of ``pen_slot`` (the
    lowest slot no held curve uses), its X projected onto the model's X
    domain, placed against the primary axis the model's first curve puts up
    -- a curve of a model with no curves is the first and puts it up itself.
    What the first curve gives the graph beyond that, its axes and kind, is
    ``rebuild_with_first_curve_axes``'s.

    A caller handing over ``block`` always passes that block's own raw
    values/unit alongside it -- the display scaling is unconditional on that
    assumption, not guarded by an identity/unit sniff, which would silently
    mis-fire for a caller that broke it instead. A block with no
    compute_spec/x_quantity of the caller's own gets them derived here
    (``build_compute_spec``), so Local Filter's Order/Analysis type/Parameter
    set facets gate on it instead of dropping it into "(Empty)". A curve read
    off a result set keeps its block's identity, the measurement under
    ``source_path`` (``_set_curve_meta``). A level curve (Overall Level,
    Residual) is named by its block, not by ``source_label``: an order drop
    hands every block of its lane an "Order n [...]" label (issue #125).
    """
    block, source_label, source_meta = curve.block, curve.source_label, curve.source_meta
    if block is not None and spec_for(block.kind).is_level:
        source_label = block.name
    compute_spec, x_quantity = _derive_from_block(block, curve.compute_spec, curve.x_quantity)
    if curve.result_set_id and block is not None:
        source_meta = _set_curve_meta(block.display_meta(), source_meta)
    values = resolve_curve_values(block, settings, curve.y, curve.incoming_unit)
    trace = replace(
        _curve_trace(x=curve.x, y=values.values, source_label=source_label, source_meta=source_meta, block=block),
        compute_spec=compute_spec, x_quantity=x_quantity, result_set_id=curve.result_set_id,
        pen=Pen(color="", width=1.0, slot=pen_slot))
    against = resolve_primary_axis(model.traces[0], settings.prefs) if model.traces else None
    shown = build_trace_in_display_settings(
        build_trace_in_x_domain(trace, model.x_domain), values.values, values.unit, settings.prefs,
        db_squared=values.db_squared, against=against, legend_config=model.legend_config)
    # Recorded on the curve, not in its compute_spec: how it is shown is no part of its recipe.
    return build_trace_shown_as(shown, values)


def build_spectrogram_model(
    block,
    color_scale: str = "Linear",
    spectrum_format: str = "linear",
    amplitude_mode: str = "rms",
    decibel_scale: Optional[bool] = None,
    prefs: Optional[UnitPreferences] = None,
) -> SpectrogramModel:
    """
    The model of the Shown spectrogram ``GraphContent`` holds and a graph draws.

    The colour values are the block's shown values (``resolve_shown_values``):
    in the global Display unit of ``prefs``, as a curve's values are (§1.89,
    #947), and dB after that conversion, against the dB reference of ``prefs``
    -- so the renderer only ever draws ``z`` as given. ``color_scale`` is a
    display-only parameter (§1.21) -- passed in from ``app_context`` at build
    time, never stored on disk. The matrix is left in (frequency, tracking)
    order -- (y, x); the renderer transposes it for the ``ImageItem``.
    """
    # A saved result set reaches the image here too, not only a fresh compute.
    require_uniform_rpm_axis(block)
    frequency_axis, tracking_axis = block.axes

    is_db = (decibel_scale is True) or ("dB" in color_scale)
    matrix, mag_unit = resolve_shown_values(block, spectrum_format, amplitude_mode, prefs or UnitPreferences(),
                                            decibel=is_db)
    matrix = np.asarray(matrix, dtype=np.float64)
    effective_color_scale = color_scale if not is_db or "dB" in color_scale else COLOR_SCALE_DB

    return SpectrogramModel(
        z_unit=mag_unit,
        z=matrix,
        y=np.asarray(frequency_axis.values, dtype=np.float64),
        x=np.asarray(tracking_axis.values, dtype=np.float64),
        x_label=tracking_axis.label,
        x_unit=tracking_axis.unit,
        x_quantity=tracking_axis.quantity,
        color_scale=effective_color_scale,
        block=block,
        compute_spec=build_compute_spec(block),
    )


def build_stored_curve_arguments(curve: ResultSetItem) -> Dict[str, Any]:
    """
    The ``GraphContent.add_curve`` arguments of one curve a Result set read
    gave (``run_result_set_load``'s ``draw_curve``, its ``source_path``
    already filled in) -- how a loaded curve lands on a graph, for a graph
    tab and the Agent's export alike (#1173). Its block is the source of x,
    y, unit, settings and axis quantity (#665 C01): what the graph shows of
    the stored values is the one shown-values chain's (display-settings §1.365), as for
    a curve computed live.
    """
    return dict(
        source_label=curve.name,
        source_meta=curve.meta,
        block=curve.block,
        compute_spec=build_compute_spec(curve.block),
        x_quantity=curve.block.axes[0].quantity,
        result_set_id=curve.result_set_id,
    )
