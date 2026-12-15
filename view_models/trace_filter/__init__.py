"""
view_models.trace_filter -- Presentation-side conversion from a graph item to TraceIdentity.

Architecture:
- View-model floor (Floor 3): How should a graph item -- a drawn Trace, or the
  header of a spectrogram or a stored curve, with or without its values -- be
  translated into the TraceIdentity a filter facet, adoption or evaluation
  needs, without Qt?
- Item identity: identity_for_item (the one identity function, dock §1.378 b.8),
  ItemHeader, build_item_header, build_stored_curve_header,
  resolve_stored_curves_already_held, resolve_set_curve_same_as, trace_parameter_signature, KIND_BY_X_QUANTITY.

What does NOT belong here: Qt widgets or drawing calls (gui/), deciding what
runs (orchestration/), what project is currently open (session/), which
curves are filtered or grouped (selection/), or signal processing computation (signal_processing/).
"""

from ._trace_identity import (
    KIND_BY_X_QUANTITY,
    ItemHeader,
    build_item_header,
    build_stored_curve_header,
    identity_for_item,
    resolve_set_curve_same_as,
    resolve_stored_curves_already_held,
    trace_parameter_signature,
)

__all__ = [
    "KIND_BY_X_QUANTITY",
    "ItemHeader",
    "build_item_header",
    "build_stored_curve_header",
    "identity_for_item",
    "resolve_set_curve_same_as",
    "resolve_stored_curves_already_held",
    "trace_parameter_signature",
]
