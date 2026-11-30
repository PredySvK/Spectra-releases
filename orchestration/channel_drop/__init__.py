"""
Channel-drop orchestration: route drop descriptors using dock facts as data.

This component decides which processing path a drop belongs to, removes
duplicate channels, resolves drop descriptors against the Data Pool (and
back) -- one way for every lane and every tab a drop opens --, the
settings a dropped channel is computed with -- one rule for every Analysis
kind (``resolve_drop_config``) --, and runs the drop: the order of
its lanes, the claim-run-release skeleton, the landing of every result (its
cache-hit lines, draw and keep; on a spectrogram which channels it holds and
the tacho the user dropped onto one, `plan_spectrogram_drop`)
and the error policy (``run_channel_drop``).
What it needs from the place the drop lands comes across one seam,
``DropTarget``; it never sees a Qt dock, an application context, a file or a
thread.

What does not belong here: dock type checks and UI effects (``gui/``), raw
channel I/O (``io_modules/``), or DSP calculations (``signal_processing/``).
"""

from orchestration.channel_drop._routing import (
    DropFacts,
    classify_drop_descriptors,
    drop_key,
    drop_keys,
    filter_duplicate_descriptors,
)
from orchestration.channel_drop._drop_plan import plan_channel_drop
from orchestration.channel_drop._drop_execution import DropOutcome, run_channel_drop
from orchestration.channel_drop._drop_target import DropInputs, DropTarget
from orchestration.channel_drop._drop_config import resolve_drop_config
from orchestration.channel_drop._spectrum_drop_config import resolve_spectrum_drop_config
from orchestration.channel_drop._result_content_drop_config import resolve_result_content_drop_config
from orchestration.channel_drop._pending_drops import PendingDrops
from orchestration.channel_drop._dropped_channels import (
    DroppedChannel,
    build_channel_descriptors,
    resolve_dropped_channels,
    resolve_tacho_per_file,
)
from orchestration.channel_drop._plotted_keys import read_plotted_keys
from orchestration.channel_drop._spectrogram_routing import SpectrogramDropPlan, plan_spectrogram_drop

__all__ = [
    "plan_channel_drop",
    "run_channel_drop",
    "DropOutcome",
    "DropTarget",
    "DropInputs",
    "resolve_drop_config",
    "resolve_spectrum_drop_config",
    "resolve_result_content_drop_config",
    "DropFacts",
    "classify_drop_descriptors",
    "drop_key",
    "drop_keys",
    "filter_duplicate_descriptors",
    "PendingDrops",
    "DroppedChannel",
    "resolve_dropped_channels",
    "resolve_tacho_per_file",
    "build_channel_descriptors",
    "read_plotted_keys",
    "SpectrogramDropPlan",
    "plan_spectrogram_drop",
]
