"""
The value one curve has in one Filter card column -- its Curve metadata
(CONTEXT.md) read a column at a time (filter-card §1.374, metadata §1.184).

The one rule the Filter (mask, Local offer, Local "(N)") and the Curve
metadata record behind the Cursor Box, Legend and Evaluation all read, so what
the Filter judges a curve by is what the Cursor Box shows.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from core.filter_card_config import (
    COLUMN_ANALYSIS_TYPE, COLUMN_CHANNEL, COLUMN_CHANNEL_TYPE, COLUMN_DATA_POOL_LABEL,
    COLUMN_DIRECTION, COLUMN_FILE_NAME, COLUMN_ORDER, COLUMN_PARAMETER_SET, COLUMN_RESULT_SET,
)
from selection.parameter_sets import ParameterSet, parameter_set_for_signature
from selection.source_facets import curve_field_value

if TYPE_CHECKING:
    from ._trace_filter import TraceIdentity

# The Result set of a curve that belongs to none: a value, not "(Empty)" --
# a live curve, even one a cache lookup filled from a saved set (§1.374).
RESULT_SET_LIVE = "Live"

# Which TraceIdentity attribute each built-in Identity facet column reads
# (§1.33). Channel keeps its own dedicated path (channel_identities); these
# five are the ones ticket #37 story 9 adds as live facets.
IDENTITY_FACET_ATTR: Dict[str, str] = {
    COLUMN_DIRECTION: "direction",
    COLUMN_CHANNEL_TYPE: "channel_type",
    COLUMN_FILE_NAME: "file_name",
    COLUMN_DATA_POOL_LABEL: "data_pool_label",
    COLUMN_RESULT_SET: "result_set_label",
}


def resolve_curve_value(identity: "TraceIdentity", key: str, schema: Dict[str, Dict[str, Any]],
                        parameter_sets: Tuple[ParameterSet, ...] = ()) -> Optional[Any]:
    """
    The typed value the curve behind `identity` has in column `key`, None when
    it has none (its "(Empty)").

    Channel is the base name (its direction is the Direction column); a schema
    field is the curve's own channel's value (`curve_field_value`); Parameter
    Set is the label of the one among `parameter_sets` the curve's settings
    match. A blank text is no value.
    """
    if key == COLUMN_RESULT_SET:
        return identity.result_set_label or RESULT_SET_LIVE
    if key == COLUMN_CHANNEL:
        value: Any = identity.channel_identity[0]
    elif key == COLUMN_ORDER:
        value = identity.order
    elif key == COLUMN_ANALYSIS_TYPE:
        value = identity.result_kind
    elif key == COLUMN_PARAMETER_SET:
        parameter_set = parameter_set_for_signature(identity.parameter_signature, parameter_sets)
        value = parameter_set.label if parameter_set is not None else None
    elif key in IDENTITY_FACET_ATTR:
        value = getattr(identity, IDENTITY_FACET_ATTR[key])
    elif identity.source is not None:
        value = curve_field_value(identity.source, schema, key, identity.channel_identity,
                                  identity.channel_index)
    else:
        value = None
    return None if value is None or value == "" else value
