"""
Re-scaling a finished ``PlotModel`` in memory -- display settings, RMS/Peak,
global units, X domain, the axes its first curve puts up -- without disk I/O
or DSP recomputation.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping, Optional, Sequence

import numpy as np

from core.legend_config import LegendConfig
from view_models.analysis_kinds import ANALYSIS_SPECTRUM, resolve_curve_analysis_kind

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


def rebuild_with_first_curve_axes(model: PlotModel) -> PlotModel:
    """
    ``model`` with the axes its first curve puts up (dock §1.331) -- the one
    thing a graph's first curve decides beyond placing the others: the X
    domain every other curve is projected onto, the X range (a spectrum's
    from 0 Hz to its last bin), the ordinate's label, unit and quantity, and
    the graph's kind (the Analysis kind that shows the curve's block kind, a
    time record when none does). Applied whenever the first curve lands,
    changes or is shown anew, so a curve that becomes the first later puts
    up the same axes it would have put up on an empty graph.

    A first curve with no declared X quantity (a raw time record) leaves the
    graph's X domain and range as they are: it draws on any (dock §1.30).
    """
    if not model.traces:
        return model
    first = model.traces[0]
    analysis_kind = resolve_curve_analysis_kind(getattr(first.block, "kind", None))
    x_range = model.view.x_range
    if first.x_quantity:
        if first.x_quantity != model.x_domain:
            model = rebuild_with_domain(model, first.x_quantity)
        x_range = None
        if analysis_kind == ANALYSIS_SPECTRUM and first.x_raw is not None and len(first.x_raw) > 0:
            x_range = (0.0, float(np.max(first.x_raw)))
    y_label, y_unit = resolve_ordinate(first)
    return replace(model, analysis_kind=analysis_kind, view=replace(
        model.view, y_label=y_label, y_unit=y_unit, y_quantity=resolve_ordinate_quantity(first),
        x_range=x_range))


def rebuild_in_display_settings(model: PlotModel, settings: DisplaySettings) -> PlotModel:
    """
    Every trace of ``model`` again in ``settings``, rebuilt from its raw data
    as a whole and shown by ``build_trace_in_display_settings`` (ADR §1.60,
    §1.89, §1.185) -- after any display change (a spectrum Format, Amplitude
    or dB, an order cut / Overall Level RMS/Peak, the global units; §1.62
    point 22) and when another curve became the first (the first left the
    graph, #693, or a curve was put before it): exactly as if the curves had
    been added in ``settings`` in this order. Each trace records the Format x
    Amplitude it is now shown in. Runs purely in memory (< 1 ms), without
    disk I/O or DSP recomputation.

    Peak applies by each trace's own block kind, not the dock's analysis kind:
    a dock can carry both kinds at once (issue #128). The first curve puts up
    the primary axis and the graph's axes (``rebuild_with_first_curve_axes``); a
    compatible curve is re-reconciled onto it, an incompatible one keeps its
    own (secondary) unit; a spectrum in dB is re-derived from its new-unit
    linear value last.
    """
    if not model.traces:
        return model
    legend = model.legend_config
    first = _shown_trace(model.traces[0], settings, None, legend)
    against = resolve_primary_axis(first, settings.prefs)
    new_traces = [first] + [_shown_trace(tr, settings, against, legend) for tr in model.traces[1:]]
    return rebuild_with_first_curve_axes(replace(model, traces=new_traces))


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
    the X-axis counterpart of ``rebuild_in_display_settings``, and for the same reason
   : changing what domain the dock shows is a
    model rebuild, not something ``_draw_all()`` recomputes on every paint.

    A trace whose own quantity cannot be projected onto ``to_quantity`` is
    left exactly as it was -- ``_draw_all()`` is what decides such a trace can no
    longer be drawn, not this function, so its ``x`` is never left dangling in
    a domain nothing points at.
    """
    new_traces = [build_trace_in_x_domain(tr, to_quantity) for tr in model.traces]
    return replace(model, traces=new_traces, x_domain=to_quantity)
