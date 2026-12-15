# =====================================================================
# FILE: io_modules/result_cache/_cache_lookup.py
# =====================================================================
"""
Finds an already-computed result that satisfies a live request, so the
workspace does not recompute what a batch (or an earlier save) already wrote to
disk. Generic over block kinds since ADR §1.21 -- a spectrum or spectrogram is
looked up exactly the way an order cut is.

A cache hit requires:
  - a result set of the requested `kind` that references this file's source id
  - status "complete" -- a "partial" set is missing coverage for some
    channel/source it was asked to compute (see ProjectSession.commit_result_set),
    so it must never be handed back as if it satisfied the whole request
  - computed by the algorithm version this build has for that kind (see
    DSP_ALGORITHM_VERSIONS) -- a result set predating an algorithm change
    would otherwise look identical to a fresh one
  - the shape parameters matching exactly (cache_layout.shape_signature) --
    each kind's `cache_exempt_params` are excluded: a live view asking for
    order 2 should still hit a result set saved with orders "1, 2, 4.5"
  - the source file itself unchanged: matched by byte count only. Not mtime,
    since a redownloaded or copied-to-another-machine file keeps its byte
    count but not its timestamp; and not relpath either, because which
    SourceEntry this is was already decided by source id, and project_store's
    index pass deliberately follows a renamed file to the same entry -- so
    comparing names here threw away every cached result the moment a file was
    renamed, which is exactly what IndexReport promises does not happen
  - the file read the same way: the Import template it was read by, with a
    fingerprint of the copy, is the one assigned now (results §1.405). A
    tabular file read by an edited template gives other numbers from the same
    bytes. A measurement read without a template records none, so ASC/UNV
    are untouched; a set written before the fingerprint records none either,
    so a tabular file of such a set is a miss once and recomputes
  - the requested channel, and every requested block (e.g. every requested
    order), actually present in that file
  - when the caller knows which channel of the file it means (`channel_index`),
    the stored blocks came from that same channel: one file can hold
    Same-named channels (an ASC export with two "Mic" columns), filed as
    "Mic #0" / "Mic #1", and the name alone would hand one column's result
    back for the other -- _filed_channel.py owns that rule

Among several matching candidates, an "All channels" result set always wins
over a narrower one, even an older one -- it is the one meant to be the
project's standing cache, while a one-off single-channel save is more likely
a throwaway look. Recency only breaks ties within the same tier.

Candidates come from `cache_index` first, so a miss usually costs one small
JSON read rather than opening every candidate .h5; only a survivor is opened,
and then only that measurement's shard, at the header depth: a hit hands back
where the result lies (an Item location, core.item_location), and its values
are read once, by the one read of an item (io_modules.item_location).

Lives beside _cache_reader.py/_cache_writer.py rather than in gui/workspace/:
this is pure lookup logic over the project model plus an HDF5 read, with no
Qt and no AppContext, so it is unit-testable the same way as the rest of
result_cache/.
"""
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from core.block_kinds import KIND_ORDER_CUT
from core.dsp_configs import DSP_ALGORITHM_VERSIONS
from core.filed_channel import FiledChannel
from core.item_location import ResultSetShard
from core.project_model import NVHProject, ResultSetRef, SourceEntry
from io_modules.import_template import resolve_template_read_by
from io_modules.project_store import project_folder
from io_modules.result_cache import _cache_index as cache_index, _cache_layout as cache_layout
from selection.parameter_sets import shape_signature
from io_modules.result_cache._block_io import StoredBlock
from io_modules.result_cache._cache_reader import ResultCacheReader
from io_modules.result_cache._filed_channel import build_filed_channel, read_filed_blocks


@dataclass
class CachedResult:
    """
    What a hit returns: where the channel lies (`location`, no current
    source yet -- the caller knows the measurement), which of its stored
    blocks were asked for (`positions`, in the requested order), those
    blocks' headers (`blocks`, read without values) and which set they came
    from.
    """
    location: ResultSetShard
    positions: Tuple[int, ...]
    blocks: List[StoredBlock]
    result_set_label: str
    kind: str = ""


def shape_matches(kind: str, cached_params: Dict, live_params: Dict) -> bool:
    """Whether two params dicts describe the same computation for `kind`."""
    return (shape_signature(kind, cached_params)
            == shape_signature(kind, live_params))


def _version_matches(kind: str, cached_params: Dict) -> bool:
    # Each kind is checked against its own algorithm version: a bump to order
    # tracking's math must not invalidate every saved spectrum set, and vice
    # versa (audit 02 / 1.7). A set without the key is a miss.
    # Subscript, not .get: an unregistered kind is a programming error, not a
    # data one -- fail loudly rather than turn every set of that kind into a
    # silent permanent miss.
    expected = DSP_ALGORITHM_VERSIONS[kind]
    return cached_params.get("algorithm_version") == expected


