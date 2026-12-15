"""
The Resolved range of an order cut (CONTEXT.md, ADR evaluation §1.400): the
rows of its speed axis where the window's main lobe, converted to orders
(main lobe in Hz * 60 / rpm), spans at most one order. Below it the whole
orders lie closer than the FFT separates them, and the cut holds its
neighbours' leakage rather than its own order.

One rule, two users: every Evaluation of an order cut reads only these rows
(`resolve_evaluated_values`), and Dominant orders detection keeps the rows of
its order map by the same `resolve_rows_within_lobe`, at its own distance.
The limit does not depend on the order: every cut of one FFT, window and
sample rate shares it.
"""

from typing import Optional

import numpy as np

from core.block_kinds import KIND_ORDER_CUT
from core.data_block import NVHDataBlock
from signal_processing.dsp.steps.band_integration import measure_main_lobe_width_bins
from signal_processing.dsp.windows import generate_window

# How many orders the main lobe may span inside the Resolved range: the
# neighbouring whole orders then lie outside the cut's band. Half a lobe would
# leave the neighbour's centre on the band's edge.
RESOLVED_LOBE_ORDERS = 1.0


def compute_main_lobe_hz(window_type: str, fft_size: int, df: float) -> float:
    """The main lobe of `window_type` over `fft_size` samples, first null to
    first null, in Hz: one padded FFT, ~1 ms at FFT 4096."""
    window, _acf, _ecf, _enbw = generate_window(window_type, int(fft_size))
    return measure_main_lobe_width_bins(window) * df


def resolve_rows_within_lobe(rpm: np.ndarray, main_lobe_hz: float, lobe_orders: float) -> np.ndarray:
    """Which rows of `rpm` see a main lobe of `main_lobe_hz` span no more than
    `lobe_orders` orders; a row at rpm <= 0 never does."""
    rpm = np.asarray(rpm, dtype=np.float64)
    positive_rpm = np.where(rpm > 0.0, rpm, np.nan)
    with np.errstate(invalid="ignore"):
        return main_lobe_hz * 60.0 / positive_rpm <= lobe_orders  # NaN compares False


def _order_cut_main_lobe_hz(block: NVHDataBlock) -> Optional[float]:
    """The main lobe of the FFT an order cut was computed with, None when the
    block is no order cut or does not record its FFT size and sample rate (an
    imported order cut)."""
    processing = block.processing
    if block.kind != KIND_ORDER_CUT or processing is None or not processing.fft_size:
        return None
    dt = block.acquisition.dt
    if dt <= 0.0:
        return None
    return compute_main_lobe_hz(processing.window_type, processing.fft_size, 1.0 / (dt * processing.fft_size))


def resolve_resolved_range_rows(block: NVHDataBlock) -> Optional[np.ndarray]:
    """The rows of an order cut inside its Resolved range; None when it has no
    known one -- any other block kind, or an order cut whose FFT is not known."""
    main_lobe_hz = _order_cut_main_lobe_hz(block)
    if main_lobe_hz is None:
        return None
    return resolve_rows_within_lobe(block.primary_axis.values, main_lobe_hz, RESOLVED_LOBE_ORDERS)


def resolve_resolved_range_start(block: NVHDataBlock) -> Optional[float]:
    """The speed (rpm) an order cut's Resolved range starts at, None as for
    `resolve_resolved_range_rows`: where the main lobe spans exactly
    RESOLVED_LOBE_ORDERS."""
    main_lobe_hz = _order_cut_main_lobe_hz(block)
    if main_lobe_hz is None:
        return None
    return main_lobe_hz * 60.0 / RESOLVED_LOBE_ORDERS


def resolve_evaluated_values(block: NVHDataBlock, values: np.ndarray) -> np.ndarray:
    """`values` of `block` as an Evaluation reads them: NaN outside an order
    cut's Resolved range, unchanged for a block without one."""
    rows = resolve_resolved_range_rows(block)
    values = np.asarray(values, dtype=float)
    if rows is None:
        return values
    return np.where(rows, values, np.nan)
