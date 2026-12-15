"""
One channel a graph holds, as a Save writes it -- the same record for a graph's
curves and its spectrograms (``GraphContent.channel_records``), so what a saved
tab holds is one code for both (#1063).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ._channel_identity import ChannelKey, build_channel_key


@dataclass(frozen=True)
class ChannelRecord:
    """A channel the user dropped or opened the graph on: its address, the
    recipe its first curve was computed with, the pens of its curves
    (``build_pen_records``; None for a spectrogram, which draws no curve) and
    the tacho the user dropped onto it (its ``TACHO_KEY`` address; None for the
    file's own)."""

    file_path: str
    channel_index: int
    channel_name: str
    compute_spec: Optional[Dict[str, Any]] = None
    pens: Optional[List[Dict[str, Any]]] = None
    tacho: Optional[Dict[str, Any]] = None
    # The graph shows this channel's spectrogram (§1.380 b.2): a reopen shows it again.
    shown: bool = False

    @property
    def address(self) -> ChannelKey:
        """The channel's ``build_channel_key``: what its Tab cache file is kept under."""
        return build_channel_key(self.file_path, self.channel_index)
