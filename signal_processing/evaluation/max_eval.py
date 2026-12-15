# =====================================================================
# FILE: signal_processing/evaluation/max_eval.py
# =====================================================================
"""
Max: the highest valid value of a curve
and where it sits. Not Top-N maxima with N = 1 -- it has no parameters and
always returns exactly one Single value, empty rather than absent when every
sample is NaN (a curve entirely below resolution or above Nyquist). On an
order cut only its Resolved range is read: a cut that
never reaches it gets the empty Single value too.
"""

import numpy as np

from core.data_block import NVHDataBlock
from core.evaluation import CurveIdentity, SingleValue
from signal_processing.evaluation._edge import resolve_edge
from signal_processing.evaluation._ranking_view import resolve_ranking_amplitude
from signal_processing.evaluation.resolved_range import resolve_evaluated_values


def extract_max(block: NVHDataBlock, identity: CurveIdentity,
                amplitude_mode: str = "rms") -> SingleValue:
    """Extraction on one curve -- separate from
    aggregation across curves, which lives in runner.evaluate. The maximum
    of the `amplitude_mode` view: on a spectrum RMS and Peak can peak at
    different bins. An Imported PSD is ranked on its own PSD
    view."""
    values = resolve_evaluated_values(block, resolve_ranking_amplitude(block, amplitude_mode))
    finite = np.isfinite(values)
    if not finite.any():
        return SingleValue(identity=identity, block=block, sample_index=None)

    masked = np.where(finite, values, -np.inf)
    index = int(np.argmax(masked))
    return SingleValue(identity=identity, block=block, sample_index=index,
                       is_edge=resolve_edge(values, index))
