"""
Re-scaling a finished ``PlotModel`` in memory -- display settings, RMS/Peak,
global units, X domain -- without disk I/O or DSP recomputation.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping, Optional, Sequence

from core.legend_config import LegendConfig

from ._block_values import build_trace_shown_as, resolve_curve_values
from ._display_settings import DisplaySettings
from ._plot_model import PlotModel, Trace
from ._trace_display import (
    PrimaryAxis,
    resolve_primary_axis,
    resolve_ordinate,
    resolve_ordinate_quantity,
    build_trace_in_display_settings,
    build_trace_in_x_domain,
    build_trace_legend,
)


def _shown_trace(tr: Trace, settings: DisplaySettings, against: Optional[PrimaryAxis],
                 legend_config: LegendConfig) -> Trace:
    """``tr`` rebuilt from its raw data in ``settings`` by the one rule a curve
    of its block kind is added by (``resolve_curve_values``), placed ``against``
    the primary axis (None: ``tr`` is the graph's first curve). It records the Format x
    Amplitude it is now shown in; its Curve name follows ``legend_config``."""
    shown = resolve_curve_values(tr.block, settings, tr.y_raw, tr.source_unit)
    return build_trace_in_display_settings(
        build_trace_shown_as(tr, shown), shown.values, shown.unit, settings.prefs,
        db_squared=shown.db_squared, against=against, legend_config=legend_config)


def build_trace_with_block_numbers(model: PlotModel, trace: Trace, block, settings: DisplaySettings) -> Trace:
    """``trace``, held by ``model``, with the numbers of ``block`` shown in
    ``settings`` where it stands now: its pen, names and channel stay. What lets an
    Adopted curve show its result set's numbers when the set lands second (#921)."""
    axis = block.primary_axis
    renumbered = build_trace_in_x_domain(
        replace(trace, x=axis.values, x_raw=axis.values, x_quantity=axis.quantity or trace.x_quantity,
                y_raw=block.values, source_unit=block.value_unit, block=block),
        model.x_domain)
    if model.traces[0] is trace:
        return _shown_trace(renumbered, settings, None, model.legend_config)
    return _shown_trace(renumbered, settings, resolve_primary_axis(model.traces[0], settings.prefs),
                        model.legend_config)


def _rebuild_traces(model: PlotModel, settings: DisplaySettings) -> PlotModel:
    """
    The one pass over ``model``'s traces: every trace
    is rebuilt from its raw data in ``settings`` as a whole and shown by
    ``build_trace_in_display_settings`` -- dB for a spectrum only, with the formula its block names --
    the first curve putting up the primary axis the others are placed
    against; the ordinate label follows.
    """
    if not model.traces:
        return model
    legend = model.legend_config
    first = _shown_trace(model.traces[0], settings, None, legend)
    against = resolve_primary_axis(first, settings.prefs)
    new_traces = [first] + [_shown_trace(tr, settings, against, legend) for tr in model.traces[1:]]
    y_label, y_unit = resolve_ordinate(first)
    return replace(model, traces=new_traces, view=replace(
        model.view, y_label=y_label, y_unit=y_unit, y_quantity=resolve_ordinate_quantity(first)))


def rebuild_around_first(model: PlotModel, settings: DisplaySettings) -> PlotModel:
    """
    ``model`` placed again around its first curve -- for when another curve
    became the first one (the first left the graph, #693, or a curve was put
    before it). Every trace is rebuilt from its raw data in ``settings`` (the
    ones the graph last applied), the first one putting up the primary axis
    and every other one placed against it, exactly as if they had been added
    in ``settings`` in this order. The ordinate label follows.
    """
    return _rebuild_traces(model, settings)


def rebuild_spectrum_with_display_settings(model: PlotModel, settings: DisplaySettings) -> PlotModel:
    """
    Every trace of ``model`` again in ``settings`` after a spectrum Format,
    Amplitude or dB change; each trace records the Format x
    Amplitude it is now shown in. Runs purely in-memory (< 1 ms), without disk
    I/O or DSP recomputation.
    """
    return _rebuild_traces(model, settings)


def rebuild_amplitude_mode_display(model: PlotModel, settings: DisplaySettings) -> PlotModel:
    """
    Every trace of ``model`` again in ``settings`` after an RMS/Peak change
   ; each trace records the Format x Amplitude it is
    now shown in. Runs purely in-memory (< 1 ms), without disk I/O or DSP
    recomputation.

    Peak applies by each trace's own block kind, not the dock's
    ``analysis_kind``: a dock can carry both kinds at once (an Overall Level
    set loaded from the Result Pool into an order-tracking dock, or an
    order-cut set loaded into an Overall Level dock -- issue #128), and
    toggling Amplitude in either dock's View group must rescale every such
    trace. Any other trace keeps the values it was added with (§1.185).
    """
    return _rebuild_traces(model, settings)


def rebuild_with_units(model: PlotModel, settings: DisplaySettings) -> PlotModel:
    """
    A fresh model with every trace rebuilt from its raw data in ``settings``
    after a global unit change -- no disk, no DSP. The first curve fixes the
    primary axis unit; a compatible curve is re-reconciled onto it, an
    incompatible one keeps its own (secondary) unit. Legend text and the
    ordinate label follow; a spectrum in dB is re-derived from its new-unit
    linear value last.
    """
    return _rebuild_traces(model, settings)


def rebuild_with_legend(model: PlotModel, legend_config: LegendConfig,
                        records: Optional[Sequence[Optional[Mapping[str, Any]]]] = None) -> PlotModel:
    """
    ``model`` with ``legend_config`` and every trace's Curve name assembled by it
    in the unit the trace is shown in now -- the values, axes and pens stay
    (plot §1.296). ``records`` is one Curve metadata record per trace, in the
    order of ``model.traces``, for the metadata parts. Pure text, no disk or DSP.
    """
    records = records if records is not None else [None] * len(model.traces)
    return replace(model, legend_config=legend_config, traces=[
        replace(tr, label=build_trace_legend(tr, tr.unit, legend_config, record))
        for tr, record in zip(model.traces, records, strict=True)])


def rebuild_with_domain(model: PlotModel, to_quantity: str) -> PlotModel:
    """
    A fresh model with ``x_domain`` set to ``to_quantity`` and every
    projectable trace's ``x`` recomputed from its untouched ``x_raw`` --
    the X-axis counterpart of ``rebuild_with_units``, and for the same reason
   : changing what domain the dock shows is a
    model rebuild, not something ``_draw_all()`` recomputes on every paint.

    A trace whose own quantity cannot be projected onto ``to_quantity`` is
    left exactly as it was -- ``_draw_all()`` is what decides such a trace can no
    longer be drawn, not this function, so its ``x`` is never left dangling in
    a domain nothing points at.
    """
    new_traces = [build_trace_in_x_domain(tr, to_quantity) for tr in model.traces]
    return replace(model, traces=new_traces, x_domain=to_quantity)
