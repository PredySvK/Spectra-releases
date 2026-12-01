"""
Where the Band RMS band stands on a spectrum and what its readout says, without
Qt -- the dock only draws the two lines and the text.

Both work in Hz, the spectrum's own unit. The global X axis unit only
scales the edges the readout names (issue #459), so the level never depends on it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np

from core.axis_projections import XAxisDisplay
from core.unit_label import build_unit_label
from core.units import UnitPreferences, check_units_compatibility, convert_numeric_array
from signal_processing.dsp.levels import compute_band_rms, compute_density_band_rms
from view_models.display_prefix import resolve_number_format

from ._legend_settings import base_display_unit
from ._plot_model import Trace

UNAVAILABLE = "Band RMS unavailable"


@dataclass(frozen=True)
class BandRmsSpan:
    """In Hz: the spectrum's extent the band must stay in, and where it stands."""

    low: float
    high: float
    start: float
    stop: float


def resolve_band_rms_span(band: Optional[Tuple[float, float]],
                          frequencies: Optional[np.ndarray]) -> Optional[BandRmsSpan]:
    """Where the band stands on a spectrum of ``frequencies``: ``band`` clamped to
    the spectrum's extent, or a default window when nothing was dragged yet or the
    band lies wholly outside the spectrum. None when the spectrum has too few points
    to hold a band."""
    if frequencies is None or len(frequencies) < 2:
        return None
    low, high = float(frequencies[0]), float(frequencies[-1])
    if band is not None:
        start, stop = max(low, float(band[0])), min(high, float(band[1]))
        if start < stop:
            return BandRmsSpan(low, high, start, stop)
    width = high - low
    return BandRmsSpan(low, high, low + 0.10 * width, low + 0.35 * width)


def _plain_unit(trace: Trace) -> str:
    """The plain physical unit behind a curve's label -- a 'dB' axis unit resolved
    back to a source unit the curve actually has."""
    unit = trace.unit.strip()
    if unit == "dB":
        if trace.source_unit and trace.source_unit != "dB":
            unit = trace.source_unit
        elif trace.block is not None:
            unit = trace.block.value_unit
    return base_display_unit(unit)


def _resolve_level(trace: Trace, start: float, stop: float, unit: str) -> Tuple[float, str]:
    """The Band RMS of ``trace`` between ``start`` and ``stop`` and the unit it is in:
    ``unit`` when the level converts to it, else the block's own plain unit, so the
    number never stands beside a unit it is not in. The level is an RMS of the
    block's energy, so it converts from the unit behind the block's label --
    'g', not '(g)^2' or '(g)^2/Hz' (AS03)."""
    block = trace.block
    if block.is_canonical:
        level = compute_band_rms(frequencies=trace.x, p_canon=block.values, f_start=start, f_stop=stop)
    else:   # an imported PSD (`has_band_rms`)
        level = compute_density_band_rms(trace.x, block.values, f_start=start, f_stop=stop)
    level_unit = base_display_unit(block.value_unit) if block.value_unit else unit
    if unit and level_unit and check_units_compatibility(level_unit, unit):
        return float(convert_numeric_array(np.array([level]), from_unit=level_unit, to_unit=unit)[0]), unit
    return level, level_unit


def build_band_rms_readout(trace: Trace, start: float, stop: float, x_axis: XAxisDisplay,
                           prefs: UnitPreferences) -> str:
    """The text beside the band: the Band RMS of ``trace`` between ``start`` and
    ``stop`` (Hz), the band's edges on the X axis as drawn and the curve's legend
    text, since a graph may hold several curves and the one measured may be hidden.
    Two lines, because a third would lie on the legend's first row. Says it is
    unavailable when the curve has no exact Band RMS (neither canonical bin
    energy nor an imported PSD) or the band cannot be measured (#673)."""
    if trace.block is None or not trace.block.has_band_rms:
        return f"{UNAVAILABLE}\n{trace.label}"
    unit = _plain_unit(trace)
    try:
        level, unit = _resolve_level(trace, start, stop, unit)
    except Exception as exc:
        return f"{UNAVAILABLE}: {exc}\n{trace.label}"
    number_format = resolve_number_format(unit, prefs)
    return (
        f"Band RMS  {number_format.format(level)} {build_unit_label(number_format.shown_unit, 'linear', 'rms')}\n"
        f"{start * x_axis.scale:,.1f} – {stop * x_axis.scale:,.1f} {x_axis.unit}  ·  {trace.label}"
    )
