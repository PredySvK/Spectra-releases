"""The Maxima a Report table shows, as the Evaluation card shows them -- shared by the Report templates."""

from dataclasses import replace
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple, TypeVar

from core.evaluation import EvaluationTable, SingleValue
from core.report import SlideTable
from view_models.evaluation import (
    DEFAULT_AMPLITUDE_MODE,
    NO_VALUE_CELL,
    EvaluationTableView,
    ShownValue,
    format_single_channel_name,
    resolve_shown_value,
)

# How a table names the Overall Level's row or columns.
OVERALL_LEVEL_NAME = "Overall Level"

_Item = TypeVar("_Item")


class ShownRow(NamedTuple):
    """
    One Max row: its Single value, its Channel name (the key its pick and
    pictures share) and its value as the card shows it.
    """

    single: SingleValue
    channel: str
    shown: ShownValue


def resolve_shown_rows(table: EvaluationTable, view: EvaluationTableView) -> List[ShownRow]:
    """Each row of `table` with its Channel name and its value as its card `view` (DEFAULT_AMPLITUDE_MODE) shows it."""
    return [ShownRow(single, format_single_channel_name(single), resolve_shown_value(row))
            for single, row in zip(table.rows_in(DEFAULT_AMPLITUDE_MODE), view.export_rows, strict=True)]


def group_by_unit(items: Sequence[_Item], unit_of: Callable[[_Item], str]) -> Dict[str, List[_Item]]:
    """`items` split by the unit of their value, each unit where its first item stands."""
    blocks: Dict[str, List[_Item]] = {}
    for item in items:
        blocks.setdefault(unit_of(item), []).append(item)
    return blocks


def resolve_x_unit(values: Sequence[ShownValue]) -> str:
    """The X unit of the first of `values` that has a value, "" for none."""
    return next((value.x_unit for value in values if value.number is not None), "")


def build_value_cells(shown: Optional[ShownValue]) -> Tuple[str, str]:
    """A max and its X as the card shows them; empty for no max."""
    return (shown.value, shown.x) if shown else (NO_VALUE_CELL, NO_VALUE_CELL)


def build_noted_tables(tables: Sequence[SlideTable], note: str, *, holds_orders: bool) -> Tuple[SlideTable, ...]:
    """
    `tables` of Maxima with `note` -- from which speed their order cuts were
    evaluated -- under the last of them; unchanged
    when they hold no order or the note is "".
    """
    if not tables or not note or not holds_orders:
        return tuple(tables)
    return (*tables[:-1], replace(tables[-1], note=note))
