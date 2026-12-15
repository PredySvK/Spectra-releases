# =====================================================================
# FILE: view_models/trace_filter/_trace_identity.py
# =====================================================================
"""
Turning one graph item -- a drawn Trace, or the header of a spectrogram or a
stored curve -- into the TraceIdentity a filter facet, adoption and
Evaluation are built from (`selection.trace_filter.TraceIdentity`), plus the parameter-set
signature reading straight off a Trace's own compute_spec.

Lives in ``view_models/trace_filter`` (Floor 3: presentation state, no Qt).
Qt-free, unit-testable without a QApplication.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from core.block_kinds import KIND_ORDER_RESIDUAL, KINDS, PARAM_ORDER, STEP_READ
from core.curve_recipe import resolve_curve_recipe
from core.data_block import BlockHeader, NVHDataBlock
from core.project_model import SourceEntry
from view_models.plot import Trace, build_compute_spec
from io_modules.item_location import ResultSetItem
from io_modules.measurement_files import canonical_path
from selection.channel_identity import split_channel_base_and_direction
from selection.parameter_sets import parameter_signature
from selection.source_facets import resolve_channel_type
from selection.trace_filter import Signature, TraceIdentity, identities_match

# A graph item's block: with values, or only its header (results §1.379).
ItemBlock = Union[NVHDataBlock, BlockHeader]

# x_quantity -> kind, for the one-axis (curve-shaped) kinds with an
# unambiguous (single) axis quantity -- a spectrogram's two axes never reach a
# Trace (ARCHITECTURE_DECISIONS §1.30, result_content._is_comparable_kind
# already excludes it upstream). Kinds with alternative quantities (e.g.
# overall_level's "rpm|time") cannot be uniquely reverse-mapped from
# x_quantity alone, so they are excluded here and resolve their kind from
# trace.block. A Residual shares rpm with order_cut and always
# carries its block, so it is excluded too and rpm stays
# order_cut. Built once at import time rather than listed by hand, so a new
# curve-shaped kind in core.block_kinds needs no second edit here.
KIND_BY_X_QUANTITY: Dict[str, str] = {
    quantity: kind
    for kind, spec in KINDS.items()
    if kind != KIND_ORDER_RESIDUAL
    and len(spec.axis_quantities) == 1 and "|" not in (quantity := spec.axis_quantities[0])
}


@dataclass(frozen=True)
class ItemHeader:
    """
    What a graph item's identity is read from when no Trace carries it -- a
    spectrogram, a curve read off a Result set: its block, with or without
    values (an NVHDataBlock or a BlockHeader), the Result set holding it and
    its metadata reference. The fields are the ones a Trace carries under
    the same names, so `identity_for_item` reads either (dock §1.378 b.8).
    """
    block: ItemBlock
    channel_name: str
    channel_type: str
    file_name: str
    x_quantity: str
    compute_spec: Optional[Dict[str, Any]]
    result_set_id: str = ""
    meta_ref: Optional[Mapping[str, Any]] = None


def build_item_header(block: ItemBlock, result_set_id: str = "",
                      meta_ref: Optional[Mapping[str, Any]] = None,
                      channel_name: str = "") -> ItemHeader:
    """
    The header of the item `block` is, its values read or not. Without a
    `meta_ref` the block's own source names its measurement and channel
    index; without a `channel_name` its source names the channel.
    """
    if meta_ref is None:
        own: Dict[str, Any] = {}
        if block.source.file_path:
            own["file_path"] = block.source.file_path
        if block.source.channel_index >= 0:
            own["channel_index"] = block.source.channel_index
        meta_ref = own
    return ItemHeader(
        block=block, channel_name=channel_name or block.source.channel_name,
        channel_type=block.channel_type, file_name=block.source.file_name,
        x_quantity=block.axes[0].quantity if block.axes else "",
        compute_spec=build_compute_spec(block), result_set_id=result_set_id,
        meta_ref=meta_ref or None,
    )


def build_stored_curve_header(curve: ResultSetItem) -> ItemHeader:
    """
    The header of a curve read off a result set (io_modules.item_location's
    read_result_set_items, its ``source_path`` already filled in by
    orchestration.result_sets.resolve_stored_item) -- what lets it be
    compared against the curves a graph already holds (#116).
    """
    return build_item_header(curve.block, result_set_id=curve.result_set_id,
                             meta_ref=curve.meta, channel_name=curve.channel_name)


def identity_for_item(item: Union[Trace, ItemHeader], sources_by_path: Dict[str, SourceEntry],
                      result_set_labels: Optional[Dict[str, str]] = None) -> TraceIdentity:
    """
    The TraceIdentity of one graph item -- a drawn Trace, or the ItemHeader of
    a spectrogram or a stored curve, held with its values or as a reference
    only: the one identity the Trace filter, adoption and Evaluation key on
    (dock §1.378 b.8).

    `source` is None both for an item with no meta_ref (a manually dropped
    live channel never wrote one) and for one whose meta_ref names a file the
    project no longer knows -- trace_matches treats the two the same way.

    `result_set_labels` (id -> display label) resolves the Result set Identity
    facet's value; without it (or for a curve with no result-set origin) the
    label is None and the curve reads `Live` (`resolve_curve_value`, §1.374).
    """
    channel_identity = split_channel_base_and_direction(item.channel_name)

    order = _order_from(item.compute_spec)

    source: Optional[SourceEntry] = None
    meta_ref = item.meta_ref or {}
    # `source_path`: a result-set curve's measurement, which never says `file_path`.
    file_path = meta_ref.get("file_path") or meta_ref.get("source_path")
    if file_path:
        source = sources_by_path.get(canonical_path(file_path))

    block = item.block
    block_kind = getattr(block, "kind", None) if block is not None else None
    result_kind = block_kind if block_kind is not None else (
        KIND_BY_X_QUANTITY.get(item.x_quantity) if item.x_quantity else None
    )
    parameter_sig = _parameter_signature_of(block, result_kind, item.compute_spec)

    direction = channel_identity[1] or None
    channel_index = _channel_index_from(meta_ref.get("channel_index"))
    channel_type = resolve_channel_type(source, channel_identity, item.channel_type, channel_index)
    # A curve whose file the project does not know still names it (§1.374).
    file_name = source.relpath if source is not None else (item.file_name or None)
    data_pool_label = (source.setup_label or None) if source is not None else None
    result_set_label = None
    if item.result_set_id and result_set_labels:
        result_set_label = result_set_labels.get(item.result_set_id)

    return TraceIdentity(channel_identity=channel_identity, order=order, source=source,
                         result_kind=result_kind, parameter_signature=parameter_sig,
                         direction=direction, channel_type=channel_type, file_name=file_name,
                         data_pool_label=data_pool_label, result_set_label=result_set_label,
                         compute_spec=item.compute_spec,
                         channel_index=channel_index,
                         curve_recipe=resolve_curve_recipe(block))


def resolve_stored_curves_already_held(
    curves: Sequence[Any], traces: Sequence[Any],
    sources_by_path: Dict[str, SourceEntry],
) -> Tuple[List[Tuple[Any, Any]], List[Any]]:
    """
    Splits `curves`, the items read off one result set, by whether the graph
    holding `traces` already holds them: returns ((held item, the stored item
    it is the same as) pairs, the items still to be held). The one adoption
    match for both item shapes (dock §1.378 b.8): a stored curve is a
    ``ResultSetItem`` that already names its measurement
    (``resolve_stored_item``), a stored spectrogram a ``Spectrogram`` held
    against the graph's spectrograms.
    Only an item no result set claims yet -- a live compute, a dropped
    channel, a curve off a measurement -- can be the same one, and
    each answers for one stored item at most (#116).
    """
    unclaimed = [
        (trace, identity_for_item(trace, sources_by_path))
        for trace in traces if not trace.result_set_id
    ]
    held: List[Tuple[Any, Any]] = []
    to_draw: List[Any] = []
    for curve in curves:
        header = build_stored_curve_header(curve) if isinstance(curve, ResultSetItem) else curve
        stored = identity_for_item(header, sources_by_path)
        match = next((i for i, (_, identity) in enumerate(unclaimed)
                      if identities_match(identity, stored)), None)
        if match is None:
            to_draw.append(curve)
        else:
            held.append((unclaimed.pop(match)[0], curve))
    return held, to_draw


def resolve_set_curve_same_as(
    live: Trace, traces: Sequence[Trace], sources_by_path: Dict[str, SourceEntry],
) -> Optional[Trace]:
    """
    The curve among `traces` that only a result set holds and that is the same
    curve as `live`, a curve just computed live -- the reverse of
    `resolve_stored_curves_already_held`, for a live curve landing after the set
    it belongs to. None when no such curve is held (#923).
    """
    set_curves = [trace for trace in traces if trace.is_set_only and trace is not live]
    if not set_curves:
        return None
    wanted = identity_for_item(live, sources_by_path)
    return next((trace for trace in set_curves
                 if identities_match(identity_for_item(trace, sources_by_path), wanted)), None)


def _is_imported(block: Any) -> bool:
    """Whether `block`, a result block, is an Imported result: computed by
    another tool, so it has no curve recipe and belongs to no Parameter Set
    (#813)."""
    provenance = getattr(block, "provenance", None)
    return provenance is not None and provenance.step == STEP_READ


def _parameter_signature_of(block: Any, result_kind: Optional[str],
                            compute_spec: Optional[Dict[str, Any]]) -> Optional[Signature]:
    """The Parameter Set signature of a curve computed from `block`: none for
    an Imported result, which no Parameter Set holds (#813). The one rule a
    drawn Trace and a curve read off a result set share, so the two can be
    the same curve (identities_match)."""
    return None if _is_imported(block) else trace_parameter_signature(result_kind, compute_spec)


def _channel_index_from(raw: Any) -> Optional[int]:
    """A channel index a curve states, or None for a missing or unset (negative) one."""
    return raw if isinstance(raw, int) and raw >= 0 else None


def _order_from(compute_spec: Optional[Dict[str, Any]]) -> Optional[float]:
    """The order a curve was cut at, or None for a curve that is not an order cut."""
    raw_order = (compute_spec or {}).get(PARAM_ORDER)
    return float(raw_order) if raw_order is not None else None


def trace_parameter_signature(result_kind: Optional[str], compute_spec: Optional[Dict[str, Any]]
                              ) -> Optional[Signature]:
    """
    What makes two traces' computations "the same settings" for the Parameter
    Set facet -- selection.parameter_sets.parameter_signature, read straight
    off a Trace's own compute_spec instead of a project-wide ResultSetRef (this
    dock may hold h5 curves that were never resolved back to one). PARAM_ORDER
    is stripped first: it is already its own facet (Order), and shape_signature
    only exempts "orders_to_extract" (the plural, project-side key), not the
    singular value a stored order-cut block actually carries.

    An empty compute_spec (a curve computed before the curve recipe) still
    gets the signature of its kind alone, so it keeps a Parameter Set until it
    is computed again; only a curve with no spec at all has none.
    """
    if not result_kind or compute_spec is None:
        return None
    params = {key: value for key, value in compute_spec.items() if key != PARAM_ORDER}
    return parameter_signature(result_kind, params)
