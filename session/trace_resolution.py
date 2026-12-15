# =====================================================================
# FILE: session/trace_resolution.py
# =====================================================================
"""
Trace resolution: turning a stored ``(source_id, channel_name)`` pair -- a
TraceSpec, a drop descriptor -- back into the live run and channel in the
Data Pool, or a ``DeadLink`` saying why it no longer resolves (#175).

Pure lookups over the runs handed in; nothing here reads the pool's state.
DataPool (session/data_pool.py) keeps the ``source_lookup`` it builds and
resolves its own channels through ``resolve_trace``.

What is here:

- `DeadLink`, `ResolvedTrace` -- the two outcomes.
- `build_source_lookup`, `resolve_trace` -- many traces against one lookup.
- `find_channel_by_name`, `find_dropped_channel` -- one channel of one run.
"""

from dataclasses import dataclass
from typing import Dict, Mapping, Optional, Sequence, Union

from core.models import ChannelMetadata, MeasurementRunIndex
from io_modules.measurement_files import canonical_path


@dataclass(frozen=True)
class DeadLink:
    """A ``(source_id, channel_name)`` pair that no longer resolves against the pool."""

    source_id: str
    channel_name: str
    reason: str  # "file_not_loaded" | "channel_not_found" | "file_unreadable"


@dataclass(frozen=True)
class ResolvedTrace:
    """A ``(source_id, channel_name)`` pair resolved to its live pool entries."""

    run_index: MeasurementRunIndex
    channel_meta: ChannelMetadata


def build_source_lookup(loaded_runs: Sequence[MeasurementRunIndex]) -> Dict[str, MeasurementRunIndex]:
    """
    ``canonical_path(run.file_path) -> run`` for every loaded run.

    Built once and passed to ``resolve_trace`` when resolving many traces (a
    whole ``TabSpec``, or a restore over several tabs) so the pool is not
    walked once per trace; keyed canonically because ``source_id`` is
    already a ``canonical_path`` (``TraceSpec`` docstring).
    """
    return {canonical_path(run.file_path): run for run in loaded_runs}


def resolve_trace(source_id: str, channel_name: str,
                  source_lookup: Mapping[str, MeasurementRunIndex]) -> Union[ResolvedTrace, DeadLink]:
    """
    Resolve one ``(source_id, channel_name)`` pair against an already-built
    ``source_lookup`` (``build_source_lookup``).

    Two ways to be dead: the file itself isn't in the pool right now (moved,
    removed, or the project just hasn't loaded its folder yet), or the file is
    there but this particular channel isn't (re-recorded with a different
    channel set). Both are reported distinctly so a restore log line can say
    which one happened.
    """
    run_index = source_lookup.get(source_id)
    if run_index is None:
        return DeadLink(source_id, channel_name, reason="file_not_loaded")

    channel_meta = find_channel_by_name(run_index, channel_name)
    if channel_meta is None:
        return DeadLink(source_id, channel_name, reason="channel_not_found")

    return ResolvedTrace(run_index, channel_meta)


def find_channel_by_name(run_index: MeasurementRunIndex, channel_name: str) -> Optional[ChannelMetadata]:
    """
    The channel of ``run_index`` called ``channel_name``, or None.

    A channel may be named by its plain name or by its reader label. A plain
    name resolves only when unambiguous; duplicates keep their exact label.
    """
    from selection.channel_identity import resolve_channel_label

    channels = run_index.available_channels
    label = resolve_channel_label(
        channel_name, ((key, meta.name) for key, meta in channels.items()),
    )
    return channels.get(label) if label is not None else None


def find_dropped_channel(run_index: MeasurementRunIndex, channel_name: str,
                         channel_index: int) -> Optional[ChannelMetadata]:
    """
    The channel a drop descriptor names: by name, as ``resolve_trace`` finds it.

    The index only breaks a tie between channels sharing the name, or stands
    in for a file whose channels carry no names -- it changes when the file is
    loaded again with another set of channels.
    """
    from selection.channel_identity import resolve_channel_at_index

    channel_meta = find_channel_by_name(run_index, channel_name)
    if channel_meta is not None:
        return channel_meta
    same_name = [meta for meta in run_index.available_channels.values() if meta.name == channel_name]
    if len(same_name) > 1:
        return next((meta for meta in same_name if meta.index == channel_index), None)
    if any(meta.name for meta in run_index.available_channels.values()):
        return None
    channel = resolve_channel_at_index(run_index.available_channels, channel_index)
    return None if channel is None else channel[1]
