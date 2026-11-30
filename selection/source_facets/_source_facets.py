# =====================================================================
# FILE: selection/source_facets/_source_facets.py
# =====================================================================
"""
Builds the Filter tab's faceted filter choices from a set of project sources.

Pure data logic, no Qt -- scoped to whichever h5 result sets the Compare tab
has selected (a filter facet only shows values that could actually narrow
down something in the current comparison), reading from SourceEntry rather
than the measurement files themselves so this works without any data root
being mounted (see core.project_model.SourceEntry.excel_metadata /
file_metadata / channels).
"""
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from core.filter_card_config import IDENTITY_BUILTIN_ORDER, COLUMN_RESULT_SET, RANGE_KINDS
from core.block_kinds import KIND_ORDER_CUT
from core.frozen import freeze_identities, freeze_range_map, freeze_str_map
from core.metadata_value import parse_value
from core.models import ChannelIdentity
from core.project_model import CHANNEL_LAYER, NVHProject, ResultSetRef, SourceEntry, is_channel_layer
from selection.channel_identity import split_channel_base_and_direction
from selection.field_offer import active_schema_fields
from selection.parameter_sets import orders_equal

# The "(Empty)" bucket row: a gating facet offers this value when at
# least one trace / source carries no value for it, and a value-less trace is
# gated through it like any other value. Defined here rather than in
# gui/filter_panel/trace_filter.py because the value builders that append it
# span both layers (build_metadata_facets / build_identity_facets_from_sources
# here, facets_from_traces there); trace_filter re-exports it so panel code and
# tests still import it from one place.
EMPTY_FACET_VALUE = "(Empty)"
POOL_IDENTITY_COLUMNS = frozenset(IDENTITY_BUILTIN_ORDER) - {COLUMN_RESULT_SET}


def with_empty_row(sorted_values: List[Any], has_missing: bool) -> List[Any]:
    """
    `sorted_values` (a facet's real values, already ordered) plus one
    EMPTY_FACET_VALUE row at the end when `has_missing` -- some trace / source
    carries no value for the facet. The row is left off when the
    facet has no real values at all: an "(Empty)"-only facet is not a facet.
    """
    values = list(sorted_values)
    if values and has_missing:
        values.append(EMPTY_FACET_VALUE)
    return values


def field_kind(config: Dict[str, Any]) -> str:
    return config.get("kind", "str")


@dataclass(frozen=True)
class FieldCardinality:
    """
    How many distinct values a column carries across the current pool, and
    why that makes it unusable as a facet right now, or None when it is fine
   . Configure
    Filters shows `distinct_count` next to every column's label ("Setup (1)"),
    not only the greyed ones -- "how many metadata values are in the pool" is
    useful information on a column the user is about to check, too.
    """
    distinct_count: int
    reason: Optional[str]


def field_cardinality(values: Iterable[Any], *, per_measurement: bool = True,
                      pool_label: str = "the pool") -> FieldCardinality:
    """
    `values` collapsed to a `FieldCardinality`. A column is dead weight in
    exactly two shapes: one value pool-wide (`Date`, `Max speed`), or -- when
    `per_measurement` (`values` is genuinely one entry per measurement, e.g. a
    schema field or File name) -- a value unique to every single entry
    (`Test no.`, `File Name`); either way, checking it can never hide one
    measurement without hiding all or none of the rest.

    `per_measurement=False` is for a facet with no 1:1 correspondence to a
    measurement (Channel, Result set, Order, ...): a channel that happens to
    be unique across the pool is not "unique per measurement" in the sense
    that matters here, so only the pool-wide-single-value rule applies.

    `pool_label` names the value universe in the "cannot narrow" reason -- "the
    pool" for a Global card, "this graph" for a Local one, whose count is read
    off the focused dock's own traces instead.

    Cardinality, not the column's name, is the only signal: `Comment 1` looks
    like the same kind of column as `Test no.` but has 6 values on 36 rows and
    is a good facet (blank entries are dropped before counting, not treated
    as a value of their own, or every row missing it would look unique). This
    is why the app never *hides* a low-cardinality column (Configure Filters
    greys it out with the reason instead, still checkable) and never bakes
    the verdict into a default set -- it is a live read of the current pool,
    so a column flips back the moment a measurement with a different value
    joins.
    """
    cleaned = [value for value in values if value not in (None, "")]
    distinct = set(cleaned)
    count = len(distinct)
    if count <= 1:
        return FieldCardinality(count, f"{count} value{'' if count == 1 else 's'} in {pool_label}")
    if per_measurement and len(cleaned) == count:
        return FieldCardinality(count, "unique per measurement")
    return FieldCardinality(count, None)


