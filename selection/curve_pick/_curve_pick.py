"""The curve pick over curves described by their channel identity, block kind and order."""

from dataclasses import dataclass
from typing import Mapping, Optional, Sequence, Tuple, Union

from core.block_kinds import KIND_ORDER_CUT, KIND_ORDER_RESIDUAL, KIND_OVERALL_LEVEL
from core.models import ChannelIdentity
from selection.channel_identity import split_channel_base_and_direction
from selection.parameter_sets import orders_equal

# What names a channel's Overall Level in a pick, beside its orders.
OVERALL_LEVEL_PICK = "overall_level"
# The curves an order-tracking run gives a channel: a pick names which of them stay.
_PICKED_KINDS = frozenset({KIND_ORDER_CUT, KIND_OVERALL_LEVEL, KIND_ORDER_RESIDUAL})

# An order, or OVERALL_LEVEL_PICK.
PickEntry = Union[float, str]
# Channel name -> the curves of it to take.
CurvePickRequest = Mapping[str, Sequence[PickEntry]]


@dataclass(frozen=True)
class PickableCurve:
    """One curve as the pick sees it: its channel's identity, its block kind, its order (None for none)."""

    channel: ChannelIdentity
    kind: Optional[str]
    order: Optional[float] = None


@dataclass(frozen=True)
class CurvePick:
    """
    What a pick kept: the indices of the curves kept, in their order; the
    channels it names that no curve has, and per channel each order (or
    OVERALL_LEVEL_PICK) it names that the channel's curves do not hold --
    each channel as the request names it.
    """

    kept: Tuple[int, ...]
    missing_channels: Tuple[str, ...]
    missing_curves: Tuple[Tuple[str, PickEntry], ...]


def resolve_curve_pick(curves: Sequence[PickableCurve], request: CurvePickRequest) -> CurvePick:
    """
    The curves of the channels `request` names; of an order-tracking run's
    curves only the order cuts of the orders it lists and the Overall Level
    when it lists OVERALL_LEVEL_PICK -- never a Residual. A channel's other
    curves (a spectrum, a spectrogram) stay whole: the pick chooses orders.
    A channel `request` does not name keeps nothing. Channels are compared
    by identity, as the Channel facet compares them: a reader's prefix does
    not tell two apart.
    """
    entries_of = {split_channel_base_and_direction(channel): entries for channel, entries in request.items()}
    kept = [index for index, curve in enumerate(curves)
            if curve.channel in entries_of and _is_picked(curve, entries_of[curve.channel])]
    held = {curve.channel for curve in curves}
    missing_channels, missing_curves = [], []
    for channel, entries in request.items():
        identity = split_channel_base_and_direction(channel)
        if identity not in held:
            missing_channels.append(channel)
            continue
        missing_curves += [(channel, entry) for entry in entries
                           if not any(curve.channel == identity and _entry_names_curve(entry, curve)
                                      for curve in curves)]
    return CurvePick(tuple(kept), tuple(missing_channels), tuple(missing_curves))


def _is_picked(curve: PickableCurve, entries: Sequence[PickEntry]) -> bool:
    if curve.kind not in _PICKED_KINDS:
        return True
    return any(_entry_names_curve(entry, curve) for entry in entries)


def _entry_names_curve(entry: PickEntry, curve: PickableCurve) -> bool:
    """Whether the pick's `entry` names `curve`."""
    if entry == OVERALL_LEVEL_PICK:
        return curve.kind == KIND_OVERALL_LEVEL
    return (curve.kind == KIND_ORDER_CUT and curve.order is not None
            and not isinstance(entry, str) and orders_equal(curve.order, entry))
