# =====================================================================
# FILE: selection/trace_filter/_filter_card.py
# =====================================================================
"""
Turning a Filter card's stored column list into a live facet offering, and a
Configure Filters dialog result back into a card (ARCHITECTURE_DECISIONS
§1.32, ticket #41, #168).

`core/filter_card_config.py` owns the shape (frozen data, JSON round-trip).
This owns the half that has to read the metadata schema: what a default card
looks like for a given schema, which metadata keys a stored card lets through,
and how the flat Configure Filters checkbox result rebuilds a card.
"""
from dataclasses import replace
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from core.filter_card_config import (
    BUILTIN_COLUMN_GROUPS, BUILTIN_COLUMN_KEYS, COLUMN_CHANNEL, FilterCardConfig, FilterColumnConfig,
    LIVE_IDENTITY_FACET_COLUMNS, default_widget_for_kind, renumbered,
)
from core.project_model import NVHProject
from selection.field_offer import schema_field_group


def default_card_for_schema(card_id: str, schema: Dict[str, Dict[str, Any]],
                            project: Optional[NVHProject] = None) -> FilterCardConfig:
    """
    The card an unedited profile resolves to -- Local and Global alike, no
    longer derived from any dock's block kinds: just `Channel`,
    plus every column the user pinned with the "Default" checkbox on any stored
    card, in pin order.

    Nothing else pours in: a facet reaches an unedited card solely through the
    Configure Filters checkbox or the Default pin. Channel is always present --
    "predefined card = only Channel" is unusable if even that is opt-in.
    """
    columns = _with_user_default_pins(_columns_for_keys([COLUMN_CHANNEL], schema), schema, project)
    return FilterCardConfig(id=card_id, columns=renumbered(columns))


def _with_user_default_pins(columns: Iterable[FilterColumnConfig],
                            schema: Dict[str, Dict[str, Any]],
                            project: Optional[NVHProject]) -> List[FilterColumnConfig]:
    """
    `columns` followed by a `default=True` column for every key the user pinned
    with the Default checkbox that is not already present (§1.37 -- the one way
    a Raw/Excel field or a built-in reaches an unedited card, ticket #92 / ADR
    §1.56).

    `key not in present` is the whole dedup: Channel already leads the card, so
    pinning it as a Default never doubles the column.
    """
    columns = list(columns)
    if project is None:
        return columns
    present = {column.key for column in columns}
    return columns + [
        replace(build_column_for_key(key, schema), default=True)
        for key in user_default_column_keys(project)
        if key not in present and (key in schema or key in BUILTIN_COLUMN_KEYS)
    ]


def user_default_column_keys(project: NVHProject) -> Tuple[str, ...]:
    """
    Every column key the user has pinned with the "Default" checkbox on any
    stored Filter card -- the one list, shared across kinds, that every fresh
    graph's card also picks up (§1.32 / ticket #44, ADR §1.56).

    Built-in Identity/Calculated keys count too (ticket #92): pinning Order or
    Direction has to reach every graph the same way a schema field does, so
    "predefined card = only Channel" stays usable.
    """
    keys: List[str] = []
    for card in project.filter_cards:
        for column in card.columns:
            if column.default and column.key not in keys:
                keys.append(column.key)
    return tuple(keys)


def resolve_card(session, profile_id: str, schema: Dict[str, Dict[str, Any]]) -> FilterCardConfig:
    """
    The active card for `profile_id` -- the one stored on the project, or a
    fresh default. A default is not persisted here: it costs nothing to
    recompute and an untouched project stays clean until the user actually
    edits a card through Configure Filters.

    One path for Local and Global: a never-configured profile of
    either scope resolves to `default_card_for_schema` -- `Channel` plus the
    user's Default pins. Local is no longer derived from the focused dock's
    block kinds.
    """
    stored = session.project.filter_card_by_id(profile_id)
    if stored is not None:
        return stored
    return default_card_for_schema(profile_id, schema, session.project)


def card_metadata_keys(card: FilterCardConfig) -> Set[str]:
    """
    The schema-field column keys on `card` -- what `resolve_panel_facets`
    narrows the metadata and range offer to. The Identity / Calculated
    built-ins are not schema fields, so they are left out.
    """
    return {column.key for column in card.columns if column.key not in BUILTIN_COLUMN_KEYS}


def card_offers_channel(card: FilterCardConfig) -> bool:
    """Whether the card has the Channel column."""
    return card.has_column(COLUMN_CHANNEL)


def card_identity_facet_keys(card: FilterCardConfig) -> Set[str]:
    """
    The card's built-in Identity columns that render as their own panel facet
    (Direction, Channel type, File name, Data Pool label, Result set -- ADR
    §1.33). Channel is not one of them: it has its own dedicated path.
    """
    return {column.key for column in card.columns if column.key in LIVE_IDENTITY_FACET_COLUMNS}


def _columns_for_keys(keys, schema: Dict[str, Dict[str, Any]]):
    return tuple(
        replace(build_column_for_key(key, schema), order=position)
        for position, key in enumerate(keys, start=1)
    )


def build_column_for_key(key: str, schema: Dict[str, Dict[str, Any]]) -> FilterColumnConfig:
    """
    A fresh `FilterColumnConfig` for `key`: its group fixed by the key (a
    built-in) or the schema field's layer, its widget derived from the schema
    field's `kind` (ticket #49 -- a numeric/date field opens as a range).
    Public so Configure Filters can build the column for a newly checked row
    without re-deriving the group/widget rule.
    """
    group = BUILTIN_COLUMN_GROUPS.get(key) or schema_field_group(schema.get(key, {}))
    kind = None if key in BUILTIN_COLUMN_KEYS else schema.get(key, {}).get("kind")
    return FilterColumnConfig(key=key, group=group, widget=default_widget_for_kind(kind))
