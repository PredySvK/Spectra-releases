"""
The Facet universe of one Filter card (CONTEXT.md): the curves and
measurements its offered values and its "(N)" counts are both read from
(filter-card §1.371).

A Global card's universe is the whole Data Pool, plus the open graphs and the
Result Pool for Order, Analysis type and Parameter Set (§1.36). A Local card's
is the focused graph's curves and their measurements (§1.33). The one
Local/Global split of the Filter panel lives here, once: every column is read
into `ColumnValues`, and `offer` / `count` are two views of the same values, so
a "(N)" cannot drift from the checkboxes it describes.

A column is read the first time someone asks for it: the panel asks only for
its card's columns, Configure Filters for every one.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core.filter_card_config import (
    COLUMN_ANALYSIS_TYPE, COLUMN_CHANNEL, COLUMN_ORDER, COLUMN_PARAMETER_SET, RANGE_KINDS,
)
from core.project_model import is_channel_layer
from selection.parameter_sets import ParameterSet, parameter_sets_from_traces
from selection.source_facets import (
    ColumnValues, FieldCardinality, build_order_facet, channel_identity_sort_key,
    field_cardinality, field_kind, pool_column_values, with_empty_row,
)
from ._curve_value import IDENTITY_FACET_ATTR, resolve_curve_value
from ._trace_filter import (
    TraceIdentity, _read_metadata_field, global_parameter_sets, traces_without_parameter_set,
)


class FacetUniverse:
    """
    One Filter card's Facet universe, read column by column on demand.

    - `scope`: "global" reads the Data Pool (`pool_sources`, the project's
      result sets) and the open graphs (`open_dock_identities`); anything else
      is Local and reads only `focused_identities`.
    - The identities are each graph's curves resolved once by the caller via
      `identity_for_item` (ticket #166); this reads only the identity.

    `identities` are the drawn curves this card gates -- the open graphs' for
    Global, the focused graph's for Local -- for greying a dead value (#117).
    """

    def __init__(self, scope: str, schema: Dict[str, Dict[str, Any]], *, project,
                 pool_sources: Iterable, focused_identities: List[TraceIdentity],
                 open_dock_identities: List[TraceIdentity]):
        self.schema = schema
        if scope == "global":
            self.identities = list(open_dock_identities)
            self.pool_label = "the pool"
            sources = list(pool_sources)
            result_sets = list(project.result_sets)
            self._read: Callable[[str], ColumnValues] = (
                lambda key: self._global_values(key, sources, result_sets))
            self._read_parameter_sets: Callable[[], List[ParameterSet]] = (
                lambda: global_parameter_sets(project, self.identities))
        else:
            self.identities = list(focused_identities)
            self.pool_label = "this graph"
            self._read = self._local_values
            self._read_parameter_sets = lambda: parameter_sets_from_traces(self.identities)
        self._values: Dict[str, ColumnValues] = {}
        self._parameter_sets: Optional[List[ParameterSet]] = None

    # --- the two views ---------------------------------------------------------

    def offer(self, key: str) -> Any:
        """
        The values a card offers for column `key`: the sorted real values plus
        an "(Empty)" row when one entry has none -- empty when there
        is no real value. Channel is the sorted channel identities, never
        "(Empty)"; Parameter Set is its `ParameterSet` list (its "(Empty)" is
        `parameter_set_has_empty`); a ranged field is its (lo, hi) span, or None.
        """
        if key == COLUMN_PARAMETER_SET:
            return self.parameter_sets()
        values = self.values(key).values
        real = {value for value in values if value is not None}
        if self._is_ranged(key):
            return (min(real), max(real)) if real else None
        if key == COLUMN_CHANNEL:
            return sorted(real, key=channel_identity_sort_key)
        return with_empty_row(sorted(real), None in values)

    def count(self, key: str) -> FieldCardinality:
        """
        Column `key`'s "(N)" -- its real values, never "(Empty)" -- and the
        reason it cannot narrow, if any (§1.32, filter-card §1.371). One value
        beside an "(Empty)" row can narrow: unchecking "(Empty)" hides the
        entries without a value, so that column is not greyed.
        """
        column = self.values(key)
        cardinality = field_cardinality(column.values, per_measurement=column.per_measurement,
                                        pool_label=self.pool_label)
        if cardinality.distinct_count == 1 and self._offers_empty(key):
            return FieldCardinality(1, None)
        return cardinality

    def parameter_sets(self) -> List[ParameterSet]:
        """The Parameter Sets this universe offers: the project's plus the open
        graphs' own for Global (§1.36), the focused graph's for Local."""
        if self._parameter_sets is None:
            self._parameter_sets = self._read_parameter_sets()
        return self._parameter_sets

    def parameter_set_has_empty(self) -> bool:
        """Whether a drawn curve resolves to none of `parameter_sets` -- the
        Parameter Set "(Empty)" row."""
        return traces_without_parameter_set(self.identities, self.parameter_sets())

    def values(self, key: str) -> ColumnValues:
        """Column `key` read across this universe, once."""
        if key not in self._values:
            if key == COLUMN_PARAMETER_SET:
                self._values[key] = ColumnValues(
                    tuple(parameter_set.label for parameter_set in self.parameter_sets()))
            else:
                self._values[key] = self._read(key)
        return self._values[key]

    def _offers_empty(self, key: str) -> bool:
        """Whether the offer of `key` carries an "(Empty)" row -- a
        range and Channel never do."""
        if key == COLUMN_PARAMETER_SET:
            return self.parameter_set_has_empty()
        if key == COLUMN_CHANNEL or self._is_ranged(key):
            return False
        return None in self.values(key).values

    def _is_ranged(self, key: str) -> bool:
        config = self.schema.get(key)
        return config is not None and field_kind(config) in RANGE_KINDS

    # --- reading a column ------------------------------------------------------

    def _global_values(self, key: str, sources: List, result_sets: List) -> ColumnValues:
        """A Global column: Order and Analysis type are the open graphs' curves
        and the Result Pool together (§1.36) -- only a drawn curve can lack one;
        every other column is the Data Pool's."""
        if key == COLUMN_ORDER:
            drawn = tuple(identity.order for identity in self.identities)
            return ColumnValues(drawn + tuple(build_order_facet(result_sets)))
        if key == COLUMN_ANALYSIS_TYPE:
            drawn = tuple(identity.result_kind for identity in self.identities)
            return ColumnValues(drawn + tuple(ref.kind for ref in result_sets if ref.kind))
        return pool_column_values(sources, result_sets, key, self.schema)

    def _local_values(self, key: str) -> ColumnValues:
        """A Local column, read off the focused graph's curves as the mask reads
        them and the Cursor Box shows them. A file-level
        schema field counts once per measurement, so "unique per measurement"
        keeps its meaning."""
        identities = self.identities
        if key == COLUMN_CHANNEL:
            return ColumnValues(tuple(identity.channel_identity for identity in identities))
        if key == COLUMN_ORDER:
            return ColumnValues(tuple(identity.order for identity in identities))
        if key == COLUMN_ANALYSIS_TYPE:
            return ColumnValues(tuple(identity.result_kind for identity in identities))
        if key in IDENTITY_FACET_ATTR:
            return ColumnValues(tuple(resolve_curve_value(identity, key, self.schema)
                                      for identity in identities))
        config = self.schema.get(key)
        if config is None:
            return ColumnValues(())
        ranged = self._is_ranged(key)

        def read(identity: TraceIdentity) -> Optional[Any]:
            if ranged:
                return resolve_curve_value(identity, key, self.schema)
            return _read_metadata_field(identity, key, self.schema)

        curves = [(identity, identity.source) for identity in identities
                  if identity.source is not None]
        sourceless: Tuple[Any, ...] = (None,) if len(curves) < len(identities) else ()
        if is_channel_layer(config):
            return ColumnValues(tuple(read(identity) for identity, _ in curves)
                                + sourceless)
        per_source = {source.id: read(identity) for identity, source in curves}
        return ColumnValues(tuple(per_source.values()) + sourceless, per_measurement=True)
