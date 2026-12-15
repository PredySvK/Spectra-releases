"""
Removing the DC offset from a time-domain signal before it is analysed.

Kept separate from `preconditions.py`: this transforms a signal, that one only
refuses one. The old `dsp/utils.py` held both under a name that described
neither.
"""

import numpy as np

from core.channel_types import CHANNEL_TYPE_ACCELEROMETER, CHANNEL_TYPE_TACHO


def remove_dc_offset(y_data: np.ndarray, channel_type: str = CHANNEL_TYPE_ACCELEROMETER) -> np.ndarray:
    """
    Removes the zero-frequency (DC) offset by subtracting the block mean.
    Leaves a tacho untouched: its mean is the rotation speed itself, and a
    speed trace taken down to zero makes every order frequency wrong.
    The mean is taken over the finite samples only: one invalid (NaN) sample
    must not turn every other sample into NaN (#673).

    Parameters:
        y_data (np.ndarray): 1D array of the time domain signal.
        channel_type (str): The Channel type of the samples (`core.channel_types`).

    Returns:
        np.ndarray: Detrended (or untouched) 1D signal.
    """
    if y_data is None or len(y_data) == 0:
        return y_data

    # The vocabulary is closed: a channel in rpm is typed tacho already
    # (core.units.determine_channel_type), so one comparison covers it.
    if channel_type == CHANNEL_TYPE_TACHO:
        return y_data

    # Subtract the arithmetic mean (AC coupling emulation)
    finite = np.isfinite(y_data)
    if finite.all():
        return y_data - np.mean(y_data)
    if not finite.any():
        return y_data
    return y_data - np.mean(y_data[finite])
