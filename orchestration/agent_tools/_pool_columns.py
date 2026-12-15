"""
The Data Pool's measurements and columns as the Agent tools read them: one
order of measurements, one offer of columns and one reader of a column's
values, so describe(what=field), describe(what=measurement) and
find_measurements cannot disagree (mcp-tools §1.353 b.5).

The values come from the Filter's own reader (`pool_column_values`), so a
value the Agent sees is the value a Measurement selection matches.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from core.filter_card_config import (
    BUILTIN_COLUMN_LABELS,
    COLUMN_CHANNEL,
    IDENTITY_BUILTIN_ORDER,
    RANGE_KINDS,
)
from core.project_model import SourceEntry
from selection.field_offer import build_field_offer
from selection.source_facets import (
    EMPTY_FACET_VALUE,
    POOL_IDENTITY_COLUMNS,
    field_kind,
    pool_column_values,
    pool_source_entries,
)
from view_models.agent_tools import (
    COLUMN_BUILT_IN,
    COLUMN_FROM_EXCEL,
    COLUMN_FROM_FILE,
    KIND_DATE,
    KIND_NUMBER,
    KIND_TEXT,
)
from view_models.data_pool import group_by_setup

from ._agent_host import AgentHost


@dataclass(frozen=True)
class PoolColumn:
    """One column the Agent may ask about: its key, label, where it comes from and its kind."""

    key: str
    label: str
    source: str             # COLUMN_BUILT_IN | COLUMN_FROM_FILE | COLUMN_FROM_EXCEL
    kind: str               # KIND_TEXT | KIND_NUMBER | KIND_DATE


def resolve_pool_sources(host: AgentHost) -> List[SourceEntry]:
    """
    The measurements in the Data Pool, in the one order every tool lists
    them: the Data Pool tree's (`group_by_setup`) -- Test setups in the order
    they were defined, Unassigned last, each setup's measurements as they
    were read -- the order describe(what=project) counts them in too, and
    stable while nothing is added or removed.
    """
    by_path = host.session.source_location.entries_by_path
    by_setup = group_by_setup(host.session.project.setup_labels(), host.pool.loaded_runs, by_path)
    return pool_source_entries([run for runs in by_setup.values() for run in runs], by_path)


def resolve_pool_schema(host: AgentHost) -> Dict[str, Dict[str, Any]]:
    return dict(host.pool.schema().master)


def resolve_pool_columns(schema: Mapping[str, Mapping[str, Any]]) -> List[PoolColumn]:
    """
    The columns of the Field offer a Measurement selection can name: the
    built-in Identity columns (not Result set), then the active metadata
    fields, in the order the Filter offers them.
    """
    offer = build_field_offer(schema)
    columns = [PoolColumn(key, BUILTIN_COLUMN_LABELS[key], COLUMN_BUILT_IN, KIND_TEXT)
               for key in IDENTITY_BUILTIN_ORDER if key in POOL_IDENTITY_COLUMNS]
    for fields, source in ((offer.raw, COLUMN_FROM_FILE), (offer.excel, COLUMN_FROM_EXCEL)):
        columns += [PoolColumn(key, label, source, _column_kind(field_kind(dict(schema[key]))))
                    for key, label in fields]
    return columns


def _column_kind(kind: str) -> str:
    """A schema field kind as the Agent reads it: the Filter's own split (RANGE_KINDS) into
    values and ranges, a range being of dates or of numbers."""
    if kind not in RANGE_KINDS:
        return KIND_TEXT
    return KIND_DATE if kind == "date" else KIND_NUMBER


def resolve_column_values(source: SourceEntry, key: str,
                          schema: Mapping[str, Dict[str, Any]]) -> Set[Any]:
    """
    The values one measurement has in column `key`: one for a file-level
    field, one per channel for a channel column; no value reads "(Empty)",
    as the Filter lists it. Channel is its base name, as a rule names it.
    """
    values = set()
    for value in pool_column_values([source], (), key, schema).values:
        if key == COLUMN_CHANNEL and isinstance(value, tuple):
            value = value[0]
        values.add(EMPTY_FACET_VALUE if value in (None, "") else value)
    return values


def resolve_value_counts(sources: Sequence[SourceEntry], key: str,
                         schema: Mapping[str, Dict[str, Any]]) -> List[Tuple[Any, int]]:
    """Every value of column `key` with how many of `sources` have it: by value, "(Empty)" last."""
    counts: Dict[Any, int] = {}
    for source in sources:
        for value in resolve_column_values(source, key, schema):
            counts[value] = counts.get(value, 0) + 1
    return sorted(counts.items(), key=lambda item: _value_order(item[0]))


def resolve_shown_value(values: Set[Any]) -> Optional[Any]:
    """A measurement's values of one column as the Agent reads them: one value, a list, or None."""
    values = {value for value in values if value != EMPTY_FACET_VALUE}
    if not values:
        return None
    if len(values) == 1:
        return next(iter(values))
    return sorted(values, key=_value_order)


def _value_order(value: Any) -> Tuple[bool, bool, Any]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (False, False, value)
    text = str(value)
    return (text == EMPTY_FACET_VALUE, True, text.casefold())


def is_text_column(column: PoolColumn) -> bool:
    return column.kind == KIND_TEXT
