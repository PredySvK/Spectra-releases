"""
The `curves` argument of evaluate and export (spec #1206): which curves of the
sources to take, per channel which orders and its Overall Level. Both tools
narrow what their sources landed through `resolve_picked_items` (in
`run_picked_curves`), the one curve pick (`selection.curve_pick`) over each
item's one identity (`identity_for_item`), so a PNG and the table under it
hold the same curves; what the pick names and the sources do not hold is a
warning.
"""

import math
from typing import Any, FrozenSet, List, Mapping, NamedTuple, Optional, Sequence

from selection.channel_identity import format_channel_name, split_channel_base_and_direction
from selection.curve_pick import OVERALL_LEVEL_PICK, CurvePickRequest, PickableCurve, resolve_curve_pick
from view_models.agent_tools import CURVES_EXAMPLE
from view_models.plot import Trace
from view_models.trace_filter import ItemHeader, build_item_header, identity_for_item

from ._tool_call import build_invalid_argument

CURVES_ARGUMENT = "curves"
# How many of the channels the sources hold a warning names.
_MAX_CHANNELS_NAMED = 10


class PickedItems(NamedTuple):
    """Where in the items a pick was given the ones it kept are, in order, and what it named that they lack."""

    kept: List[int]
    warnings: List[str]


class PickedChannels(NamedTuple):
    """The channel labels a pick of channels kept, and what it named that they lack."""

    labels: FrozenSet[str]
    warnings: List[str]


def resolve_curves_argument(arguments: Mapping[str, Any], written: str, tool: str
                            ) -> Optional[CurvePickRequest]:
    """`curves` as channel -> orders and OVERALL_LEVEL_PICK, None when not given; or an invalid_argument."""
    value = arguments.get(CURVES_ARGUMENT)
    if value is None:
        return None
    for channel, entries in value.items():
        if not isinstance(entries, list) or not all(_is_valid_entry(entry) for entry in entries):
            raise build_invalid_argument(
                written,
                f"`{CURVES_ARGUMENT}` of '{channel}' must list orders (numbers above 0) "
                f"and \"{OVERALL_LEVEL_PICK}\".",
                f"Call {tool} again with e.g. {CURVES_ARGUMENT}={CURVES_EXAMPLE}.")
    return {channel: list(entries) for channel, entries in value.items()}


def resolve_picked_items(request: Optional[CurvePickRequest], items: Sequence[Any]) -> PickedItems:
    """
    The graph items -- traces and spectrograms -- `request` keeps, by their
    index in `items` (every one when None), and a warning for each channel,
    order or Overall Level it names that none of them holds.
    """
    if request is None:
        return PickedItems(list(range(len(items))), [])
    identities = [identity_for_item(resolve_item_header(item), {}) for item in items]
    picked = resolve_curve_pick([PickableCurve(identity.channel_identity, identity.result_kind, identity.order)
                                 for identity in identities], request)
    warnings = _build_missing_channel_warnings(picked.missing_channels, [item.channel_name for item in items])
    warnings += [f"Channel '{channel}' has no Overall Level." if entry == OVERALL_LEVEL_PICK
                 else f"Channel '{channel}' has no order cut of order {entry:g}."
                 for channel, entry in picked.missing_curves]
    return PickedItems(list(picked.kept), warnings)


def resolve_picked_channel_labels(request: CurvePickRequest, labels: Sequence[str]) -> PickedChannels:
    """
    The channel labels -- as a measurement names its channels -- of the
    channels `request` names, compared by identity as `resolve_picked_items`
    compares them, and a warning for each channel it names that none of
    `labels` is. Only channels are picked: the orders it lists are the caller's.
    """
    picked = resolve_curve_pick([PickableCurve(split_channel_base_and_direction(label), None) for label in labels],
                                {channel: [] for channel in request})
    return PickedChannels(frozenset(labels[index] for index in picked.kept),
                          _build_missing_channel_warnings(picked.missing_channels, labels))


def _build_missing_channel_warnings(missing: Sequence[str], labels: Sequence[str]) -> List[str]:
    """A warning for each channel of `missing`, naming the Channel names of `labels` the sources hold."""
    held = list(dict.fromkeys(format_channel_name(label) for label in labels))
    return [f"The sources hold no channel '{channel}'; they hold "
            f"{', '.join(held[:_MAX_CHANNELS_NAMED]) or 'none'}"
            f"{' and more' if len(held) > _MAX_CHANNELS_NAMED else ''}."
            for channel in missing]


def resolve_item_header(item: Any) -> Any:
    """A graph item as `identity_for_item` reads it: a trace as it is, a spectrogram by its header."""
    if isinstance(item, (Trace, ItemHeader)):
        return item
    return build_item_header(item.block, result_set_id=item.result_set_id, meta_ref=item.meta_ref,
                             channel_name=item.channel_name)


def _is_valid_entry(entry: Any) -> bool:
    if entry == OVERALL_LEVEL_PICK:
        return True
    return (isinstance(entry, (int, float)) and not isinstance(entry, bool)
            and math.isfinite(entry) and entry > 0)
