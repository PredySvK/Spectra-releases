"""
selection.trace_filter -- TraceIdentity, gating rules, filter card resolution,
and panel facets for the selection floor.

Architecture:
- Selection floor: which subset of curves or measurements is relevant?
- TraceIdentity is a drawn Trace's identity resolved once up front.
- The value a curve has in one column, its Curve metadata -- what the Filter
  judges it by and the Cursor Box shows (resolve_curve_value, _curve_value.py,
  filter-card §1.374).
- OfferedFacets & trace_matches implement the §1.56 gating rules.
- Filter card configuration, defaults, and cardinalities (_filter_card.py).
- The Facet universe a card's offer and "(N)" counts are both read from
  (FacetUniverse, _facet_universe.py, filter-card §1.371).
- Panel facets resolution (ResolvedFacets) and render plan (PanelRender).
- The selection read as a Data Pool Column rule (resolve_pool_query, _pool_query.py).
- Every edit to one FilterSelection -- a value checked, a range bound moved,
  checks taken over (_selection_edit.py, ADR §1.172).

Does NOT import Qt, gui, orchestration, view_models, session, or io_modules.
"""

from ._curve_value import IDENTITY_FACET_ATTR, RESULT_SET_LIVE, resolve_curve_value
from ._trace_filter import (
    EMPTY_FACET_VALUE,
    GATING_FACETS,
    DefaultedChecks,
    Facet,
    OfferedFacets,
    Signature,
    TraceIdentity,
    facet_value_availability,
    format_result_kind,
    global_parameter_sets,
    identities_match,
    missing_range_value_fields,
    offering_from_facets,
    resolve_default_checks,
    selection_from_defaulted,
    trace_matches,
    traces_without_parameter_set,
)
from ._filter_card import (
    build_column_for_key,
    card_identity_facet_keys,
    card_metadata_keys,
    card_offers_channel,
    default_card_for_schema,
    resolve_card,
    user_default_column_keys,
)
from ._facet_universe import FacetUniverse
from ._card_cardinalities import (
    CardCardinalities,
    resolve_card_cardinalities,
)
from ._panel_facets import (
    PanelRender,
    ResolvedFacets,
    resolve_panel_facets,
    resolve_panel_render,
)
from ._pool_query import (
    resolve_pool_query,
)
from ._selection_edit import (
    resolve_value_checked,
    write_checks,
    write_range_bound,
    write_ranges,
    write_value_check,
)

__all__ = [
    "CardCardinalities",
    "FacetUniverse",
    "resolve_card_cardinalities",
    # TraceIdentity & gating
    "EMPTY_FACET_VALUE",
    "GATING_FACETS",
    "IDENTITY_FACET_ATTR",
    "RESULT_SET_LIVE",
    "resolve_curve_value",
    "DefaultedChecks",
    "Facet",
    "OfferedFacets",
    "Signature",
    "TraceIdentity",
    "facet_value_availability",
    "format_result_kind",
    "global_parameter_sets",
    "identities_match",
    "missing_range_value_fields",
    "offering_from_facets",
    "resolve_default_checks",
    "selection_from_defaulted",
    "trace_matches",
    "traces_without_parameter_set",
    # Filter card
    "build_column_for_key",
    "card_identity_facet_keys",
    "card_metadata_keys",
    "card_offers_channel",
    "default_card_for_schema",
    "resolve_card",
    "user_default_column_keys",
    # Panel facets & render
    "PanelRender",
    "ResolvedFacets",
    "resolve_panel_facets",
    "resolve_panel_render",
    # Data Pool Column rule
    "resolve_pool_query",
    # Edits to one Filter selection
    "resolve_value_checked",
    "write_checks",
    "write_range_bound",
    "write_ranges",
    "write_value_check",
]
