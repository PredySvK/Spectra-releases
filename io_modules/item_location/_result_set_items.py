# =====================================================================
# FILE: io_modules/item_location/_result_set_items.py
# =====================================================================
"""
The disk-bound half of Load Result Sets
(orchestration.result_sets.run_result_set_load): given a plan of which result
sets, sources and channels to read (all resolved from the in-memory project on
the GUI thread), open each one and pull the matching items, every channel
through the one read of an item (`ItemReader`, results §1.379).

Every kind is read, at the depth a graph holds it: a curve with its values,
a spectrogram -- two axes, megabytes of values -- as a reference, its header
and the Item location its values are read from when it is shown. Which kinds
a graph takes is the caller's plan (plan_result_set_load). The values are the
stored, canonical ones; what a graph shows of them is the one shown-values
chain's (display-settings §1.365), never decided here.

Runs whole on a background worker -- a comparison spanning many result sets on
a slow network share used to walk this loop synchronously on the GUI thread
and freeze the window. Emits nothing and logs nothing: warnings come back in
the return value for the caller to log on the GUI thread.
"""
import dataclasses
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from core.block_kinds import KIND_ORDER_CUT, PARAM_ORDER, is_map_kind
from core.data_block import BlockHeader, NVHDataBlock
from core.item_location import ResultSetShard
from io_modules.item_location._item_reader import ItemReader
from io_modules.result_cache import ReadPlanItem
from selection.source_facets import order_matches


@dataclasses.dataclass(frozen=True)
class ResultSetItem:
    """
    One item a Result set holds: a block of one channel of one measurement.

    `block` is the stored block -- with values for a curve, only its header
    (`BlockHeader`) for a spectrogram -- and `location` where it is read
    again. `result_set_id` is the plan's, passed through untouched, so a graph
    can tell which set holds the item and unload it later (§1.31).
    `source_id` names its measurement as the project does, `file_name` that
    measurement's file, `label` the channel as the project records it (the
    name the shard files it under can differ: "Mic #1" when two of a file's
    channels share a name) and `channel_type` the channel's type.
    `source_path` is the measurement's path where it sits now -- the run
    landing the set fills it in (orchestration.result_sets.resolve_stored_item);
    the block keeps the origin it was stored with (results §1.379, #1193).
    """
    block: Union[NVHDataBlock, BlockHeader]
    location: ResultSetShard
    result_set_id: str
    source_id: str
    file_name: str
    label: str
    channel_type: str
    source_path: Optional[str] = None

    @property
    def kind(self) -> str:
        return self.block.kind

    @property
    def name(self) -> str:
        """The stored block's own name ("1D Spectrum(Ch1_X)", "Order 2 [Ch1_X]")
        -- the identity a live compute gives its result -- else the channel's."""
        return self.block.name or self.label

    @property
    def channel_name(self) -> str:
        """The channel's real name, as the block keeps it."""
        return self.block.source.channel_name or self.label

    @property
    def channel_index(self) -> int:
        return self.block.source.channel_index

    @property
    def is_spectrogram(self) -> bool:
        """Two axes: held as a reference, its values read only when it is shown."""
        return is_map_kind(self.kind)

    @property
    def meta(self) -> Dict[str, Any]:
        """
        What the item says of its measurement and channel on a graph: the
        file's name, the channel's type and index, and `source_path` -- what
        lets the Trace filter, adoption and the Evaluation table find its
        measurement (identity_for_item). Not `file_path`, which the drop
        de-duplication reads as "this channel is already plotted".
        """
        return {"file_name": self.file_name, "channel_type": self.channel_type,
                "channel_index": self.channel_index, "source_path": self.source_path}


def read_result_set_items(
    read_plan: Sequence[ReadPlanItem], order_selection: Optional[List[float]] = None
) -> Tuple[List[ResultSetItem], int, List[str]]:
    """
    Returns (items, matched_channel_count, warnings): every item the plan's
    channels lead to, in plan order -- a curve with its values, a
    spectrogram as a reference (see the module).

    `order_selection` narrows order-cut sets to the chosen orders; it does not
    apply to other kinds, which have no order to select.
    """
    items: List[ResultSetItem] = []
    warnings: List[str] = []
    matched_channel_count = 0

    with ItemReader() as reader:
        for planned in read_plan:
            try:
                matched_channel_count += _read_set(reader, planned, order_selection, items, warnings)
            except OSError as error:
                warnings.append(
                    f"Apply skipped '{planned.label}' -- its result-cache file could not be read: {error}")

    return items, matched_channel_count, warnings


def _read_set(reader: ItemReader, planned: ReadPlanItem, order_selection: Optional[List[float]],
              items: List[ResultSetItem], warnings: List[str]) -> int:
    """Appends one Result set's items and warnings; how many of its channels matched."""
    kind = reader.result_set(planned.file_path).kind
    # A curve is read whole; a spectrogram's values only when it is shown (results §1.379 b.1).
    with_values = not is_map_kind(kind)
    matched_channel_count = 0

    for source in planned.sources:
        source_id = source.source_id
        present = set(reader.channel_names(planned.file_path, source_id))
        file_display_name = os.path.basename(source.relpath)
        claimed = set()

        for channel in source.channels:
            label, filed = channel.label, channel.filed
            # No current source: a loaded item keeps the origin it was
            # stored with; its measurement's current path is `source_path`.
            location = ResultSetShard(planned.file_path, source_id, filed)
            try:
                found = reader.read(location, with_values)
            except KeyError:
                # The manifest lists this channel but its shard or
                # group is gone (a deleted or damaged .h5 file).
                # Skip, do not crash Apply.
                claimed.update(name for name in filed.filed_names if name in present)
                warnings.append(
                    f"Apply skipped '{file_display_name}' · {label} -- "
                    "unreadable in this result-cache file."
                )
                continue
            if found is None:
                continue
            claimed.add(found.filed_name)

            for block in found.blocks:
                if kind == KIND_ORDER_CUT and order_selection is not None:
                    order = block.provenance.params.get(PARAM_ORDER)
                    if order is None or not order_matches(order, order_selection):
                        continue
                items.append(ResultSetItem(
                    block=block, location=location, result_set_id=planned.result_set_id,
                    source_id=source_id, file_name=file_display_name, label=label,
                    channel_type=channel.channel_type))
            matched_channel_count += 1

        unclaimed = sorted(present - claimed)
        if unclaimed:
            # Curves the set holds that no channel of the project
            # leads to -- say so rather than drop them unseen (#1085).
            warnings.append(
                f"WARNING: Load Result Sets left {len(unclaimed)} stored channel(s) of "
                f"'{file_display_name}' in '{planned.label}' unread -- no channel of the "
                f"project matches them: {', '.join(unclaimed)}."
            )
    return matched_channel_count