def schema_field_cardinality(sources: Iterable[SourceEntry], key: str,
                             config: Dict[str, Any], *, pool_label: str = "the pool"
                             ) -> FieldCardinality:
    """`field_cardinality` for a metadata schema field -- one value per source,
    one per channel for a channel-layer field. Channel values are not one per
    measurement, so a channel field is never "unique per measurement"."""
    per_channel = is_channel_layer(config)
    if per_channel:
        values = [value for source in sources for value in _channel_values(source, key)]
    else:
        values = [_field_value(source, key, config) for source in sources]
    return field_cardinality((str(value) if value is not None else value for value in values),
                             per_measurement=not per_channel, pool_label=pool_label)


def filter_field_unusable_reason(sources: Iterable[SourceEntry], key: str,
                                 config: Dict[str, Any]) -> Optional[str]:
    """Why `key` cannot narrow anything down across `sources` right now, or None when it can."""
    return schema_field_cardinality(sources, key, config).reason


def filter_field_cardinalities(sources: Iterable[SourceEntry],
                               schema: Dict[str, Dict[str, Any]], *, pool_label: str = "the pool"
                               ) -> Dict[str, FieldCardinality]:
    """`schema_field_cardinality` for every `is_active` schema field, keyed by field."""
    sources = list(sources)
    return {
        key: schema_field_cardinality(sources, key, config, pool_label=pool_label)
        for key, config in active_schema_fields(schema).items()
    }


