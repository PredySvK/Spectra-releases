"""
Where a reopened tab's or a recomputed channel's curves go (#1058, #1062):
which of its channel's curves a curve is (``_curve_slot``), the pens a saved
tab writes and reads back by it, and what an open ``replacing_channel`` or
``placing`` block of ``GraphContent`` holds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional

from core.block_kinds import PARAM_ORDER

from ._plot_model import Trace


def _curve_slot(trace: Trace) -> tuple:
    """Which of its channel's curves ``trace`` is: its block kind and its
    order -- an order-tracking run draws a cut per order plus an Overall Level
    and a Residual of the same channel. A saved tab files a curve's
    pen under it (``build_pen_records``)."""
    order = (trace.compute_spec or {}).get(PARAM_ORDER)
    return getattr(trace.block, "kind", None), None if order is None else float(order)


def build_pen_records(traces: Iterable[Trace]) -> List[Dict[str, Any]]:
    """The pens of one channel's curves as a saved tab writes them: per curve its
    ``_curve_slot`` and carousel slot."""
    records = []
    for trace in traces:
        kind, order = _curve_slot(trace)
        records.append({"block_kind": kind, "order": order, "slot": trace.pen.slot})
    return records


def resolve_saved_pens(records: Optional[Iterable[Mapping[str, Any]]]) -> Optional[Dict[tuple, Optional[int]]]:
    """``build_pen_records`` back as ``placing`` takes them; None for none saved
    (a project saved before #1062) or records it cannot read."""
    if not records:
        return None
    try:
        return {
            (record.get("block_kind"), None if record.get("order") is None else float(record["order"])):
                None if record.get("slot") is None else int(record["slot"])
            for record in records
        }
    except (AttributeError, TypeError, ValueError):
        return None


@dataclass
class _Replacement:
    """What an open ``replacing_channel`` block may still replace: the
    channel's held curves by ``_curve_slot``; ``first`` is the graph's first
    curve when the block began, so its end knows whether another one became first."""

    held: Dict[tuple, Trace]
    first: Optional[Trace] = None

    def take(self, trace: Trace) -> Optional[Trace]:
        return self.held.pop(_curve_slot(trace), None)


@dataclass(frozen=True)
class _Placing:
    """What an open ``placing`` block puts its curves at: the channel's saved
    ``place`` in the legend and its saved pens by ``_curve_slot`` -- a slot;
    a curve with none saved, or None (the first channel of a project saved
    before #1072), keeps the next free one. ``shown`` says whether the tab was
    saved showing the channel's spectrogram (§1.380 b.2); None -- a project
    saved before #1200 -- shows the channel saved last."""

    place: int
    pens: Optional[Mapping[tuple, Optional[int]]]
    shown: Optional[bool] = None
