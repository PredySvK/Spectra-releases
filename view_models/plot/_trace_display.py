"""
Trace in display settings -- the one rule that turns a curve's linear values into
the finished ``Trace`` a graph draws.

The builders of a graph's first curve and of every curve after it, and the in-memory
rebuilds (units, RMS/Peak, dB), all end in ``build_trace_in_display_settings`` instead of
each carrying their own copy of global-unit conversion, dB-last and primary/secondary
axis routing.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Mapping, Optional, Tuple

import numpy as np

from core.axis_projections import can_project, project_x
from core.legend_config import LegendConfig
from core.channel_types import (
    CHANNEL_TYPE_ACCELEROMETER, CHANNEL_TYPE_MICROPHONE, CHANNEL_TYPE_TACHO, CHANNEL_TYPE_VOLTAGE,
)
from core.units import (
    UnitPreferences,
    check_units_compatibility,
    convert_numeric_array,
    convert_signal_to_global_unit,
    resolve_db_reference,
    sanitize_unit_string,
)

from ._block_values import to_decibels
from ._legend_settings import build_legend_text, format_display_unit
from ._plot_model import Trace

# Ordinate-axis title per channel type (core.units.determine_channel_type).
# "general_dynamic" and anything unmapped fall back to the neutral "Amplitude".
_AXIS_QUANTITY_LABELS = {
    CHANNEL_TYPE_ACCELEROMETER: "Acceleration",
    CHANNEL_TYPE_MICROPHONE: "Sound Pressure",
    CHANNEL_TYPE_VOLTAGE: "Voltage",
    CHANNEL_TYPE_TACHO: "Speed",
}


def y_axis_label(channel_type: str) -> str:
    return _AXIS_QUANTITY_LABELS.get(channel_type, "Amplitude")


def resolve_curve_axis(
    primary_unit: Optional[str],
    unit: str,
    *,
    primary_is_db: bool = False,
    is_db: bool = False,
) -> str:
    """Decide whether a curve in ``unit`` belongs on the 'primary' or 'secondary' axis (#355).

    A curve shares the primary axis when both it and the primary axis are in
    dB, or when both are linear and their units are compatible (e.g. g RMS and
    m/s^2 RMS). In all other cases (different physical quantities or dB mixed
    with linear), the curve is routed to the secondary axis.
    """
    if primary_is_db and is_db:
        return "primary"
    if not primary_is_db and not is_db and primary_unit and check_units_compatibility(primary_unit, unit):
        return "primary"
    return "secondary"


@dataclass(frozen=True)
class PrimaryAxis:
    """What a curve is placed against: the primary axis's linear display unit
    (before any dB) and whether it is shown in dB. The graph's first curve
    fixes it (``resolve_primary_axis``)."""

    unit: str
    is_db: bool


# The primary axis while a graph holds no curve: everything routes to the
# secondary axis.
NO_PRIMARY_AXIS = PrimaryAxis("", False)


def resolve_primary_axis(first: Trace, prefs: UnitPreferences) -> PrimaryAxis:
    """The primary axis the graph's first curve ``first`` puts up. A dB trace has
    lost its linear unit, so it is derived again from the trace's own raw unit."""
    if first.unit != "dB":
        return PrimaryAxis(first.unit, False)
    _, unit = convert_signal_to_global_unit(np.zeros(1), first.source_unit, first.channel_type, prefs)
    return PrimaryAxis(sanitize_unit_string(unit), True)


def build_trace_in_x_domain(trace: Trace, domain: str) -> Trace:
    """``trace`` with its ``x`` its native ``x_raw`` projected onto the graph's X
    ``domain`` (dock §1.30): the one rule a curve added to a graph, a curve
    renumbered in place and a domain rebuild all put X through, so the
    projection the X gate lets a curve in by is also what it is drawn with.
    A curve already on ``domain``, with no declared quantity, or that cannot
    be projected is returned as it is -- whether it is drawn is the gate's call."""
    if not domain or not trace.x_quantity or trace.x_raw is None or trace.x_quantity == domain:
        return trace
    params = trace.compute_spec or {}
    if not can_project(trace.x_quantity, domain, params):
        return trace
    return replace(trace, x=project_x(trace.x_raw, trace.x_quantity, domain, params))


def build_trace_in_display_settings(
    trace: Trace,
    linear_y: np.ndarray,
    linear_unit: str,
    prefs: UnitPreferences,
    *,
    db_squared: Optional[bool] = None,
    against: Optional[PrimaryAxis] = None,
    legend_config: LegendConfig = LegendConfig(),
) -> Trace:
    """
    ``trace`` (its identity: names, channel type, block, pen, ...) with the
    values it is shown with, from its ``linear_y`` / ``linear_unit``:

    1. physical conversion to the global unit of ``prefs``;
    2. the axis -- ``against`` None makes it the graph's first curve, which puts
       up the primary axis; otherwise a curve in a unit compatible with the
       primary axis shares it and is converted onto its unit, anything else
       goes to the secondary axis (#355);
    3. dB last, from the converted values against the dB reference of ``prefs``
       (``db_squared`` not None: the 10*log10 formula for a squared format, else
       20*log10; issues #354, #947);
    4. the Curve name for the resulting unit, assembled by ``legend_config``.

    ``linear_y`` / ``linear_unit`` become ``y_raw`` / ``source_unit``.
    """
    render_y, target_unit = convert_signal_to_global_unit(linear_y, linear_unit, trace.channel_type, prefs)
    unit = sanitize_unit_string(target_unit)
    is_db = db_squared is not None

    if against is None:
        axis = "primary"
    else:
        axis = resolve_curve_axis(against.unit, unit, primary_is_db=against.is_db, is_db=is_db)
        if axis == "primary" and against.unit and check_units_compatibility(against.unit, unit):
            render_y = convert_numeric_array(render_y, from_unit=unit, to_unit=against.unit)
            unit = against.unit
    if is_db:
        reference = resolve_db_reference(unit, trace.channel_type, prefs)
        render_y, unit = to_decibels(render_y, db_squared, reference), "dB"

    label = build_trace_legend(trace, unit, legend_config)
    return replace(
        trace, y=render_y, unit=unit, label=label, axis=axis,
        y_raw=linear_y, source_unit=linear_unit,
    )


def build_trace_legend(trace: Trace, unit: str, legend_config: LegendConfig,
                       curve_metadata: Optional[Mapping[str, Any]] = None) -> str:
    """The Curve name of ``trace`` shown in ``unit``: what every caller of the
    one legend rule (``build_legend_text``) hands it from a trace, with its
    Curve metadata record when the graph has one."""
    return build_legend_text(trace.file_name, trace.channel_name, unit, trace.meta_ref, trace.block,
                             legend_config, curve_metadata)


def resolve_ordinate_quantity(trace: Trace) -> str:
    """The quantity of ``trace``'s Y values: ``"rpm"`` for a speed channel, else ""."""
    return "rpm" if trace.channel_type == CHANNEL_TYPE_TACHO else ""


def resolve_ordinate(first: Trace) -> Tuple[str, str]:
    """The (label, unit) of the ordinate axis the graph's first curve ``first`` puts up."""
    if first.unit == "dB":
        return "Amplitude", "dB"
    return y_axis_label(first.channel_type or ""), format_display_unit(first.unit)
