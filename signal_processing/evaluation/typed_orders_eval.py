# =====================================================================
# FILE: signal_processing/evaluation/typed_orders_eval.py
# =====================================================================
"""
Typed orders: the value of each user-typed
order on an rpm-tracked spectrogram, read straight off the spectrogram's own
canonical matrix through `order_cut.order_cut_from_spectrogram` rather than a
fresh cut from raw samples (§1.64 point 8's "why no raw data is needed") --
one row per requested order, dash ("--" in the table) when it falls entirely
above the file's Nyquist frequency or below the FFT's resolution, exactly
like Max (never a dropped row).

Each row is built by handing a synthetic order-cut block (the same shape
`result_blocks.build_order_cut_blocks` produces) to `extract_max` --
reusing Max's own edge/empty-curve handling instead of a second copy of it,
and giving the Evaluation table's Amplitude/Format/Units switches the same
NVHDataBlock.to_display_values path every other Evaluation row uses (ADR
§1.60/§1.61). The invariant this pins: the row's value and rpm equal
Order Tracking's Max over the same file, FFT, window, step and order width
(tests/test_evaluation_typed_orders.py) -- a spectrogram and an order cut
recipe already agree on canonical power for the same reason (ADR §1.58
point 6/8), so `order_cut_from_spectrogram` is the only place that invariant
could quietly slip.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Sequence, Tuple

import numpy as np

from core.block_kinds import KIND_SPECTROGRAM
from core.data_block import NVHDataBlock
from core.evaluation import CurveIdentity, CurveOrder, SingleValue
from signal_processing.dsp.order_cut import order_cut_from_spectrogram
from signal_processing.evaluation.max_eval import extract_max
from signal_processing.result_blocks import build_order_cut_block

# Same default as Order Tracking's own ribbon (core.dsp_configs.OrderTrackingConfig)
# -- a starting point for the widget, not read from it (ADR §1.64 point 8: the
# evaluation must be reproducible from its own parameters, not the ribbon's
# current, possibly-later-changed state).
DEFAULT_ORDER_WIDTH = 0.2


def is_rpm_spectrogram(block: NVHDataBlock) -> bool:
    """Only a spectrogram tracked against rpm has orders to read (ADR §1.64
    point 8) -- shared by every Evaluation that reads one."""
    return block.kind == KIND_SPECTROGRAM and block.axes[1].quantity == "rpm"


def extract_typed_orders(
    block: NVHDataBlock,
    identity: CurveIdentity,
    orders: Sequence[float] = (),
    order_width: float = DEFAULT_ORDER_WIDTH,
) -> Tuple[SingleValue, ...]:
    """Extraction on one curve. `block` must be a
    KIND_SPECTROGRAM tracked against rpm -- a time-tracked spectrogram (or
    any other block kind a dock might also be showing, point 3) gives no
    rows here, not an error; the panel shows its usual "no curves supported"
    message rather than a blank table for that case. An empty `orders` list
    (nothing typed yet) gives no rows either."""
    if not orders or not is_rpm_spectrogram(block):
        return ()
    return order_rows_from_spectrogram(block, identity, orders, order_width)


def spectrogram_window(block: NVHDataBlock) -> Tuple[str, int]:
    """The window type and FFT size an rpm spectrogram was computed with."""
    processing = block.processing
    if processing is None or processing.fft_size is None:
        raise ValueError("The spectrogram does not record the window and FFT size it was computed with.")
    return processing.window_type, processing.fft_size


def order_rows_from_spectrogram(
    block: NVHDataBlock,
    identity: CurveIdentity,
    orders: Sequence[float],
    order_width: float,
) -> Tuple[SingleValue, ...]:
    """The one value path from an rpm spectrogram and a list of orders to
    table rows, one per order in the given sequence. Typed orders and
    Dominant orders (#142) both end here, which is what makes a Dominant
    order's value equal the Typed orders row for the same order by
    construction."""
    tracking_axis = block.axes[1]
    frequencies = np.asarray(block.axes[0].values, dtype=np.float64)
    rpm_axis = np.asarray(tracking_axis.values, dtype=np.float64)
    # NVHDataBlock.spectrogram stores (frequency, z); the moving-band
    # integrator wants one row per rpm step.
    p_canon_matrix = np.asarray(block.values, dtype=np.float64).T
    window_type, fft_size = spectrogram_window(block)

    order_cuts = order_cut_from_spectrogram(
        p_canon_matrix, frequencies, rpm_axis, list(orders), float(order_width),
        fft_size=fft_size, window_type=window_type,
    )

    rows = []
    for order in orders:
        # Name and unit match Order Tracking's own block (#669); only the
        # step differs, because this cut comes from the spectrogram.
        cut_block = build_order_cut_block(
            block, rpm_axis, float(order), order_cuts[float(order)],
            window_type=window_type, fft_size=fft_size, step="evaluation_typed_orders",
        )
        # Order width has no home of its own on the table (ADR "Order width
        # is visible in the table"), so it rides with the order.
        row_identity = replace(
            identity, order_or_band=CurveOrder(float(order), float(order_width)),
        )
        rows.append(extract_max(cut_block, row_identity))
    return tuple(rows)
