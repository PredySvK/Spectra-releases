# =====================================================================
# FILE: signal_processing/dsp/windows.py
# =====================================================================
from typing import Callable, Mapping, Tuple

import numpy as np
import scipy.signal.windows

from core.dsp_configs import VALID_WINDOW_TYPES, resolve_dsp_choice

# One shape per name of VALID_WINDOW_TYPES, periodic (sym=False) as an FFT frame needs.
_SHAPES: Mapping[str, Callable[[int], np.ndarray]] = {
    "hann": lambda n: scipy.signal.windows.hann(n, sym=False),
    "hamming": lambda n: scipy.signal.windows.hamming(n, sym=False),
    "blackman": lambda n: scipy.signal.windows.blackman(n, sym=False),
    "flattop": lambda n: scipy.signal.windows.flattop(n, sym=False),
    "boxcar": lambda n: np.ones(n, dtype=np.float64),
}


def generate_window(window_type: str, n_samples: int) -> Tuple[np.ndarray, float, float, float]:
    """The window `window_type` over `n_samples`, with its amplitude (ACF) and
    linear energy (ECF) correction and its ENBW factor; an unknown window is refused."""
    # Two samples at least: a one-sample window has no shape to correct for.
    if n_samples < 2:
        raise ValueError(f"A window needs at least 2 samples, got {n_samples}.")

    w = _SHAPES[resolve_dsp_choice(window_type, VALID_WINDOW_TYPES, "window_type")](n_samples)

    sum_w = np.sum(w)
    sum_w2 = np.sum(w ** 2)

    if sum_w == 0 or sum_w2 == 0:
        raise ValueError("Generated window vector contains only zero weights.")

    acf = n_samples / sum_w
    ecf_linear = np.sqrt(n_samples / sum_w2)
    enbw_factor = (acf / ecf_linear) ** 2

    return w, acf, ecf_linear, enbw_factor
