"""Background worker payloads for channels dropped onto live analysis docks."""

import dataclasses
from typing import Any, Dict, Optional

from core.block_kinds import KIND_ORDER_CUT, KIND_OVERALL_LEVEL, KIND_SPECTROGRAM, KIND_SPECTRUM
from core.channel_drop import TAB_CACHE_KEY, TACHO_KEY
from io_modules.data_accessor import DataAccessor
from orchestration.live_compute._cache_hit import build_curve_subject
from orchestration.live_compute._file_tracking import FileTracking, order_by_file
from orchestration.live_compute._live_result import (
    LiveFailure, LiveRequest, run_live_compute,
)
from orchestration.live_compute._restore_config import RestoreConfig, build_restore_config_line
from orchestration.tab_cache import resolve_tab_cache_read_path


@dataclasses.dataclass(frozen=True)
class DropRestore:
    """
    What the restored channels of one drop task bring along:
    `project_path` finds the Tab cache file each descriptor names
    (`TAB_CACHE_KEY`), read before anything is computed; `resolved` is the
    saved recipe the task's config came from, said in one line per channel
    -- only when that channel is computed after all. `subject` names the
    analysis in that line ("Spectrum").
    """
    project_path: Optional[str] = None
    subject: str = ""
    resolved: Optional[RestoreConfig] = None

    def request_fields(self, desc, channel_name: str) -> Dict[str, Any]:
        """The `LiveRequest` fields of one restored descriptor."""
        notices = ()
        if self.resolved is not None:
            notices = (build_restore_config_line(build_curve_subject(self.subject, channel_name), self.resolved),)
        return {
            "tab_cache_path": resolve_tab_cache_read_path(self.project_path, desc.get(TAB_CACHE_KEY)),
            "compute_notices": notices,
        }


def _restore_fields(restore: Optional[DropRestore], desc, channel_name: str) -> Dict[str, Any]:
    return restore.request_fields(desc, channel_name) if restore is not None else {}


def read_simple_drops(prepared, spectrum_config, finder=None, progress_fn=None, *,
                      restore: Optional[DropRestore] = None):
    """
    Read dropped channels and, with a `spectrum_config`, make their spectra:
    one `run_live_compute` per channel, so a spectrum the result-set cache
    already holds reads nothing (`finder`, None to skip the cache), nor one a
    restored channel finds in its Tab cache file (`restore`).

    Returns `(rendered, log_lines)`; a row is `(desc, data_block,
    spectrum_result)` -- without a `spectrum_config` `data_block` is the raw
    channel read and `spectrum_result` None; with one `data_block` is None and
    `spectrum_result` the spectrum's `LiveResult`.
    """
    rendered, log_lines = [], []
    for position, (desc, mock_run, mock_meta) in enumerate(prepared):
        # Channels finished so far; the last is counted when the task returns.
        if progress_fn is not None and position:
            progress_fn(position, len(prepared))
        failure = None
        if spectrum_config is None:
            try:
                rendered.append((desc, DataAccessor.fetch_channel_data(mock_run, mock_meta), None))
            except Exception as error:
                failure = error
        else:
            result = run_live_compute(LiveRequest(
                run_index=mock_run, channel_meta=mock_meta, block_kind=KIND_SPECTRUM,
                config=spectrum_config,
                **_restore_fields(restore, desc, desc.get("channel_name", "")),
            ), finder)
            log_lines.extend(result.notices)
            if isinstance(result, LiveFailure):
                failure = result.message
            else:
                rendered.append((desc, None, result))
        if failure is not None:
            log_lines.append(
                f"ERROR: Dropped channel processing failed for "
                f"{desc.get('channel_name', 'Unknown')}: {failure}"
            )
    return rendered, log_lines


def run_order_drops(prepared, finder, config, shared_scratch=None,
                    with_overall_level=False, progress_fn=None, *,
                    restore: Optional[DropRestore] = None):
    """
    The order cuts of one dropped batch, one `run_live_compute` per channel.
    `with_overall_level` adds each channel's Overall Level and Residual
    curves -- and then nothing comes from the cache (ADR §1.141 point 10,
    decided inside `run_live_compute`). `shared_scratch` is the workspace's
    TrackingPlan bag (`FileTracking`).
    """
    return _run_live_drops(prepared, finder, config, KIND_ORDER_CUT, shared_scratch,
                           progress_fn, with_overall_level=with_overall_level, restore=restore)