def _ranked_candidates(project: NVHProject, project_path: str, kind: str,
                       source_entry: SourceEntry, channel: FiledChannel,
                       live_params: Dict, write_index: bool = True) -> List[ResultSetRef]:
    """Result sets that could hold this result, best first, without opening any."""
    entries = cache_index.entries_for(project, project_path, persist=write_index)
    allowed_ids = {
        entry.get("result_set_id")
        for entry in cache_index.candidates(entries, kind, source_entry.id, channel.filed_names)
        # A known byte count that disagrees is a certain miss; an entry that does
        # not record one passes and is checked after opening.
        if entry.get("source_size_bytes") in (None, source_entry.size_bytes)
    }

    candidates = [
        rs for rs in project.result_sets
        if rs.id in allowed_ids and rs.kind == kind and rs.status == "complete"
        and source_entry.id in rs.source_ids
        and shape_matches(kind, rs.params, live_params)
        and _version_matches(kind, rs.params)
    ]
    # Stable sort, so within each tier (all-channels vs. not) the previous
    # recency ordering is preserved -- only the tier itself takes priority.
    candidates.sort(key=lambda rs: rs.created_utc, reverse=True)
    candidates.sort(key=lambda rs: rs.all_channels, reverse=True)
    return candidates


def find_cached_result(
    project: NVHProject, project_path: Optional[str], source_entry: SourceEntry,
    channel_name: str, kind: str, live_params: Dict,
    wanted_block_params: Optional[List[Dict[str, Any]]] = None,
    write_index: bool = True, channel_index: Optional[int] = None,
) -> Optional[CachedResult]:
    """
    Returns the freshest matching result set's hit for one channel, or None.

    `wanted_block_params`, if given, additionally requires a stored block
    matching each entry (e.g. `[{"order": 1.0}, {"order": 2.0}]`) before a
    candidate counts as a match -- a result set that only covers some of the
    request is treated as a miss, not a partial hit, so the caller falls back to
    computing the whole request the ordinary way instead of stitching cached and
    fresh data together. The returned blocks are then in the requested order.

    `write_index=False` (a view-only session, or a worker thread -- ADR §1.54)
    forbids persisting a rebuilt cache/index.json into the project folder.

    `channel_index`, if given, is the live channel's index within its file
    (ChannelMetadata.index); a candidate whose stored blocks record a different
    one is a miss. With it, a channel the project knows has a same-named
    sibling is also found under its indexed Filed name ("Mic #1").
    """
    if not project_path:
        return None  # nothing can have been saved before the project had a file

    channel = build_filed_channel(channel_name, channel_index, source_entry.channels)
    for rs in _ranked_candidates(project, project_path, kind, source_entry,
                                 channel, live_params, write_index):
        path = os.path.join(project_folder(project_path), rs.file)
        if not os.path.exists(path):
            continue
        try:
            with ResultCacheReader(path) as reader:
                # The candidate was picked by matching the ResultSetRef in the
                # project model; verify the file it points at still carries that
                # identity. _commit_overwrite swaps folders before saving the
                # project, so a failed save leaves cache/X holding freshly
                # recomputed numbers while the model reverted its params_hash --
                # without this check the stale request would open that file and
                # get the wrong curve back under the old identity. Empty on
                # either side is tolerated (a set predating the attribute).
                if (rs.params_hash and reader.params_hash
                        and reader.params_hash != rs.params_hash):
                    continue
                source_info = next(\
                    (s for s in reader.list_sources() if s.source_id == source_entry.id), None
                )
                if source_info is None:
                    continue
                if source_info.size_bytes != source_entry.size_bytes:
                    continue  # source file changed since this result set was written
                if source_info.read_by != resolve_template_read_by(source_entry.import_template):
                    continue  # read by another Import template, or another version of it
                found = read_filed_blocks(reader, source_entry.id,
                                          source_info.channel_names, channel, with_values=False)
                if found is None:
                    continue  # not stored, or a same-named channel's, not this one
                positions = _select_positions(found[1], wanted_block_params)
                if positions is None:
                    continue
                return CachedResult(
                    location=ResultSetShard(path, source_entry.id, channel),
                    positions=positions, blocks=[found[1][i] for i in positions],
                    result_set_label=rs.label, kind=kind)
        except (OSError, KeyError):
            # KeyError covers a shard or channel the manifest lists but the
            # folder no longer holds -- a miss as a candidate rather than a
            # crash in the caller that was hoping for a fast cache hit.
            continue

    return None


def _select_positions(blocks: List[StoredBlock],
                      wanted: Optional[List[Dict[str, Any]]]) -> Optional[Tuple[int, ...]]:
    """Where the requested blocks are, in the requested order, or None if any is missing."""
    if wanted is None:
        return tuple(range(len(blocks)))

    selected = []
    for request in wanted:
        match = next(
            (i for i, b in enumerate(blocks) if cache_layout.block_params_match(request, b.params)),
            None,
        )
        if match is None:
            return None
        selected.append(match)
    return tuple(selected)


def find_duplicate_result_set(
    project: NVHProject, params: Dict, kind: str = KIND_ORDER_CUT,
) -> Optional[ResultSetRef]:
    """
    Finds an existing result set computed with exactly these parameters
    (full params hash, including the kind's exempt params -- not just the shape
    signature), so a batch can offer to overwrite it instead of writing a
    second file that differs only by an auto-incremented label.

    Channel selection is deliberately not considered: two batches with the
    same settings are a duplicate in spirit even if one covers more channels
    than the other -- it is up to the user to decide, via the resulting
    dialog, whether overwriting (and so replacing that file's channel
    coverage with the new batch's) is what they want.

    Returns the newest match, or None if this exact combination has never
    been saved before.
    """
    target_hash = cache_layout.params_hash(params)
    candidates = [
        rs for rs in project.result_sets
        if rs.kind == kind and rs.params_hash == target_hash
    ]
    candidates.sort(key=lambda rs: rs.created_utc, reverse=True)
    return candidates[0] if candidates else None
