"""
Live compute orchestration: background payload execution for interactive
analysis (what runs, in what order, when a channel is dropped on a tab or a
tab is refreshed).

Plain worker functions (no Qt, no AppContext) that coordinate reading raw
channels from disk and running DSP pipelines for live workspace tabs.
`run_live_compute` is one channel's whole compute -- a restored curve's Tab
cache file, cache lookup, read, DSP -- in one worker task; the
drop workers run it for every channel of a drop. `resolve_restore_config` is
the config a restored curve computes with: its saved Curve recipe, the
ribbon's only without one.

What does not belong here: Qt widgets or dock manipulation (gui/), plot
models or curve formatting (view_models/), active project state (session/),
or core DSP algorithms (signal_processing/) -- orchestration coordinates
them, it does not implement them.
"""

from orchestration.live_compute._cache_hit import (
    build_cache_hit_line,
    build_curve_subject,
    build_wanted_block_params,
    read_cached_blocks,
    resolve_cache_finder,
)
from orchestration.live_compute._restore_config import (
    RestoreConfig,
    build_restore_config_line,
    resolve_restore_config,
)
from orchestration.live_compute._live_result import (
    LiveFailure,
    LiveRequest,
    LiveResult,
    run_live_compute,
)
from orchestration.live_compute._drop_workers import (
    DropRestore,
    run_overall_level_drops,
    run_order_drops,
    run_spectrogram_drops,
    read_simple_drops,
)
from orchestration.live_compute._file_tracking import FileTracking

__all__ = [
    "DropRestore",
    "FileTracking",
    "LiveFailure",
    "LiveRequest",
    "LiveResult",
    "RestoreConfig",
    "build_cache_hit_line",
    "build_curve_subject",
    "build_wanted_block_params",
    "read_cached_blocks",
    "build_restore_config_line",
    "run_overall_level_drops",
    "run_live_compute",
    "run_order_drops",
    "run_spectrogram_drops",
    "read_simple_drops",
    "resolve_cache_finder",
    "resolve_restore_config",
]
