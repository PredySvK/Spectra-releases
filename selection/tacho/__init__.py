"""
Tacho rule for the selection floor.

Selection floor: which subset of curves or measurements is relevant? Tacho
says what a tacho is (`is_tacho_channel`, a Tacho-type waveform) and picks the
one channel a run's RPM tracking reads (the first such), so Order Tracking,
Overall Level, the spectrogram and the drop planners share one rule. It also
answers whether a file's tacho has to be interpolated onto its channels (Tacho
interpolation): the one rule behind the Data Pool flag and the log line.

What does not belong here: reading the channel (io_modules/), the wording of
the refusal shown to the user (gui/), or Qt.
"""

from ._interpolation import TachoInterpolation, find_tacho_interpolation, read_channel_rate, tacho_interpolates
from ._tacho import find_tacho_channel, is_tacho_channel

__all__ = [
    "TachoInterpolation",
    "find_tacho_channel",
    "find_tacho_interpolation",
    "is_tacho_channel",
    "read_channel_rate",
    "tacho_interpolates",
]