def run_overall_level_drops(prepared, finder, config, shared_scratch=None,
                            progress_fn=None, *, restore: Optional[DropRestore] = None):
    """The Overall Level of one dropped batch, one `run_live_compute` per channel."""
    return _run_live_drops(prepared, finder, config, KIND_OVERALL_LEVEL, shared_scratch,
                           progress_fn, restore=restore)


def _run_live_drops(prepared, finder, config, block_kind, shared_scratch,
                    progress_fn, with_overall_level=False, restore: Optional[DropRestore] = None):
    """
    `(rendered, log_lines)`: a `(desc, channel_name, LiveResult)` row per
    channel that landed, a log line per one that failed -- a failing channel
    does not take its siblings down. `finder` is a
    `ProjectSession.cache_finder` callable, None to skip the cache; `restore`
    is what restored channels read first (their Tab cache files).
    """
    paths = [row[2].file_path for row in prepared]
    tracking = FileTracking(paths, shared_scratch)
    landed, log_lines = {}, []
    for position, index in enumerate(order_by_file(paths)):
        desc, ch_name, mock_run, mock_meta, tacho_meta = prepared[index]
        # Channels finished so far; the last is counted when the task returns.
        if progress_fn is not None and position:
            progress_fn(position, len(prepared))
        result = tracking.run(LiveRequest(
            run_index=mock_run, channel_meta=mock_meta, block_kind=block_kind, config=config,
            with_overall_level=with_overall_level, tacho_meta=tacho_meta,
            **_restore_fields(restore, desc, ch_name),
        ), finder)
        log_lines.extend(result.notices)
        if isinstance(result, LiveFailure):
            log_lines.append(f"ERROR: Dropped channel processing failed for {ch_name}: {result.message}")
            continue
        landed[index] = (desc, ch_name, result)
    return [landed[index] for index in sorted(landed)], log_lines


def run_spectrogram_drops(prepared, finder, config, shared_scratch=None,
                          progress_fn=None, *, restore: Optional[DropRestore] = None):
    """
    The spectrogram of each channel of one drop, read and computed in this one
    task (#1063): one `run_live_compute` per channel. A row is `(desc,
    channel_name, run_index, channel_meta, tacho_meta, tacho_block)`.

    A channel tracked against its file's own tacho goes as on every tracked
    lane: `shared_scratch` is the workspace's TrackingPlan bag
    (`FileTracking`), and the result-set cache is asked (`finder`). One
    the user dropped a tacho onto (`TACHO_KEY`) is tracked against that one --
    `tacho_meta` names it, `tacho_block` is it as the tab already read it, None
    to read it -- and never asks the cache, whose waterfall was tracked
    against the tacho its batch chose (dock-tasks §1.167). In Time mode no tacho is
    read at all.
    """
    paths = [row[2].file_path for row in prepared]
    tracking = FileTracking([row[2].file_path for row in prepared if not row[0].get(TACHO_KEY)],
                            shared_scratch)
    landed, log_lines = {}, []
    for position, index in enumerate(order_by_file(paths)):
        desc, ch_name, run_index, channel_meta, tacho_meta, tacho_block = prepared[index]
        # Channels finished so far; the last is counted when the task returns.
        if progress_fn is not None and position:
            progress_fn(position, len(prepared))
        request = LiveRequest(
            run_index=run_index, channel_meta=channel_meta, block_kind=KIND_SPECTROGRAM, config=config,
            tacho_meta=tacho_meta, **_restore_fields(restore, desc, ch_name))
        if desc.get(TACHO_KEY):
            result = run_live_compute(dataclasses.replace(request, tacho_block=tacho_block), None, shared_scratch)
        else:
            result = tracking.run(request, finder)
        log_lines.extend(result.notices)
        if isinstance(result, LiveFailure):
            log_lines.append(f"ERROR: Dropped channel processing failed for {ch_name}: {result.message}")
            continue
        landed[index] = (desc, ch_name, result)
    return [landed[index] for index in sorted(landed)], log_lines
