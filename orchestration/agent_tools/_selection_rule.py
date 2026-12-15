"""
A rule over the Data Pool's columns as the Agent writes it -- `where` (text
column -> values) and `ranges` (number or date column -> [low, high]) -- read
one way for find_measurements and save_selection (mcp-tools §1.352).

A column the project does not know is refused by the check the window uses
before a computation (`resolve_unknown_columns`, #1147), so the Agent can
never store a selection the app would then refuse to compute over.
"""

import datetime
from typing import Any, Dict, List, Mapping, Optional, Tuple

from core.measurement_selection import MODE_QUERY, MeasurementSelection
from selection.measurement_selection import resolve_unknown_columns
from view_models.agent_tools import DESCRIBE, DESCRIBE_FIELD, KIND_DATE

from ._pool_columns import is_text_column, resolve_pool_columns
from ._tool_call import build_invalid_argument


def resolve_selection_rule(arguments: Mapping[str, Any], schema: Mapping[str, Any], written: str,
                           ) -> Tuple[Dict[str, Tuple[str, ...]], Dict[str, Tuple[Any, Any]]]:
    """
    `where` and `ranges` of `arguments` as a query selection's column values
    and ranges, in the bounds the core compares (floats, ISO date text), or
    an `invalid_argument` naming what is wrong. `written` is the project as
    the Agent wrote it.
    """
    where = dict(arguments.get("where") or {})
    ranges = dict(arguments.get("ranges") or {})
    for key, values in where.items():
        _refuse_bad_values(key, values, written)
    for key, bounds in ranges.items():
        if not isinstance(bounds, list) or len(bounds) != 2:
            raise build_invalid_argument(written, f"The range of '{key}' must be [low, high].",
                                         f'Send `ranges` as {{"{key}": [low, high]}}.')
    columns = resolve_pool_columns(schema)
    texts = [column.key for column in columns if is_text_column(column)]
    kinds = {column.key: column.kind for column in columns if not is_text_column(column)}
    rule = MeasurementSelection(mode=MODE_QUERY, column_values=where,
                                ranges={key: tuple(bounds) for key, bounds in ranges.items()})
    unknown = resolve_unknown_columns(rule, schema)
    if unknown:
        # The keys the argument naming the first unknown column could take.
        argument = "where" if unknown[0] in where else "ranges"
        raise build_invalid_argument(
            written, f"`{argument}` names column(s) the project does not know: {', '.join(unknown)}.",
            _VALID_KEYS_STEP, valid=texts if argument == "where" else list(kinds))
    for key in where:
        _refuse_wrong_kind(key, texts, "where", "text", written)
    checked_ranges = {}
    for key, bounds in ranges.items():
        _refuse_wrong_kind(key, list(kinds), "ranges", "number or date", written)
        dates = kinds[key] == KIND_DATE
        parsed = _parse_bounds(bounds, dates)
        if parsed is None:
            shape = '["YYYY-MM-DD", "YYYY-MM-DD"]' if dates else "[low, high] as numbers"
            raise build_invalid_argument(written, f"The range of '{key}' must be {shape}, low first.",
                                         f'Send `ranges` as {{"{key}": {shape}}}.')
        checked_ranges[key] = parsed
    return {key: tuple(values) for key, values in where.items()}, checked_ranges


def _refuse_bad_values(key: str, values: Any, written: str) -> None:
    if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
        raise build_invalid_argument(written, f"The values of '{key}' in `where` must be a list of strings.",
                                     f'Send `where` as {{"{key}": ["value", ...]}}.')
    if not values:
        # The Filter's rule: an empty pick matches nothing, which no rule means.
        raise build_invalid_argument(
            written, f"The values of '{key}' in `where` are empty, which matches nothing.",
            f"Name at least one value, or leave '{key}' out to not match by it.")


def _parse_bounds(bounds: List[Any], dates: bool) -> Optional[Tuple[Any, Any]]:
    """[low, high] as the core compares them, or None when they are not two such bounds, low first."""
    if dates:
        try:
            low, high = (datetime.date.fromisoformat(bound).isoformat() for bound in bounds)
        except (TypeError, ValueError):
            return None
        return (low, high) if low <= high else None
    if not all(isinstance(bound, (int, float)) and not isinstance(bound, bool) for bound in bounds):
        return None
    number_low, number_high = (float(bound) for bound in bounds)
    return (number_low, number_high) if number_low <= number_high else None


_VALID_KEYS_STEP = (f'Use one of the valid keys; {DESCRIBE}(what="{DESCRIBE_FIELD}", '
                    f"name=<key>) gives a column's kind and values.")


def _refuse_wrong_kind(key: str, keys: List[str], argument: str, kind: str, written: str) -> None:
    if key not in keys:
        raise build_invalid_argument(
            written, f"`{argument}` cannot name the column '{key}': it is not a {kind} column of the "
                     f"Data Pool.", _VALID_KEYS_STEP, valid=keys)
