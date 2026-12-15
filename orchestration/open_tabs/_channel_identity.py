"""A graph's channels' saved identity, and the drop that restores each."""

from __future__ import annotations

from typing import Collection, Iterable, List, Mapping, Optional, Tuple

from core.channel_drop import (
    PENS_KEY, PLACE_KEY, RECIPE_KEY, SHOWN_KEY, TAB_CACHE_KEY, TACHO_KEY, build_drop_descriptor,
    build_tacho_address,
)
from core.models import MeasurementRunIndex
from io_modules.measurement_files import canonical_path
from selection.channel_identity import ChannelKey, resolve_channel_at_index
from session.trace_resolution import build_source_lookup
from session.open_tabs import (
    GraphRecipe, RecipeChannel, RecipeChannelKey, RestoredChannel, TraceSpec, resolve_saved_channel,
)
from session.source_location import SourceLocation
from orchestration.tab_channels import TabChannels
from view_models.plot import GraphContent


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


def build_channel_trace_specs(holder: GraphRecipe | TabChannels | GraphContent,
                              loaded_runs: Iterable[MeasurementRunIndex],
                              location: SourceLocation,
                              tab_cache_files: Optional[Mapping[ChannelKey, str]] = None,
                              ) -> List[TraceSpec]:
    """The ``TraceSpec`` of every channel a graph holds (``channel_records``) --
    its Graph recipe's, for a Save --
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
    §1.178), the pens of its curves, the tacho the user dropped onto it and
    whether its spectrogram is the one shown (dock §1.380 b.2). A channel the
    Data Pool held no channel for on reopen (``RecipeChannel.saved``) is
    written back as it was saved (dock §1.413 b.4).
    """
    source_lookup = build_source_lookup(list(loaded_runs))
    names = tab_cache_files or {}
    specs = []
    for record in holder.channel_records():
        saved = getattr(record, "saved", None)
        if saved is not None:
            # Missing since the reopen: written back as it came (dock §1.413 b.4).
            specs.append(saved)
            continue
        entry = location.entry_for_path(record.file_path)
        if entry is None:
            continue
        run = source_lookup.get(canonical_path(record.file_path))
        name = _pool_channel_name(run, record.channel_index)
        specs.append(TraceSpec(
            source_id=entry.id,
            channel_name=name if name is not None else record.channel_name,
            compute_spec=record.compute_spec,
            tab_cache_file=names.get(record.address),
            pens=record.pens,
            tacho_channel=_pool_tacho_name(run, record.tacho),
            shown=record.shown,
        ))
    return specs


def build_channel_drop_descriptor(channel: RestoredChannel) -> dict:
    """The drop descriptor a reopened tab's channel is dropped with: its channel,
    its saved place and pens (#1062) and, when the project saved them, its own
    recipe (#726), Tab cache file (#729, ADR §1.178), the tacho the user
    dropped onto it (#1063) and whether the tab was saved showing its
    spectrogram (dock §1.380 b.2)."""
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
    if channel.shown is not None:
        descriptor[SHOWN_KEY] = channel.shown
    return descriptor


def _returned_channel(channel: RecipeChannel, place: int, source_lookup: Mapping[str, MeasurementRunIndex],
                      location: SourceLocation, returned: Collection[str],
                      shown: Optional[bool]) -> Optional[RestoredChannel]:
    """``channel`` resolved against the Data Pool now, when its file is among
    ``returned``; None otherwise. A channel missing since reopen resolves as
    a reopen resolves it (``resolve_saved_channel``); one that had an address
    by its file and channel index. ``shown`` as `RestoredChannel` reads it."""
    saved = channel.saved
    if saved is not None:
        path = location.path_for_entry(saved.source_id) or ""
        if not path or canonical_path(path) not in returned:
            return None
        resolved = resolve_saved_channel(saved, place, source_lookup, location, shown)
        return resolved if isinstance(resolved, RestoredChannel) else None
    if not channel.file_path or canonical_path(channel.file_path) not in returned:
        return None
    run = source_lookup.get(canonical_path(channel.file_path))
    found = resolve_channel_at_index(run.available_channels, channel.channel_index) if run else None
    if run is None or found is None:
        return None
    tacho_at = (resolve_channel_at_index(run.available_channels, channel.tacho.get("channel_index", -1))
                if channel.tacho else None)
    return RestoredChannel(run, found[1], place, channel.compute_spec, channel.tab_cache_file,
                           tuple(channel.pens) if channel.pens is not None else None,
                           tacho_at[1] if tacho_at else None, shown)


def build_returned_channel_drops(recipe: GraphRecipe, accounted: Iterable[ChannelKey],
                                 loaded_runs: Iterable[MeasurementRunIndex], location: SourceLocation,
                                 returned_paths: Iterable[str]) -> List[Tuple[RecipeChannelKey, dict]]:
    """The missing channels of ``recipe`` -- neither landed nor computing
    (``accounted``) -- whose file came back (``returned_paths``: Locate, a
    scan, a Missing measurement found on disk again) and the Data Pool holds
    now: each one's key in the recipe and the drop that computes it again at
    its place, with its recipe, Tab cache file and pens (dock §1.413 b.4)."""
    returned = {canonical_path(path) for path in returned_paths if path}
    if not returned:
        return []
    missing = recipe.missing_channels(accounted)
    if not missing:
        return []
    source_lookup = build_source_lookup(list(loaded_runs))
    places = {channel.key: place for place, channel in enumerate(recipe.channels)}
    # As a reopen does: a tab that shows a spectrogram says so of each channel (dock §1.380 b.2).
    any_shown = any(channel.shown for channel in recipe.channels)
    drops = []
    for channel in missing:
        restored = _returned_channel(channel, places[channel.key], source_lookup, location, returned,
                                     channel.shown if any_shown else None)
        if restored is not None:
            drops.append((channel.key, build_channel_drop_descriptor(restored)))
    return drops
