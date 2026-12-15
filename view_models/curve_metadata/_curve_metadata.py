"""The Curve metadata record of a batch of traces."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

from core.filter_card_config import (
    COLUMN_ANALYSIS_TYPE, COLUMN_CHANNEL, COLUMN_CHANNEL_TYPE,
    COLUMN_DATA_POOL_LABEL, COLUMN_DIRECTION, COLUMN_FILE_NAME,
    COLUMN_ORDER, COLUMN_PARAMETER_SET, COLUMN_RESULT_SET,
)
from selection.parameter_sets import parameter_sets_from_traces
from selection.trace_filter import resolve_curve_value
from view_models.plot import Trace
from view_models.trace_filter import identity_for_item

_BUILTIN_COLUMNS = (
    COLUMN_RESULT_SET, COLUMN_CHANNEL, COLUMN_DIRECTION, COLUMN_CHANNEL_TYPE, COLUMN_FILE_NAME,
    COLUMN_DATA_POOL_LABEL, COLUMN_ANALYSIS_TYPE, COLUMN_ORDER, COLUMN_PARAMETER_SET,
)


def build_curve_metadata(
    traces: Sequence[Trace],
    sources_by_path: Dict[str, Any],
    result_set_labels: Dict[str, str],
    schema: Mapping[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """One record per trace, in the order of `traces`: ``{column key: typed value}``.

    Keys are the Filter card column keys (built-ins and every schema field,
    whether or not the field is offered as a filter). A column the curve has no
    value for is absent. Each value is the one the Filter judges the curve by
    (`resolve_curve_value`, filter-card §1.374); Parameter Set is numbered
    among this batch's own curves.
    """
    identities = [identity_for_item(trace, sources_by_path, result_set_labels) for trace in traces]
    parameter_sets = tuple(parameter_sets_from_traces(identities))
    fields = dict(schema)
    keys = _BUILTIN_COLUMNS + tuple(fields)

    records: List[Dict[str, Any]] = []
    for identity in identities:
        values = ((key, resolve_curve_value(identity, key, fields, parameter_sets)) for key in keys)
        records.append({key: value for key, value in values if value is not None})
    return records
