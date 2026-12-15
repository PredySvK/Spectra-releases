# =====================================================================
# FILE: signal_processing/evaluation/__init__.py
# =====================================================================
"""
Evaluation: pulling Single values out of a set of curves.

No Qt, no app_context (tests/test_architecture.py enforces it) -- an
Evaluation is a function of blocks and identities, so it runs the same way
from a dock adapter today as from a future workflow runner.
"""

from signal_processing.evaluation.dominant_orders_eval import (
    DEFAULT_MIN_ORDER_DISTANCE, DEFAULT_ORDER_MAX, DEFAULT_ORDER_MIN, DEFAULT_ORDER_RESOLUTION,
    DEFAULT_N as DEFAULT_DOMINANT_N, OrderEnvelope, build_order_envelope, detect_from_order_envelope,
    join_order_envelopes, rank_dominant_rows,
)
from signal_processing.evaluation.registry import EvaluationSpec, EVALUATIONS
from signal_processing.evaluation.resolved_range import resolve_resolved_range_start
from signal_processing.evaluation.runner import evaluate
from signal_processing.evaluation.topn_eval import DEFAULT_MIN_PROMINENCE_DB, DEFAULT_N
from signal_processing.evaluation.typed_orders_eval import DEFAULT_ORDER_WIDTH, order_rows_from_spectrogram

__all__ = [
    "EvaluationSpec", "EVALUATIONS", "evaluate",
    "DEFAULT_N", "DEFAULT_MIN_PROMINENCE_DB", "DEFAULT_DOMINANT_N", "DEFAULT_ORDER_MIN", "DEFAULT_ORDER_MAX",
    "DEFAULT_MIN_ORDER_DISTANCE", "DEFAULT_ORDER_RESOLUTION", "DEFAULT_ORDER_WIDTH",
    "OrderEnvelope", "build_order_envelope", "join_order_envelopes", "detect_from_order_envelope",
    "order_rows_from_spectrogram", "rank_dominant_rows", "resolve_resolved_range_start",
]
