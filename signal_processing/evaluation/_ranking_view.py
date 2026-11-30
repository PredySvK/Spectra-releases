# =====================================================================
# FILE: signal_processing/evaluation/_ranking_view.py
# =====================================================================
"""
The view Max and Top-N maxima rank a curve on, one rule for both:
the Linear view of the requested Amplitude -- Format never moves a maximum
(ADR §1.64 point 4) -- unless the block has no Linear view. An Imported PSD
shows only PSD (dsp §1.320): it is ranked on the square root of its density,
an amplitude whose dB (20*log10) is the density's power dB (10*log10), so the
prominence rule keeps its meaning and no invalid PSD -> Linear conversion is
made.
"""

import numpy as np

from core.data_block import NVHDataBlock


def resolve_ranking_amplitude(block: NVHDataBlock, amplitude_mode: str) -> np.ndarray:
    """Amplitude-like values of `block` to rank maxima on, NaN where the
    block has no value."""
    if block.can_show("linear"):
        values, _unit = block.to_display_values("linear", amplitude_mode)
        return np.asarray(values, dtype=float)
    density, _unit = block.to_display_values("psd", amplitude_mode)
    density = np.asarray(density, dtype=float)
    return np.sqrt(np.where(density >= 0.0, density, np.nan))
