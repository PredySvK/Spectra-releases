"""
Shown values -- the one chain that turns a curve into the values and Unit label
the user sees (display-settings §1.365, §1.185, dsp §1.60):

1. the block's view in a Format x Amplitude (``resolve_block_values``, the one
   RMS / Peak rule for every kind);
2. the global Display unit of the unit preferences;
3. dB last, for a spectrum only, against the dB reference of the preferences
   (``to_decibels_against_reference``).

The spectrogram and Evaluation read a curve through ``resolve_shown_values``;
Evaluation stops before dB -- its own Format x Amplitude, never dB, is another
view of the curve, not another way to it. The graph takes the same three steps
in ``build_trace_in_display_settings`` and places the curve on an axis between
the second and the third.
"""

from __future__ import annotations

from typing import Any, Optional, Tuple

import numpy as np

from core.block_kinds import KIND_SPECTROGRAM, KIND_SPECTRUM
from core.data_block import resolve_display_unit
from core.units import UnitPreferences, convert_signal_to_global_unit, resolve_db_reference

from ._block_values import resolve_block_values, to_decibels


def to_decibels_against_reference(values: np.ndarray, unit: str, channel_type: str,
                                  prefs: Optional[UnitPreferences], is_squared: bool) -> np.ndarray:
    """``values`` in ``unit`` (a Unit label in its Display unit) in dB against
    the dB reference ``prefs`` set for it -- the 10*log10 formula for a squared
    format (``is_squared``), else 20*log10 (issues #354, #947)."""
    return to_decibels(values, is_squared, resolve_db_reference(unit, channel_type, prefs))


def resolve_shown_unit(
    kind: str,
    value_unit: str,
    channel_type: str,
    spectrum_format: str,
    amplitude_mode: str,
    prefs: Optional[UnitPreferences],
    *,
    decibel: bool = False,
) -> str:
    """
    The Unit label ``resolve_shown_values`` gives a block of ``kind`` stored
    in ``value_unit``, read without its values -- what a Result set's curves
    are shown in before any of them is read.
    """
    if decibel and kind in (KIND_SPECTRUM, KIND_SPECTROGRAM):
        return "dB"
    unit = resolve_display_unit(kind, value_unit, spectrum_format, amplitude_mode)
    if prefs is not None:
        _values, unit = convert_signal_to_global_unit(None, unit, channel_type, prefs)
    return unit


def resolve_shown_values(
    block: Any,
    spectrum_format: str,
    amplitude_mode: str,
    prefs: Optional[UnitPreferences],
    *,
    decibel: bool = False,
) -> Tuple[np.ndarray, str]:
    """
    The values of ``block`` and their Unit label as shown in ``spectrum_format``
    x ``amplitude_mode``: in the global Display unit of ``prefs`` (None: the
    block's own unit), in dB when ``decibel`` asks for it and the block is a
    spectrum -- "dB" is then the unit. A kind with neither Format nor Amplitude
    (a time record) shows its own values.
    """
    view = resolve_block_values(block, spectrum_format, amplitude_mode)
    values, unit = (view.values, view.unit) if view is not None else (block.values, block.value_unit)
    if prefs is not None:
        values, unit = convert_signal_to_global_unit(values, unit, block.channel_type, prefs)
    if decibel and view is not None and view.db_is_squared is not None:
        return to_decibels_against_reference(values, unit, block.channel_type, prefs, view.db_is_squared), "dB"
    return np.asarray(values), unit
