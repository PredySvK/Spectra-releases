"""
What a tacho is, and which channel of a run is its tacho (behind `find_tacho_channel`).
"""
from core.channel_types import CHANNEL_TYPE_TACHO
from core.models import READING_WAVEFORM, resolve_channel_reading


def is_tacho_channel(channel_meta) -> bool:
    """Whether ``channel_meta`` is a tacho a computation can track against.

    Only a Waveform channel counts: a tacho-typed UNV spectrum stays in the
    index but is never computed from. The one definition
    for a file's own tacho and the one a user drops onto a channel.
    """
    return (getattr(channel_meta, "type", None) == CHANNEL_TYPE_TACHO
            and resolve_channel_reading(channel_meta) == READING_WAVEFORM)


def find_tacho_channel(run_index):
    """
    Return the first tacho channel of a run (`is_tacho_channel`), or ``None``
    when it has none. A waveform that then fails to read is not passed over
    here -- the read fails with its own error (§1.108).
    """
    if run_index is None:
        return None
    for channel_meta in getattr(run_index, "available_channels", {}).values():
        if is_tacho_channel(channel_meta):
            return channel_meta
    return None
