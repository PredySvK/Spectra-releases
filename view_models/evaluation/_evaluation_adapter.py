# =====================================================================
# FILE: view_models/evaluation/_evaluation_adapter.py
# =====================================================================
"""
Turns already-selected graph items into the (block, identity) pairs
signal_processing.evaluation.runner.evaluate runs over -- the dock-free half
of the dock adapter ADR §1.64 point 3 asks for (issue #184). Takes
`items`/`sources_by_path`/`result_set_labels`/`schema` a caller already has,
never a `dock` or `app_context` -- so Evaluation curve collection works from
any batch of items, not only a focused dock (#148 Testing Decisions, Miesto
3b). `resolve_evaluation_curves` picks those items from a graph's content --
its visible curves and its Shown spectrogram -- and calls straight through.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from core.block_kinds import KIND_ORDER_CUT, KIND_ORDER_RESIDUAL, KIND_OVERALL_LEVEL, PARAM_F_START, PARAM_F_STOP, PARAM_ORDER
from core.data_block import NVHDataBlock
from core.evaluation import CurveBand, CurveIdentity, CurveOrder, CurveResidual, OrderOrBand
from core.filter_card_config import (
    COLUMN_CHANNEL, COLUMN_DIRECTION, COLUMN_FILE_NAME, COLUMN_PARAMETER_SET, COLUMN_RESULT_SET,
)
from view_models.curve_metadata import build_curve_metadata
from view_models.plot import GraphContent, Spectrogram, Trace
from view_models.trace_filter import ItemHeader


def resolve_evaluation_curves(
    content: GraphContent,
    sources_by_path: Dict[str, Any],
    result_set_labels: Dict[str, str],
    schema: Mapping[str, Dict[str, Any]],
    *,
    respect_trace_filter: bool = True,
) -> List[Tuple[NVHDataBlock, CurveIdentity]]:
    """The Evaluation card's one path from a graph to Evaluation input (ADR
    §1.64 point 3): every visible curve that carries a block, and the Shown
    spectrogram once its values are read -- the one spectrogram Evaluation
    takes, the held others are only references (#1208) --, regardless of
    kind. ``runner.evaluate`` decides which of them the chosen Evaluation
    accepts, so a graph with no supported curves still comes back as an
    empty table rather than an empty list here.

    `respect_trace_filter` picks which of the content's two visibility
    methods to read: `visible_traces()` (Trace filter mask applied, the
    default) or `all_traces()` (mask skipped, Axis frame fit and third-axis
    drop still applied) -- the "Respect Trace filter" toggle, issue #136.
    The Shown spectrogram is always one the Trace filter lets through.
    """
    traces = content.visible_traces() if respect_trace_filter else content.all_traces()
    items: List[Any] = list(traces)
    shown = _shown_spectrogram_with_values(content)
    if shown is not None:
        items.append(shown)
    return curve_identities_for_items(items, sources_by_path, result_set_labels, schema)


def _shown_spectrogram_with_values(content: GraphContent) -> Optional[Spectrogram]:
    """The graph's Shown spectrogram once its values are read; None while
    it shows none or its values are still on their way."""
    shown = content.shown_spectrogram
    return shown if shown is not None and shown.holds_values else None


def curve_identities_for_items(
    items: Sequence[Union[Trace, ItemHeader]],
    sources_by_path: Dict[str, Any],
    result_set_labels: Dict[str, str],
    schema: Mapping[str, Dict[str, Any]],
) -> List[Tuple[NVHDataBlock, CurveIdentity]]:
    """The dock-free core of the Evaluation card's path from graph items to
    Evaluation input: drawn traces and the header of a spectrogram, through the
    one identity of a graph item (dock §1.378 b.8). Returns every item that
    carries a block, paired with the CurveIdentity `runner.evaluate` groups curves by -- which of them the
    chosen Evaluation actually accepts is decided there, so a caller with no
    supported curves still gets back an empty list rather than an error here.

    Knows nothing about a dock or an `AppContext`: `sources_by_path`,
    `result_set_labels`, and `schema` are plain lookups the caller already
    has (from a `ProjectSession`, a batch run, or built by hand in a test).
    """
    held = [item for item in items if item.block is not None]
    if not held:
        return []

    records = build_curve_metadata(held, sources_by_path, result_set_labels, schema or {})

    curves = []
    for item, record in zip(held, records, strict=True):
        block = item.block
        curve_identity = CurveIdentity(
            channel=record.get(COLUMN_CHANNEL, ""),
            direction=record.get(COLUMN_DIRECTION, ""),
            measurement=record.get(COLUMN_FILE_NAME, ""),
            source=record[COLUMN_RESULT_SET],
            parameter_set=record.get(COLUMN_PARAMETER_SET, ""),
            order_or_band=_order_or_band(block),
            curve_metadata=record,
        )
        curves.append((block, curve_identity))
    return curves


def _order_or_band(block: NVHDataBlock) -> OrderOrBand:
    if block.kind == KIND_ORDER_CUT:
        order = block.provenance.params.get(PARAM_ORDER)
        return CurveOrder(float(order)) if order is not None else None
    if block.kind == KIND_OVERALL_LEVEL:
        f_start = block.provenance.params.get(PARAM_F_START)
        f_stop = block.provenance.params.get(PARAM_F_STOP)
        if f_start is None:
            return None
        return CurveBand(float(f_start), float(f_stop) if f_stop is not None else None)
    if block.kind == KIND_ORDER_RESIDUAL:
        # Its band is always the Overall Level default, so the
        # name alone tells it apart, as in the plot legend.
        return CurveResidual()
    return None
