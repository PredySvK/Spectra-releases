"""A graph's channels' saved identity, and the drop that restores each."""

from __future__ import annotations

from typing import Iterable, List, Mapping, Optional

from core.channel_drop import (
    PENS_KEY, PLACE_KEY, RECIPE_KEY, TAB_CACHE_KEY, TACHO_KEY, build_drop_descriptor, build_tacho_address,
)
from core.models import MeasurementRunIndex
from io_modules.measurement_files import canonical_path
from selection.channel_identity import ChannelKey, resolve_channel_at_index
from session.data_pool import build_source_lookup
from session.open_tabs import RestoredChannel, TraceSpec
from session.source_location import SourceLocation
from view_models.plot import GraphCurves, GraphSpectrogram


def _pool_channel_name(run: Optional[MeasurementRunIndex], channel_index: int) -> Optional[str]:
    # The key `resolve_trace` looks the channel up by on reopen.
    channel = resolve_channel_at_index(run.available_channels, channel_index) if run else None
    return channel[0] if channel else None


def _pool_tacho_name(run: Optional[MeasurementRunIndex], tacho: Optional[Mapping]) -> Optional[str]:
    """The tacho the user dropped onto a channel (its ``TACHO_KEY`` address),
    named as the channel is; None for the file's own."""
    if not tacho:
        return None
    name = _pool_channel_name(run, tacho.get("channel_index", 0))
    return name if name is not None else str(tacho.get("channel_name", ""))


def build_channel_trace_specs(holder: GraphCurves | GraphSpectrogram,
                              loaded_runs: Iterable[MeasurementRunIndex],
                              location: SourceLocation,
                              tab_cache_files: Optional[Mapping[ChannelKey, str]] = None,
                              ) -> List[TraceSpec]:
    """The ``TraceSpec`` of every channel a graph holds (``channel_records``),
    in legend order (#1062) -- a graph's curves and a spectrogram alike (#1063).

    Each names its file by the file's ``SourceEntry`` id, which ``location``
    turns back into the file's path on reopen wherever the project's folder
    now sits (S14-1); a channel of a file the project holds no entry for is
    not saved. Named by the channel the Data Pool holds at that file and channel index,
    so the saved name is one ``resolve_trace`` finds again; a file no longer
    in the pool keeps the channel's own name. Each carries the recipe of its
    channel's first curve, which its drop computes with on reopen, its Tab
    cache file from ``tab_cache_files`` (keyed by ``build_channel_key`` of the
    channel's file and channel index), which the drop reads first (ADR
    §1.178), the pens of its curves and the tacho the user dropped onto it.
    """
    source_lookup = build_source_lookup(list(loaded_runs))
    names = tab_cache_files or {}
    specs = []
    for record in holder.channel_records():
        entry = location.entry_for_path(record.file_path)
        if entry is None:
            continue
        run = source_lookup.get(canonical_path(record.file_path))
        name = _pool_channel_name(run, record.channel_index)
        specs.append(TraceSpec(
            source_id=entry.id,
            channel_name=name if name is not None else record.channel_name,
            compute_spec=record.compute_spec,
            tab_cache_file=names.get(record.key),
            pens=record.pens,
            tacho_channel=_pool_tacho_name(run, record.tacho),
        ))
    return specs


def build_channel_drop_descriptor(channel: RestoredChannel) -> dict:
    """The drop descriptor a reopened tab's channel is dropped with: its channel,
    its saved place and pens (#1062) and, when the project saved them, its own
    recipe (#726), Tab cache file (#729, ADR §1.178) and the tacho the user
    dropped onto it (#1063)."""
    descriptor = build_drop_descriptor(channel.run_index, channel.channel_meta)
    descriptor[PLACE_KEY] = channel.place
    if channel.pens is not None:
        descriptor[PENS_KEY] = [dict(pen) for pen in channel.pens]
    if channel.compute_spec:
        descriptor[RECIPE_KEY] = channel.compute_spec
    if channel.tab_cache_file:
        descriptor[TAB_CACHE_KEY] = channel.tab_cache_file
    if channel.tacho_meta is not None:
        descriptor[TACHO_KEY] = build_tacho_address(channel.tacho_meta)
    return descriptor