def filter_field_unusable_reasons(sources: Iterable[SourceEntry],
                                  schema: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
    """`filter_field_unusable_reason` for every `is_active` schema field, keyed by field."""
    return {
        key: cardinality.reason
        for key, cardinality in filter_field_cardinalities(sources, schema).items()
        if cardinality.reason is not None
    }


def _narrowed_to(fields: Dict[str, Dict[str, Any]],
                 allowed_keys: Optional[Iterable[str]]) -> Dict[str, Dict[str, Any]]:
    """`fields` restricted to `allowed_keys`, or unchanged when it is None --
    the Filter card's column list narrowing the offering on top of the
    is_active gate."""
    if allowed_keys is None:
        return fields
    allowed = set(allowed_keys)
    return {key: config for key, config in fields.items() if key in allowed}


def categorical_schema_fields(schema: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Opted-in fields whose values are picked from a list (str / enum kinds)."""
    return {
        key: config for key, config in active_schema_fields(schema).items()
        if field_kind(config) not in RANGE_KINDS
    }


def ranged_schema_fields(schema: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Opted-in fields filtered by a low..high bound (int / float / date kinds)."""
    return {
        key: config for key, config in active_schema_fields(schema).items()
        if field_kind(config) in RANGE_KINDS
    }


def _typed_value(raw: Any, config: Dict[str, Any]) -> Optional[Any]:
    """`raw` typed to the field's kind by the one rule the ingest uses too
    (`parse_value`, ADR §1.1), None when blank or not of that kind."""
    return parse_value(raw, field_kind(config), date_format=config.get("date_format"))


def _is_blank(value: Any) -> bool:
    """Whether `value` is no value at all: missing, or an empty cell."""
    return value in (None, "")


def _channel_values(source: SourceEntry, key: str) -> List[Any]:
    """Every channel's own value of a channel-layer field, blanks left out."""
    values = (facts.get(key) for facts in source.channels.values())
    return [value for value in values if not _is_blank(value)]


def _own_channel_value(source: Optional[SourceEntry], key: str, identity: ChannelIdentity,
                       channel_index: Optional[int] = None) -> Optional[Any]:
    """The raw value of a channel-layer field on the curve's own source channel,
    None when the source does not list that channel -- never another channel's."""
    facts = resolve_source_channel(source, identity, channel_index)
    return facts.get(key) if facts else None


def _raw_field_value(source: SourceEntry, key: str, layer: str) -> Optional[Any]:
    if layer == "excel":
        return source.excel_metadata.get(key)
    return source.file_metadata.get(key)


def _text_or_none(value: Any) -> Optional[str]:
    """`value` as the string a facet lists it under, or None when it is blank."""
    return None if _is_blank(value) else str(value)


def _field_value(source: SourceEntry, key: str, config: Dict[str, Any]) -> Optional[Any]:
    """
    The field's typed value: the one parsed at ingest, otherwise the
    raw cell typed by the same rule -- so a source not synced yet reads the
    same, and a value its kind rejects has no value rather than coming back as
    raw text (D007). One value per file: a channel-layer field has none (it is
    per channel, ADR §1.184).
    """
    layer = config.get("layer", "excel")
    if layer == CHANNEL_LAYER:
        return None
    parsed = getattr(source, "parsed_metadata", None) or {}
    if key in parsed:
        return parsed[key]
    return _typed_value(_raw_field_value(source, key, layer), config)


def sources_for_result_sets(project: NVHProject, result_set_ids: Iterable[str]) -> List[SourceEntry]:
    """
    The distinct SourceEntry objects behind a set of selected result sets, in
    `source_ids` order (result sets walked in project order, first occurrence
    wins). The order is deterministic on purpose: it becomes the curve order
    and colour assignment of Load Result Sets (#352).
    """
    wanted_ids = set(result_set_ids)
    source_ids: Dict[str, None] = {}
    for result_set in project.result_sets:
        if result_set.id in wanted_ids:
            source_ids.update(dict.fromkeys(result_set.source_ids))

    sources = []
    for source_id in source_ids:
        entry = project.source_by_id(source_id)
        if entry is not None:
            sources.append(entry)
    return sources


def all_pool_sources(project: NVHProject) -> List[SourceEntry]:
    """
    Every source registered anywhere in the project's Data Pool (with active pool
    membership, entry.in_pool=True), independent of whether its data root is
    currently reachable/scanned this session.

    Unlike pool_source_entries(runs, entries_by_path), which only returns a
    source when its file is in the live, currently-scanned `runs` list (i.e.
    DataPool.loaded_runs), this is what an Input Data (MODE_QUERY) selection
    has to be built and re-resolved against: "the whole Data Pool" is a
    project-level concept (NVHProject.sources / data_roots), not a function of
    what happens to be mounted and scanned in this particular session.
    """
    return [entry for entry in project.sources if entry.in_pool]


def build_metadata_facets(sources: Iterable[SourceEntry],
                          schema: Dict[str, Dict[str, Any]],
                          allowed_keys: Optional[Iterable[str]] = None) -> Dict[str, List[str]]:
    """
    One entry per opted-in categorical (str/enum) schema field -> sorted
    distinct values found across `sources`. A source missing the field
    contributes nothing for it, and a field with no values found across any
    source is left out entirely -- an empty facet is not a choice worth
    offering. Numeric and date fields are filtered by range instead; see
    build_range_facets.

    A channel-layer field offers "(Empty)" as soon as one channel is blank,
    not only when the whole file is: the mask judges every curve by its own
    channel, so a blank channel beside filled ones needs the row to be hidden
   . This is the Global offer -- a Local card reads its own
    curves instead (selection.trace_filter.facets_from_traces).

    `allowed_keys`, when given, narrows the offering to those keys on top of
    the `is_active` gate -- the Filter card's own column list
   : `is_active` decides what *may*
    appear, the card decides what is *on it*. None keeps the pre-§1.32
    behaviour (every opted-in field), which the batch resolver still relies on.
    """
    fields = _narrowed_to(categorical_schema_fields(schema), allowed_keys)
    facets: Dict[str, set] = {key: set() for key in fields}
    missing: Dict[str, bool] = {key: False for key in fields}

    for source in sources:
        for key, config in fields.items():
            if is_channel_layer(config):
                # Every channel's own value is on offer: a curve is judged by
                # its channel (curve_field_value), not the file's first one.
                raw = [facts.get(key) for facts in source.channels.values()]
                values = {str(value) for value in raw if not _is_blank(value)}
                blank = not values or any(_is_blank(value) for value in raw)
            else:
                value = _text_or_none(_field_value(source, key, config))
                values = {value} if value is not None else set()
                blank = not values
            facets[key] |= values
            missing[key] = missing[key] or blank

    return {
        key: with_empty_row(sorted(values), missing[key])
        for key, values in facets.items() if values
    }


def curve_field_value(source: SourceEntry, schema: Mapping[str, Dict[str, Any]], key: str,
                      identity: ChannelIdentity, channel_index: Optional[int] = None) -> Optional[Any]:
    """
    The typed value one curve has for schema field `key`: a number
    for int/float kinds, ISO text for dates, a string otherwise, None when the
    curve has no value. Covers every schema field -- whether one is offered as a
    filter is the Filter's call, not this reader's.

    A channel-layer field is read only off the curve's own source channel; a
    channel the source does not list, or one without the field, gives None --
    another channel never stands in. Excel- and file-layer fields are one value
    per file: typed when parsed metadata exists, the raw cell otherwise.
    """
    config = schema.get(key)
    if config is None or key.startswith("__"):
        return None
    if is_channel_layer(config):
        value = _typed_value(_own_channel_value(source, key, identity, channel_index), config)
    else:
        value = _field_value(source, key, config)
    if field_kind(config) in RANGE_KINDS:
        return _range_value(value, config)
    return _text_or_none(value)


def channel_identity_sort_key(identity: ChannelIdentity) -> Tuple[str, bool, str]:
    """
    Orders channel identities without comparing a direction against None.

    Plain tuple ordering works right up until two identities share a base name
    and only one carries a direction ("Acc" beside "Acc_X"), where it reaches
    None < "X" and raises TypeError instead of sorting. Every place that sorts
    identities has to use this -- the facet, the panel's selection, and the
    snapshot that goes into the project.
    """
    return (identity[0], identity[1] is None, identity[1] or "")


def build_identity_facets_from_sources(sources: Iterable[SourceEntry],
                                      result_sets: Iterable[ResultSetRef],
                                      keys: Iterable[str]) -> Dict[str, List[str]]:
    """
    The built-in Identity facets (Direction, Channel type, File name, Data Pool
    label, Result set) a Global Filter card offers -- every distinct value each
    carries across the whole Data Pool, sorted, empty facets left out (same
    rule as build_metadata_facets). `keys` is the card's own Identity column
    list (core.filter_card_config COLUMN_*); a key not in it is not built.

    The Local counterpart reads the same values off a dock's own traces
    instead -- selection.trace_filter.identity_facets_from_traces
   .
    """
    from core.filter_card_config import (
        COLUMN_CHANNEL_TYPE, COLUMN_DATA_POOL_LABEL, COLUMN_DIRECTION,
        COLUMN_FILE_NAME, COLUMN_RESULT_SET,
    )
    wanted = set(keys)
    sources = list(sources)
    buckets: Dict[str, set] = {}

    if COLUMN_DIRECTION in wanted:
        buckets[COLUMN_DIRECTION] = {
            split_channel_base_and_direction(label)[1]
            for source in sources for label in source.channels
        }
    if COLUMN_CHANNEL_TYPE in wanted:
        buckets[COLUMN_CHANNEL_TYPE] = {
            facts.get("type")
            for source in sources for facts in source.channels.values()
        }
    if COLUMN_FILE_NAME in wanted:
        buckets[COLUMN_FILE_NAME] = {source.relpath for source in sources}
    if COLUMN_DATA_POOL_LABEL in wanted:
        buckets[COLUMN_DATA_POOL_LABEL] = {source.setup_label for source in sources}
    if COLUMN_RESULT_SET in wanted:
        buckets[COLUMN_RESULT_SET] = {ref.label for ref in result_sets}

    result: Dict[str, List[str]] = {}
    for key, values in buckets.items():
        real = sorted(str(v) for v in values if v not in (None, ""))
        if real:
            result[key] = with_empty_row(real, any(v in (None, "") for v in values))
    return result


def build_channel_facet(sources: Iterable[SourceEntry]) -> List[ChannelIdentity]:
    """
    Every distinct (base_name, direction) channel identity found across
    `sources`, sorted for stable display. Not a schema field -- the channel
    filter always exists and is not something the user can hide.
    """
    identities = set()
    for source in sources:
        for label in source.channels:
            identities.add(split_channel_base_and_direction(label))
    return sorted(identities, key=channel_identity_sort_key)


def build_range_facets(sources: Iterable[SourceEntry],
                       schema: Dict[str, Dict[str, Any]],
                       allowed_keys: Optional[Iterable[str]] = None) -> Dict[str, Tuple[Any, Any]]:
    """
    One entry per opted-in numeric/date field -> the (min, max) span its values
    cover across `sources` -- the bounds a range slider or date picker snaps to.

    Numeric fields yield floats; a date field yields ISO "YYYY-MM-DD" strings,
    which order chronologically as text. A field with no usable value across any
    source is left out, same as an empty categorical facet.

    `allowed_keys` narrows the offering to the Filter card's own columns, same
    as build_metadata_facets.
    """
    fields = _narrowed_to(ranged_schema_fields(schema), allowed_keys)
    spans: Dict[str, Tuple[Any, Any]] = {}
    for key, config in fields.items():
        values = [value for source in sources for value in _range_values(source, key, config)]
        if values:
            spans[key] = (min(values), max(values))
    return spans


def _range_value(typed: Any, config: Dict[str, Any]) -> Optional[Any]:
    """A typed value as the comparable value of a ranged field (float, or ISO
    date text), None when unusable."""
    if _is_blank(typed):
        return None
    if field_kind(config) == "date":
        return str(typed)
    try:
        number = float(typed)
    except (TypeError, ValueError):  # a stored parsed value from before a kind change
        return None
    return None if number != number else number  # NaN is no value to compare


def _range_values(source: SourceEntry, key: str, config: Dict[str, Any]) -> List[Any]:
    """Every usable value `source` holds for one ranged field -- one per channel
    for a channel-layer field, else the single file-level value."""
    if is_channel_layer(config):
        typed = [_typed_value(facts.get(key), config) for facts in source.channels.values()]
    else:
        typed = [_field_value(source, key, config)]
    values = (_range_value(value, config) for value in typed)
    return [value for value in values if value is not None]


def value_in_range(source: SourceEntry, key: str, config: Dict[str, Any],
                   bounds: Tuple[Any, Any], identity: Optional[ChannelIdentity] = None,
                   channel_index: Optional[int] = None) -> Optional[bool]:
    """
    Whether `source`'s value for one ranged field falls in `bounds` (inclusive).

    A channel-layer field is judged by the curve's own channel when `identity`
    is given, the same channel curve_field_value reads. Without `identity` -- apply_range_facets judging a whole file -- the
    file passes when any of its channels is in range; the channels themselves
    are then judged by apply_column_facets.

    Returns None -- rather than False -- when there is no usable value to
    judge, so a caller can decide what "nothing to judge" means: the
    batch resolver's apply_range_facets below drops it (a range is a positive
    assertion), while the mask path's trace_filter.trace_matches lets it pass
    (ARCHITECTURE_DECISIONS §1.29/§1.32 -- "nemám čo posúdiť" never means
    "skry").
    """
    lo, hi = bounds
    if identity is not None and is_channel_layer(config):
        value = _range_value(
            _typed_value(_own_channel_value(source, key, identity, channel_index), config), config)
        values = [] if value is None else [value]
    else:
        values = _range_values(source, key, config)
    if not values:
        return None
    return any(lo <= value <= hi for value in values)


def apply_range_facets(sources: Iterable[SourceEntry], schema: Dict[str, Dict[str, Any]],
                       selected_ranges: Mapping[str, Tuple[Any, Any]], *,
                       fields: Optional[Iterable[str]] = None) -> List[SourceEntry]:
    """
    Sources whose value for every constrained field falls in [lo, hi]: AND
    across fields. `selected_ranges` maps a field to (lo, hi) in the field's own
    type -- floats for numeric fields, ISO date strings for date fields. A field
    absent from the map imposes no constraint; a source missing a constrained
    field is dropped, since a range is a positive assertion (unlike an untouched
    categorical facet).

    `fields` names the schema fields to evaluate in place of the Filter panel's
    offer (ranged_schema_fields), for a saved query.
    """
    fields = (ranged_schema_fields(schema) if fields is None
              else {key: schema[key] for key in fields if key in schema})
    kept = []
    for source in sources:
        matches = True
        for key, bounds in selected_ranges.items():
            if key not in fields or not bounds:
                continue
            if value_in_range(source, key, fields[key], bounds) is not True:
                matches = False
                break
        if matches:
            kept.append(source)
    return kept


def build_order_facet(refs: Iterable[ResultSetRef]) -> List[float]:
    """
    Every distinct order value configured for the checked order-cut result
    sets, sorted -- read from ResultSetRef.params rather than the h5 files
    themselves, since orders_to_extract is already right there and a channel
    always stores exactly the orders its result set was computed with.
    """
    orders = set()
    for ref in refs:
        if ref.kind != KIND_ORDER_CUT:
            continue
        for order in ref.params.get("orders_to_extract") or []:
            orders.add(float(order))
    return sorted(orders)


def order_matches(order: float, selected_orders: Iterable[float]) -> bool:
    """
    Whether `order` passes the Order facet.

    BUGS.md K1 (fixed 2026-09-01): an empty selection used to mean "no
    constraint" and matched every order, so unchecking every box in the Order
    group -- with a channel still checked -- kept drawing every order anyway,
    same class of bug as the old Channel-facet one (F1). Order now matches
    Channel's rule instead: nothing selected means nothing matches. The only
    caller that ever passes an empty list already only does so when the Order
    group has values on offer (compare_curve_reader gates on
    `kind == KIND_ORDER_CUT`, which is exactly when build_order_facet
    populates something) -- and FilterPanel.populate_facets defaults a fresh
    Order selection to everything on offer the same way it does Channel, so
    "empty" here only ever means the user explicitly cleared it.

    `order` comes off the result cache's float32 order axis while the facet
    values come from ResultSetRef.params as the exact floats the user typed,
    so the two never compare equal for an order float32 cannot hold. The old
    1e-9 window meant a result set computed for order 2.3 matched nothing at
    all and Apply silently produced no curves; orders_equal is the same tolerance
    cache lookup itself matches orders by.
    """
    selected = list(selected_orders)
    if not selected:
        return False
    return any(orders_equal(order, wanted) for wanted in selected)


def pool_source_entries(runs, entries_by_path) -> List[SourceEntry]:
    """
    The project entries behind the measurements currently in the Data Pool.

    Takes the map from SourceLocation.entries_by_path rather than a session,
    so this module stays free of everything above it. A run with no entry is
    left out: it has no stored metadata, so there is nothing here to filter it
    by.
    """
    entries = {}
    for run in runs:
        entry = entries_by_path.get(os.path.normcase(os.path.abspath(getattr(run, "file_path", ""))))
        if entry is not None:
            entries[entry.id] = entry
    return list(entries.values())


def resolve_source_channel(source: Optional[SourceEntry],
                           identity: ChannelIdentity,
                           channel_index: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """The stored facts of the source channel a trace's identity resolves to
    -- matched on the (base, direction) identity the facet is built from, not
    the raw label (which may still carry a reader prefix, e.g. UNV
    "Time for Acc1:+X"). None when the source is unknown or lists no such
    channel.

    Two stored channels can share one identity (duplicate channel names, #320).
    When `channel_index` (the channel's index in its file) is given, the one
    stored with that index wins; without it, or when none matches, the first
    channel of that identity is returned (#426)."""
    if source is None:
        return None
    matches = [facts for label, facts in source.channels.items()
               if split_channel_base_and_direction(label) == identity]
    if channel_index is not None:
        for facts in matches:
            if facts.get("index") == channel_index:
                return facts
    return matches[0] if matches else None


def resolve_channel_type(source: Optional[SourceEntry], identity: ChannelIdentity,
                         fallback_type: Optional[str],
                         channel_index: Optional[int] = None) -> Optional[str]:
    """
    The Channel type a channel is judged by, in the pool and on a graph
    alike: the type the project stores for the source channel of that identity
    -- the value the Global card's facet was built from, so a channel stored
    with none is "(Empty)" (None here) whatever the reader says.
    `fallback_type` only stands in where the project has nothing to say: no
    source entry, or one that lists no such channel.
    """
    facts = resolve_source_channel(source, identity, channel_index)
    return _text_or_none(fallback_type if facts is None else facts.get("type"))


def _passes(value: Optional[str], wanted: Optional[set]) -> bool:
    """Whether one Identity value survives its column; a missing one is "(Empty)"."""
    if wanted is None:
        return True
    return (EMPTY_FACET_VALUE if value in (None, "") else str(value)) in wanted


def _channel_ranges(schema, ranges):
    """The channel-layer fields among `ranges`, each with its config and bounds."""
    return {key: (schema[key], bounds) for key, bounds in (ranges or {}).items()
            if bounds and key in schema and is_channel_layer(schema[key])}


@dataclass(frozen=True)
class ColumnRule:
    """
    Which measurements and channels pass, stated per Filter column (CONTEXT.md).

    `column_values` maps a column key to its accepted values: OR within a
    column, AND across columns; an absent key imposes nothing, an empty value
    set rejects every pair. `ranges` maps a ranged field to
    (lo, hi). `channel_identities` holds exact (base, direction) pairs, which two
    columns cannot state: None imposes nothing, an empty tuple rejects every pair.

    What an empty pick means belongs to the translation into a rule: the pool
    leaves such a column out, a Measurement selection keeps it as "nothing".
    """
    column_values: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)
    ranges: Mapping[str, Tuple[Any, Any]] = field(default_factory=dict)
    channel_identities: Optional[Tuple[ChannelIdentity, ...]] = None

    def __post_init__(self):
        object.__setattr__(self, "column_values", freeze_str_map(self.column_values))
        object.__setattr__(self, "ranges", freeze_range_map(self.ranges))
        if self.channel_identities is not None:
            object.__setattr__(self, "channel_identities", freeze_identities(self.channel_identities))

    @property
    def is_open(self) -> bool:
        """Whether this rule constrains nothing at all."""
        return not (self.column_values or self.ranges or self.channel_identities is not None)


def _matching_channel_labels(source, schema, rule: ColumnRule, channels):
    """The labels among stored or reader `channels` that pass `rule`, or None
    when the measurement itself fails it.

    A ranged field drops a measurement with no usable value, an unknown one
    included. A channel-layer field then judges each channel by its own value,
    and a channel with no usable value fails, since a range is a positive
    assertion.
    """
    from core.filter_card_config import (
        COLUMN_CHANNEL, COLUMN_CHANNEL_TYPE, COLUMN_DATA_POOL_LABEL,
        COLUMN_DIRECTION, COLUMN_FILE_NAME,
    )
    if rule.ranges and (source is None or not apply_range_facets(
            [source], schema, rule.ranges, fields=rule.ranges)):
        return None
    wanted = {key: set(values) for key, values in rule.column_values.items()}
    wanted_identities = None if rule.channel_identities is None else set(rule.channel_identities)
    channel_ranges = _channel_ranges(schema, rule.ranges)
    source_values = {
        COLUMN_FILE_NAME: getattr(source, "relpath", None),
        COLUMN_DATA_POOL_LABEL: getattr(source, "setup_label", None),
    }
    channel_columns = {}
    for key, values in wanted.items():
        if key in source_values:
            value = source_values[key]
        elif key in schema and not is_channel_layer(schema[key]):
            value = (_field_value(source, key, schema[key])
                     if source is not None else None)
        else:
            channel_columns[key] = values
            continue
        if not _passes(value, values):
            return None
    labels = set()
    for label, identity, fallback_type, index in channels:
        if wanted_identities is not None and identity not in wanted_identities:
            continue
        identity_values = {
            COLUMN_CHANNEL: identity[0], COLUMN_DIRECTION: identity[1],
        }
        if COLUMN_CHANNEL_TYPE in wanted:
            identity_values[COLUMN_CHANNEL_TYPE] = resolve_channel_type(
                source, identity, fallback_type, index)
        matches = True
        for key, values in channel_columns.items():
            if key in identity_values:
                value = identity_values[key]
            elif key in schema:  # file-level schema fields were judged above
                value = _own_channel_value(source, key, identity, index)
            else:
                continue
            if not _passes(value, values):
                matches = False
                break
        # No measurement, no ranges: `rule.ranges` returned None above.
        if matches and source is not None:
            matches = all(
                value_in_range(source, key, config, bounds, identity, index) is True
                for key, (config, bounds) in channel_ranges.items())
        if matches:
            labels.add(label)
    return labels


def apply_column_facets(sources: Iterable[SourceEntry], schema: Mapping[str, Any],
                        rule: ColumnRule) -> Dict[str, set]:
    """Measurement × channel pairs satisfying a Column rule.

    Schema validity is the caller's concern. visible_pool_channels judges a rule
    the same way, over a reader's channels. A matching measurement with no
    matching channel retains its key with an empty set.
    """
    result = {}
    for source in sources:
        channels = (
            (label, split_channel_base_and_direction(facts.get("name") or label),
             facts.get("type"), facts.get("index"))
            for label, facts in source.channels.items()
        )
        labels = _matching_channel_labels(source, schema, rule, channels)
        if labels is not None:
            result[source.id] = labels
    return result


def _narrow_rule_to_pool(rule: ColumnRule, schema: Dict[str, Dict[str, Any]]) -> ColumnRule:
    """`rule` without what cannot narrow the pool: fields the schema no longer
    offers as a filter, and columns no pool row has a value for."""
    categorical = categorical_schema_fields(schema)
    ranged = ranged_schema_fields(schema)
    return ColumnRule(
        column_values={key: values for key, values in rule.column_values.items()
                       if key in POOL_IDENTITY_COLUMNS or key in categorical},
        ranges={key: bounds for key, bounds in rule.ranges.items() if key in ranged},
        channel_identities=rule.channel_identities,
    )


def visible_pool_channels(runs, entries_by_path, schema: Dict[str, Dict[str, Any]],
                          rule: ColumnRule) -> Optional[Dict[str, set]]:
    """
    What survives `rule` in the Data Pool: a map from each visible measurement's
    path to the labels of its visible channels.

    Returns None when nothing is being filtered on, which the caller reads as
    "show everything" -- worth distinguishing from an empty map, which means
    the filter is on and matched nothing.

    Channels are judged as the reader lists them, and their identities are taken
    from each channel's own name rather than the label it is filed under, because
    the two differ -- the label carries the reader's set/column prefix
    ("Set #3: Acc_X") while the project stores the stripped name the facets were
    built from. A measurement the project never indexed has no stored values, so
    a ranged field hides it and metadata reads as "(Empty)". A measurement with no
    visible channel is left out.
    """
    rule = _narrow_rule_to_pool(rule, schema)
    if rule.is_open:
        return None

    visible: Dict[str, set] = {}
    for run in runs:
        entry = entries_by_path.get(os.path.normcase(os.path.abspath(run.file_path)))
        channels = (
            (label, split_channel_base_and_direction(meta.name or ""), meta.type, meta.index)
            for label, meta in run.available_channels.items()
        )
        labels = _matching_channel_labels(entry, schema, rule, channels)
        if labels:
            visible[run.file_path] = labels

    return visible
