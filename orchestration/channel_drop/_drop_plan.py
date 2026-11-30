"""The Qt-free decisions of a channel drop, as one plain function."""

import dataclasses
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping

from view_models.analysis_kinds import ANALYSIS_ORDERS

from orchestration.channel_drop._routing import (
    DropFacts,
    DropRouting,
    classify_drop_descriptors,
    drop_key,
    drop_keys,
    filter_duplicate_descriptors,
    is_imported_descriptor,
)


# The key the plan marks a recompute's descriptor with: the run lands it in
# place of the channel's curves, a companion of the same channel it does not.
RECOMPUTE_KEY = "recompute"


def is_recompute(descriptor: Mapping) -> bool:
    """Whether the plan marked ``descriptor`` a recompute of a channel the graph holds."""
    return bool(descriptor.get(RECOMPUTE_KEY))


@dataclass(frozen=True)
class OrderGroup:
    """Order descriptors that extract the same orders, so one job serves them all."""

    orders: tuple
    descriptors: tuple[dict, ...]


@dataclass(frozen=True)
class ChannelDropPlan:
    """What a drop will do: the routing groups plus the order groups of
    ``routing.order`` and of ``routing.result_content``. ``recomputes`` are
    the ``drop_key``s of the channels the graph already holds: their newer
    compute replaces their curves rather than adding to them (#1058); each
    such descriptor says so under ``RECOMPUTE_KEY``."""

    routing: DropRouting
    order_groups: tuple[OrderGroup, ...] = ()
    result_content_groups: tuple[OrderGroup, ...] = ()
    recomputes: frozenset = frozenset()

    @property
    def count(self) -> int:
        return sum(len(group) for group in dataclasses.astuple(self.routing))

    @property
    def is_empty(self) -> bool:
        """True when every descriptor was a duplicate and nothing is left to do."""
        return self.routing == DropRouting()


def plan_channel_drop(
    descriptors: Iterable[Mapping],
    facts: DropFacts,
    plotted_keys: Iterable[tuple],
    pending_keys: Iterable[tuple],
    read_ribbon_orders: Callable[[], Iterable[float]],
    read_result_content_orders: Callable[[Mapping, bool], Iterable[float]],
) -> ChannelDropPlan:
    """Decide how a drop is served, without touching a dock, a disk or Qt.

    ``read_ribbon_orders()`` -- read only when needed -- fills ``orders_to_extract`` only into
    descriptors on an order dock that carry none of their own. On a dock holding
    result sets ``read_result_content_orders(descriptor, recompute)`` fills them instead:
    those channels take the result-content lane, and a descriptor with orders of
    its own (a companion) stays on the order lane. Either way the duplicate
    filter then works per order, so only the missing orders are computed.

    A channel the graph holds as the user's (``facts.held_channels``) and
    dropped without orders of its own is no duplicate: it is a recompute
    (``ChannelDropPlan.recomputes``) and keeps every order it asks for, once
    per drop. Only a newer compute of the same channel cancels the older one,
    so a recompute is not held back by one in flight either (#1058).
    """
    # (descriptor, recompute): a recompute is told apart before any orders are
    # filled in -- with them it could not be told from a companion any more.
    marked = [(desc, "orders_to_extract" not in desc and drop_key(desc) in facts.held_channels)
              for desc in descriptors]
    if facts.is_graph and facts.analysis_kind == ANALYSIS_ORDERS and not facts.is_result_content_dock:
        # Ordinary order drops and companions claim the same per-order identity.
        marked = [
            (desc if is_imported_descriptor(desc)
             else desc if "orders_to_extract" in desc
             else {**desc, "orders_to_extract": list(read_ribbon_orders())}, again)
            for desc, again in marked
        ]

    arriving_ids = {id(desc) for desc in
                    classify_drop_descriptors([desc for desc, _ in marked], facts).result_content}
    plotted_keys = set(plotted_keys)

    def _filtered(batch, pending):
        """New channels without what is plotted or pending; a recompute only
        without what the rest of the drop already asks for."""
        new = filter_duplicate_descriptors(
            [desc for desc, again in batch if not again], plotted_keys, pending, is_graph=facts.is_graph)
        asked = {key for desc in new for key in drop_keys(desc)}
        return new + [{**desc, RECOMPUTE_KEY: True} for desc in filter_duplicate_descriptors(
            [desc for desc, again in batch if again], (), asked, is_graph=facts.is_graph)]

    valid = _filtered([(desc, again) for desc, again in marked if id(desc) not in arriving_ids],
                      set(pending_keys))
    result_content = _filtered(
        [({**desc, "orders_to_extract": list(read_result_content_orders(desc, again))}, again)
         for desc, again in marked if id(desc) in arriving_ids],
        {*pending_keys, *(key for desc in valid for key in drop_keys(desc))})
    routing = dataclasses.replace(
        classify_drop_descriptors(valid, facts), result_content=tuple(result_content))
    recomputes = {drop_key(desc) for field in dataclasses.fields(routing)
                  for desc in getattr(routing, field.name) if desc.get(RECOMPUTE_KEY)}
    return ChannelDropPlan(routing, _by_orders(routing.order), _by_orders(routing.result_content),
                           recomputes=frozenset(recomputes))


def _by_orders(descriptors: Iterable[Mapping]) -> tuple[OrderGroup, ...]:
    groups: dict[tuple, list[dict]] = {}
    for desc in descriptors:
        groups.setdefault(tuple(desc["orders_to_extract"]), []).append(desc)
    return tuple(OrderGroup(orders, tuple(group)) for orders, group in groups.items())
