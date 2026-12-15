"""
Tab channels: what one open graph or spectrogram tab holds
of its channels, and the open tabs' channels together.

`TabChannels` owns a tab's `GraphContent` -- its curves and spectrograms
alike -- and the tachos its channel drops already read. A Refresh, the
capture for a Save, a channel drop landing (its facts and inputs, a recompute
replacing a channel, a reopened channel placed, a tacho held, the items kept
in the Tab cache and located there once written, a curve merged into a result
set's) and a moved file are its calls. `build_tab_channels` builds it; the
dock builds its own and only shows it.

`OpenTabChannels` reaches every open tab at once: a moved file re-points the
channels of each and then the Tab cache names.

What does NOT belong here: drawing and the Qt dock (gui/workspace), the curve
and spectrogram models (view_models.plot), the order and lanes of a drop
(orchestration.channel_drop) and the Tab cache names and writes
(orchestration.tab_cache).
"""

from orchestration.tab_channels._tab_channels import (
    GraphTabChannels,
    TabChannels,
    build_tab_channels,
)
from orchestration.tab_channels._open_tab_channels import OpenTabChannels

__all__ = [
    "GraphTabChannels",
    "OpenTabChannels",
    "TabChannels",
    "build_tab_channels",
]
