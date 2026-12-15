# =====================================================================
# FILE: selection/trace_filter/_card_cardinalities.py
# =====================================================================
"""
One resolver for a card's "(N)" counts and "cannot narrow" verdicts.

Configure Filters shows a count next to every column, including columns the
card does not carry yet, so the counts cover all columns while the panel's
facets cover the card's own. Both are views of one Facet universe
(filter-card §1.371), so a count cannot drift from the facet it describes.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

from core.filter_card_config import BUILTIN_COLUMN_KEYS
from selection.field_offer import active_schema_fields
from selection.source_facets import FieldCardinality
from ._facet_universe import FacetUniverse


@dataclass(frozen=True)
class CardCardinalities:
    """Counts for every schema field (`schema_fields`) and every built-in
    Identity / Calculated column (`builtins`), keyed by column key."""
    schema_fields: Dict[str, FieldCardinality]
    builtins: Dict[str, FieldCardinality]


def resolve_card_cardinalities(universe: FacetUniverse) -> CardCardinalities:
    """The count view of `universe` for every active schema field and every
    built-in column."""
    return CardCardinalities(
        schema_fields={key: universe.count(key) for key in active_schema_fields(universe.schema)},
        builtins={key: universe.count(key) for key in sorted(BUILTIN_COLUMN_KEYS)},
    )
