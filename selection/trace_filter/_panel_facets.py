# =====================================================================
# FILE: selection/trace_filter/_panel_facets.py
# =====================================================================
"""
One resolver, one flat result: what the Filter panel should draw for the
active profile.

Resolves a card's Facet universe (filter-card §1.371) and the card to a flat
ResolvedFacets, and resolves that against the active FilterSelection into a
single PanelRender.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from core.filter_card_config import (
    COLUMN_ANALYSIS_TYPE, COLUMN_CHANNEL, COLUMN_ORDER, COLUMN_PARAMETER_SET,
    FilterCardConfig,
)
from core.models import ChannelIdentity
from core.project_model import FilterSelection
from selection.parameter_sets import Signature
from selection.source_facets import categorical_schema_fields, ranged_schema_fields
from ._facet_universe import FacetUniverse
from ._filter_card import (
    card_identity_facet_keys, card_metadata_keys, card_offers_channel,
)
from ._curve_value import IDENTITY_FACET_ATTR
from ._trace_filter import (
    OfferedFacets, TraceIdentity, facet_value_availability,
    offering_from_facets, resolve_default_checks, resolve_drawn_checks,
    selection_from_defaulted,
)

@dataclass(frozen=True)
class ResolvedFacets:
    """
    Everything `FilterPanel.populate_facets` needs, flat and named -- no
    positional 11-tuple, no scope branch left for the caller to get wrong.

    `parameter_sets` stays its own field rather than an entry in a generic
    `{column_key: values}` dict: it carries its own "(Empty)" bucket flag
    (`parameter_set_has_empty`) and the panel renders it with per-row
    tooltips, so it is not just a list of checks (§1.56).
    """
    metadata: Dict[str, List[str]]
    channel: List[Any]
    orders: List[float]
    result_kinds: List[str]
    parameter_sets: List[Any]
    ranges: Dict[str, Tuple[Any, Any]]
    identity: Dict[str, List[str]]
    schema: Dict[str, dict]
    card: Optional[FilterCardConfig]
    # Whether an open trace has a parameter signature that resolves to none of
    # `parameter_sets`: the Parameter Set family's "(Empty)" bucket
    # flag. The object list cannot carry the sentinel row in band the way
    # `orders` / `result_kinds` can, so it rides here.
    parameter_set_has_empty: bool = False
    # The drawn traces this card gates, for the "grey out a dead checkbox"
    # computation (facet_value_availability, #117): the focused dock's own for
    # Local, every open dock's for Global. A Global card offers more than these
    # carry (whole Data Pool, Result Pool); facet_value_availability never
    # greys a value no identity carries. None only for a hand-built
    # ResolvedFacets (tests) -- no greying then.
    identities: Optional[List[TraceIdentity]] = None

    def _available_columns(self) -> Dict[str, bool]:
        """
        The card's column keys that have at least one value to offer this round.

        One test for every facet family: the card carries the key
        and the facet has >= 1 value. The old per-family thresholds (Parameter
        Set at 2, Order at 1) are gone. `card is None` (tests only) -> {}.
        """
        if self.card is None:
            return {}
        # Facets sourced from the traces / pool computation rather than from the
        # identity / metadata / ranges dicts.
        trace_sourced = {
            COLUMN_PARAMETER_SET: self.parameter_sets,
            COLUMN_ANALYSIS_TYPE: self.result_kinds,
            COLUMN_CHANNEL: self.channel,
            COLUMN_ORDER: self.orders,
        }
        available: Dict[str, bool] = {}
        for column in self.card.ordered_columns:
            key = column.key
            if key in trace_sourced:
                has_values = bool(trace_sourced[key])
            elif key in self.identity:
                has_values = bool(self.identity[key])
            elif key in self.metadata:
                has_values = bool(self.metadata[key])
            elif key in self.ranges:
                has_values = bool(self.ranges[key])
            else:
                has_values = False
            if has_values:
                available[key] = True
        return available

    def ordered_columns(self) -> List[str]:
        """
        Which facets to draw and in what order: the card's own columns, in card
        order, filtered to the ones with at least one value this round (ADR
        §1.56). No fixed tail -- the card is the only column source. `card=None`
        (tests only) -> [].

        `populate_facets` takes a `ResolvedFacets` and calls this directly.
        """
        if self.card is None:
            return []
        available = self._available_columns()
        return [column.key for column in self.card.ordered_columns
                if column.key in available]

    def drawn(self) -> "ResolvedFacets":
        """
        These facets narrowed to the columns `ordered_columns` draws this round
        -- the only ones that may gate a curve: a column off the
        card, or on it with no value this round, offers nothing. `card=None`
        (tests only) -> unchanged.
        """
        if self.card is None:
            return self
        drawn = set(self.ordered_columns())

        def keep(values: List[Any], column_key: str) -> List[Any]:
            return values if column_key in drawn else []

        return replace(
            self,
            channel=keep(self.channel, COLUMN_CHANNEL),
            orders=keep(self.orders, COLUMN_ORDER),
            result_kinds=keep(self.result_kinds, COLUMN_ANALYSIS_TYPE),
            parameter_sets=keep(self.parameter_sets, COLUMN_PARAMETER_SET),
            parameter_set_has_empty=(self.parameter_set_has_empty
                                     and COLUMN_PARAMETER_SET in drawn),
            identity={k: v for k, v in (self.identity or {}).items() if k in drawn},
            metadata={k: v for k, v in (self.metadata or {}).items() if k in drawn},
            ranges={k: v for k, v in (self.ranges or {}).items() if k in drawn},
        )


def resolve_panel_facets(universe: FacetUniverse, card: FilterCardConfig) -> ResolvedFacets:
    """
    The single path from a card's Facet universe to a `ResolvedFacets` (§1.38,
    filter-card §1.371): the offer view of `universe`, narrowed to the card's
    own metadata, Identity and Channel columns. The Local/Global split is the
    universe's; nothing here branches on the scope.

    `card` is already resolved by the caller (a Local card needs the focused
    dock's block kinds, which need the session -- that stays in `gui/handlers`
    glue, §1.38 "Zamietnuté: FilterPanel volá resolver sám").
    """
    def offered(keys: Iterable[str]) -> Dict[str, Any]:
        offers = {key: universe.offer(key) for key in keys}
        return {key: offer for key, offer in offers.items() if offer}

    metadata_keys = card_metadata_keys(card)
    return ResolvedFacets(
        metadata=offered(key for key in categorical_schema_fields(universe.schema)
                         if key in metadata_keys),
        channel=universe.offer(COLUMN_CHANNEL) if card_offers_channel(card) else [],
        orders=universe.offer(COLUMN_ORDER),
        result_kinds=universe.offer(COLUMN_ANALYSIS_TYPE),
        parameter_sets=universe.parameter_sets(),
        ranges=offered(key for key in ranged_schema_fields(universe.schema)
                       if key in metadata_keys),
        identity=offered(key for key in card_identity_facet_keys(card)
                         if key in IDENTITY_FACET_ATTR),
        schema=universe.schema, card=card,
        parameter_set_has_empty=universe.parameter_set_has_empty(),
        identities=universe.identities,
    )


@dataclass(frozen=True)
class PanelRender:
    """
    Everything `FilterPanel.populate_facets` needs to draw one round, decided --
    the widget computes nothing from it. `facets` is carried through
    for the per-box widget builders; `ordered_columns` is already filtered to the
    facets that have something to offer this round (the presence test lives once,
    in `ResolvedFacets.ordered_columns`, not also in `_facet_builders`).

    The five `checked_*` fields are the plain mutable sets/dicts
    `resolve_default_checks` returns: the panel lands them on its live
    `FilterSelection` and its checkbox handlers `.add`/`.discard` them in place
    afterwards. `range_bounds` is
    field key -> the (lo, hi) the range widget should show. `offering` is the
    `OfferedFacets` for this round; `record_offering` is False on a provisional
    round, whose facets are only part of what the selection was saved against
    (§1.343). `nothing_to_filter` drives the empty-state
    status label.
    """
    facets: ResolvedFacets
    ordered_columns: List[str]
    checked_channel_identities: Set[ChannelIdentity]
    checked_orders: Set[float]
    checked_result_kinds: Set[str]
    checked_parameter_set_signatures: Set[Signature]
    checked_identity_values: Dict[str, Set[str]]
    checked_metadata_values: Dict[str, Set[str]]
    checked_empty_buckets: Set[str]
    range_bounds: Dict[str, Tuple[Any, Any]]
    # The touched ranges that survive this round: every one whose widget is
    # not drawn is forgotten, except on a provisional or an
    # empty round. write_ranges lands it on the live FilterSelection.
    checked_ranges: Dict[str, Tuple[Any, Any]]
    offering: OfferedFacets
    record_offering: bool
    nothing_to_filter: bool
    # Column key -> its dead values this round (facet_value_availability) --
    # empty when `facets.identities` is None. Purely advisory: the panel greys a control's text with it, the
    # checked state above is unaffected.
    dead_values: Dict[str, Set[Any]]


def resolve_panel_render(facets: ResolvedFacets, selection: FilterSelection,
                         previously_offered: Optional[OfferedFacets],
                         provisional: bool) -> PanelRender:
    """
    One full round of the Filter panel's own decisions, pure: the
    §1.56 default-check heuristic (was `populate_plan.plan_populate`, §1.172) plus
    the ordered list of boxes to draw.

    `previously_offered` is what the panel recorded for this (profile, dock) the
    last time it populated it for real, or None.

    A `provisional` round draws but decides nothing: no default, no forgetting,
    no offering recorded: a round drawn while a reopened tab is still landing,
    whose facets are only part of what the restored selection was saved
    against (§1.343).

    A column the round does not draw is forgotten: its checks and
    its touched range are dropped, so re-adding it behaves like its first
    sight. Not on a provisional round and not on
    an empty round -- no column drawn and no curve carried, e.g. a project
    still opening -- which must not wipe a restored selection.
    """
    offering = offering_from_facets(facets)

    allow_default = not provisional
    defaulted = resolve_default_checks(
        offering, previously_offered, selection, allow_default=allow_default,
    )

    ordered_columns = facets.ordered_columns()
    nothing_to_filter = not ordered_columns

    checked_ranges = dict(selection.checked_ranges)
    if not provisional and not (nothing_to_filter and not facets.identities):
        defaulted = resolve_drawn_checks(defaulted, offering)
        checked_ranges = {key: bounds for key, bounds in checked_ranges.items()
                          if key in offering.range_fields}

    range_bounds = {
        key: checked_ranges.get(key, span)
        for key, span in (facets.ranges or {}).items()
    }

    dead_values: Dict[str, Set[Any]] = {}
    if facets.identities is not None:
        checked_selection = selection_from_defaulted(defaulted, checked_ranges)
        dead_values = facet_value_availability(facets.identities, checked_selection, facets.schema, offering)

    return PanelRender(
        facets=facets,
        ordered_columns=ordered_columns,
        checked_channel_identities=defaulted.checked_channel_identities,
        checked_orders=defaulted.checked_orders,
        checked_result_kinds=defaulted.checked_result_kinds,
        checked_parameter_set_signatures=defaulted.checked_parameter_set_signatures,
        checked_identity_values=defaulted.checked_identity_values,
        checked_metadata_values=defaulted.checked_metadata_values,
        checked_empty_buckets=defaulted.checked_empty_buckets,
        range_bounds=range_bounds,
        checked_ranges=checked_ranges,
        offering=offering,
        record_offering=not provisional,
        nothing_to_filter=nothing_to_filter,
        dead_values=dead_values,
    )
