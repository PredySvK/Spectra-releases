# =====================================================================
# FILE: signal_processing/evaluation/dominant_orders_eval.py
# =====================================================================
"""
Dominant orders:
the N orders of one rpm-tracked spectrogram with the highest maximum
amplitude anywhere along their order line.

Two halves, deliberately separate:

- **Detection** (swappable -- a later detector C slots in here): every row
  of the spectrogram is resampled from Hz onto one common order grid
  (o = f*60/rpm), giving an order map. Its maximum over rpm is a "max
  energy vs. order" curve, on which the Local maximum rule of Top-N maxima
  (#140, `topn_eval.local_maxima_by_height`) picks candidates. Each
  candidate is then refined to the energy centroid (sum o*P / sum P) of the
  map summed over rpm around it, and rounded to hundredths. A Grid coarser
  than hundredths only finds candidates -- each of its points holds the
  highest energy inside its cell -- and every candidate is refined on a
  local map at hundredths.
- **Value** (fixed): the refined order goes through
  `typed_orders_eval.order_rows_from_spectrogram`, the exact path a Typed
  orders row takes. A Dominant order's amplitude and rpm therefore equal
  Typed orders -- and Order Tracking's Max -- on the displayed order by
  construction, never a bin height read off the map.

Why an order line is smeared, why a centroid, and why only some rows feed
the map are ADR §1.64 point 8 and its #142 outcome note.

Over several spectrograms of one channel (a Measurement selection, #1231)
the detection runs on their **envelope** (`OrderEnvelope`): each order's
highest energy in any of them. Each spectrogram is reduced to its maps as
soon as it is computed, so none is held; the value of a found order is read
by the same value path, on the spectrogram holding its peak.
"""

from dataclasses import dataclass
from typing import Callable, Iterator, List, Optional, Sequence, Tuple

import numpy as np

from core.data_block import NVHDataBlock
from core.evaluation import CurveIdentity, SingleValue
from signal_processing.evaluation.resolved_range import compute_main_lobe_hz, resolve_rows_within_lobe
from signal_processing.evaluation.topn_eval import DEFAULT_MIN_PROMINENCE_DB, local_maxima_by_height
from signal_processing.evaluation.typed_orders_eval import (
    DEFAULT_ORDER_WIDTH, is_rpm_spectrogram, order_rows_from_spectrogram, spectrogram_window,
)

DEFAULT_N = 10
DEFAULT_ORDER_MIN = 0.5
DEFAULT_ORDER_MAX = 50.0
DEFAULT_MIN_ORDER_DISTANCE = 0.5
DEFAULT_ORDER_RESOLUTION = 0.01

# A refined order is rounded to this many decimals before its value is read,
# so the order the table shows is the order the value was computed at.
ORDER_DECIMALS = 2
# The grid a centroid is taken on: a coarser Grid only finds candidates, each
# is refined on a local map this fine around it.
REFINE_RESOLUTION = 10.0 ** -ORDER_DECIMALS

# Grid cells (rows x orders) resampled per numpy batch -- bounds each
# scratch array to ~2.5 MB (64 rows of a default ~5000-point map) instead
# of letting it grow with rows x grid (issue #311). A grid wider than this
# goes one row per batch, so the scratch grows with the grid alone.
_BATCH_CELLS = 64 * 5000

OrderDetector = Callable[..., Sequence[float]]


@dataclass(frozen=True)
class OrderMap:
    """A spectrogram resampled onto a common order grid, reduced over rpm.
    `max_energy` finds candidates, `summed_energy` refines them; both are
    canonical bin energy (squared units), zero where a grid order sat above
    Nyquist or inside the window's main lobe around DC on every used row."""
    orders: np.ndarray
    max_energy: np.ndarray
    summed_energy: np.ndarray
    rows_used: int


def _order_grid(order_min: float, order_max: float, order_resolution: float) -> np.ndarray:
    if order_resolution <= 0.0 or order_max < order_min:
        return np.empty(0, dtype=np.float64)
    count = int(np.floor((order_max - order_min) / order_resolution + 1e-9)) + 1
    return order_min + np.arange(count, dtype=np.float64) * order_resolution


def build_order_map(
    block: NVHDataBlock,
    *,
    order_min: float,
    order_max: float,
    order_resolution: float,
    min_order_distance: float,
) -> OrderMap:
    """Order map of an rpm spectrogram, reduced over rpm. On a Grid coarser
    than REFINE_RESOLUTION each grid point holds the highest energy of each
    row anywhere inside its cell (+-resolution/2), so a narrow line between
    two grid points is never missed; a finer grid samples the
    rows at its points."""
    orders = _order_grid(order_min, order_max, order_resolution)
    half_cell = order_resolution / 2.0 if _is_coarse(order_resolution) else 0.0
    max_energy = np.zeros(orders.size, dtype=np.float64)
    summed_energy = np.zeros(orders.size, dtype=np.float64)
    rows_used = 0
    for batch_rpm, energy in _order_map_batches(block, orders, min_order_distance, half_cell):
        np.maximum(max_energy, energy.max(axis=0), out=max_energy)
        summed_energy += energy.sum(axis=0)
        rows_used += len(batch_rpm)
    return OrderMap(orders, max_energy, summed_energy, rows_used)


def order_map_rows(
    block: NVHDataBlock, orders: np.ndarray, min_order_distance: float,
) -> Iterator[Tuple[np.ndarray, np.ndarray]]:
    """The unreduced order map in batches: (rpm of each used row, canonical
    bin energy (rows x orders)). Only rows whose window main lobe spans no
    more than `min_order_distance` orders (lobe_hz * 60 / rpm) are used: a
    slower row smears one line across its neighbours, so it could neither
    separate two orders that far apart nor place one to hundredths."""
    return _order_map_batches(block, orders, min_order_distance, 0.0)


def _order_map_batches(
    block: NVHDataBlock, orders: np.ndarray, min_order_distance: float, half_cell: float,
) -> Iterator[Tuple[np.ndarray, np.ndarray]]:
    """`order_map_rows`, sampled at each grid order when `half_cell` is 0,
    otherwise the maximum of the row's linear interpolation over the cell
    +-`half_cell` around it: the interpolation is piecewise linear, so its
    maximum is the larger of the two cell edges or a whole bin inside."""
    if orders.size == 0:
        return
    frequencies = np.asarray(block.axes[0].values, dtype=np.float64)
    rpm_axis = np.asarray(block.axes[1].values, dtype=np.float64)
    # NVHDataBlock.spectrogram stores (frequency, rpm); one row per rpm step here.
    p_canon = np.asarray(block.values, dtype=np.float64).T

    df = float(frequencies[1] - frequencies[0])
    nyquist_hz = float(frequencies[-1])
    main_lobe_hz = compute_main_lobe_hz(*spectrogram_window(block), df)
    # The rule of an order cut's Resolved range, at this Evaluation's own distance.
    used = resolve_rows_within_lobe(rpm_axis, main_lobe_hz, min_order_distance)

    rows_rpm = rpm_axis[used]
    # A gap invalid (NaN) samples left holds no energy: NaN would win every
    # maximum and sum, and hide every order of the map (and of an envelope).
    rows_energy = np.nan_to_num(p_canon[used], copy=False, nan=0.0)
    last_bin = len(frequencies) - 2
    batch_rows = max(1, _BATCH_CELLS // orders.size)
    # Cells share their edges: N + 1 edge orders, cell i spans edges i and i + 1.
    edges = np.append(orders - half_cell, orders[-1] + half_cell)

    def interpolate(batch_energy: np.ndarray, position: np.ndarray) -> np.ndarray:
        lower = np.clip(np.floor(position).astype(np.int64), 0, last_bin)
        fraction = np.clip(position - lower, 0.0, 1.0)
        return (np.take_along_axis(batch_energy, lower, axis=1) * (1.0 - fraction)
                + np.take_along_axis(batch_energy, lower + 1, axis=1) * fraction)

    for start in range(0, len(rows_rpm), batch_rows):
        batch_rpm = rows_rpm[start:start + batch_rows]
        batch_energy = rows_energy[start:start + batch_rows]
        hz_per_order = batch_rpm[:, np.newaxis] / 60.0
        query_hz = orders[np.newaxis, :] * hz_per_order
        outside = (query_hz > nyquist_hz) | (query_hz < main_lobe_hz)
        if half_cell <= 0.0:
            energy = interpolate(batch_energy, (query_hz - frequencies[0]) / df)
            yield batch_rpm, np.where(outside, 0.0, energy)
            continue
        edge_position = (edges[np.newaxis, :] * hz_per_order - frequencies[0]) / df
        edge_energy = interpolate(batch_energy, edge_position)
        energy = np.maximum(edge_energy[:, :-1], edge_energy[:, 1:])
        first_inside = np.clip(np.ceil(edge_position[:, :-1]).astype(np.int64), 0, last_bin + 1)
        last_inside = np.clip(np.floor(edge_position[:, 1:]).astype(np.int64), -1, last_bin + 1)
        for offset in range(int((last_inside - first_inside).max(initial=-1)) + 1):
            inside_bin = first_inside + offset
            bin_energy = np.take_along_axis(batch_energy, np.minimum(inside_bin, last_bin + 1), axis=1)
            np.maximum(energy, np.where(inside_bin <= last_inside, bin_energy, 0.0), out=energy)
        yield batch_rpm, np.where(outside, 0.0, energy)


def _centroid_order(order_map: OrderMap, index: int, half_width: float) -> float:
    """Energy centroid of the summed map around one candidate. Climbs to the
    summed map's own top within `half_width`, spans outward only while the
    map keeps falling (a neighbouring line past the valley never pulls the
    centroid) and weighs only the energy above the higher of the two valley
    floors (a sloping pedestal would otherwise drag it toward the window's
    middle)."""
    orders = order_map.orders
    energy = order_map.summed_energy
    size = len(orders)
    reach = half_width + 1e-9

    top = index
    while True:
        best = top
        for step in (-1, 1):
            neighbour = top + step
            if (0 <= neighbour < size and abs(orders[neighbour] - orders[index]) <= reach
                    and energy[neighbour] > energy[best]):
                best = neighbour
        if best == top:
            break
        top = best

    left = top
    while left > 0 and orders[top] - orders[left - 1] <= reach and energy[left - 1] <= energy[left]:
        left -= 1
    right = top
    while right < size - 1 and orders[right + 1] - orders[top] <= reach and energy[right + 1] <= energy[right]:
        right += 1

    floor = max(energy[left], energy[right])
    weights = np.clip(energy[left:right + 1] - floor, 0.0, None)
    total = float(weights.sum())
    if total <= 0.0:
        return float(orders[top])
    return float(np.sum(orders[left:right + 1] * weights) / total)


def _refine_orders(
    block: NVHDataBlock, order_map: OrderMap, indices: Sequence[int], half_width: float,
    order_resolution: float, min_order_distance: float,
) -> List[float]:
    """Centroids of a run of candidates. On a Grid no coarser than
    REFINE_RESOLUTION the map itself is fine enough. A coarser cell only
    says a line lies somewhere inside it, and a centroid on 2-3 coarse points
    would stick to a grid point: each candidate is placed again
    on a local map at REFINE_RESOLUTION -- its highest point inside the cell
    -- and refined there exactly as on a fine Grid. The local maps of the
    whole run are resampled in one pass over the rows."""
    if not _is_coarse(order_resolution):
        return [_centroid_order(order_map, index, half_width) for index in indices]
    half_cell = order_resolution / 2.0
    reach = half_cell + half_width
    windows = [_order_grid(max(float(order_map.orders[index]) - reach, 0.0),
                           float(order_map.orders[index]) + reach, REFINE_RESOLUTION)
               for index in indices]
    local_orders = np.concatenate(windows)
    max_energy = np.zeros(local_orders.size, dtype=np.float64)
    summed_energy = np.zeros(local_orders.size, dtype=np.float64)
    for _batch_rpm, energy in order_map_rows(block, local_orders, min_order_distance):
        np.maximum(max_energy, energy.max(axis=0), out=max_energy)
        summed_energy += energy.sum(axis=0)

    refined: List[float] = []
    start = 0
    for index, window in zip(indices, windows, strict=True):
        part = slice(start, start + window.size)
        start += window.size
        local_map = OrderMap(window, max_energy[part], summed_energy[part], order_map.rows_used)
        in_cell = np.abs(window - order_map.orders[index]) <= half_cell + 1e-9
        top = int(np.argmax(np.where(in_cell, local_map.max_energy, -np.inf)))
        refined.append(_centroid_order(local_map, top, half_width))
    return refined


def detect_from_order_map(
    block: NVHDataBlock,
    *,
    n: int,
    order_min: float,
    order_max: float,
    min_order_distance: float,
    min_prominence_db: float,
    order_resolution: float,
) -> Tuple[float, ...]:
    """The default detector: order map -> Local maxima -> centroid. Returns
    up to `n` refined orders, rounded to ORDER_DECIMALS, strongest map
    maximum first. Two candidates refining onto the same line collapse into
    the first (taller) one."""
    order_map = build_order_map(
        block, order_min=order_min, order_max=order_max,
        order_resolution=order_resolution, min_order_distance=min_order_distance,
    )
    if order_map.orders.size == 0 or order_map.rows_used == 0:
        return ()
    return _pick_orders(
        order_map, n, min_order_distance, min_prominence_db,
        lambda indices: _refine_orders(block, order_map, indices, min_order_distance / 2.0,
                                       order_resolution, min_order_distance))


def _pick_orders(
    order_map: OrderMap, n: int, min_order_distance: float, min_prominence_db: float,
    refine: Callable[[Sequence[int]], List[float]],
) -> Tuple[float, ...]:
    """Local maxima of `order_map`'s max energy, refined a run at a time
    by `refine`, rounded, and kept unless an order already kept lies closer
    than `min_order_distance` -- up to `n`, strongest first."""
    # 10*log10(energy) is amplitude dB: the same scale Top-N maxima's
    # prominence is defined on (topn_eval._amplitude_db).
    with np.errstate(divide="ignore"):
        db = 10.0 * np.log10(order_map.max_energy)
    db = np.where(np.isfinite(db), db, -np.inf)

    candidates = local_maxima_by_height(db, order_map.orders, min_order_distance, min_prominence_db)
    detected: List[float] = []
    run = max(n, 1)
    for start in range(0, len(candidates), run):
        for centroid in refine(candidates[start:start + run]):
            order = round(centroid, ORDER_DECIMALS)
            if all(abs(order - kept) >= min_order_distance - 1e-9 for kept in detected):
                detected.append(order)
                if len(detected) >= n:
                    return tuple(detected)
    return tuple(detected)


# ---- Dominant orders of several spectrograms: their envelope ----------------

@dataclass(frozen=True)
class OrderEnvelope:
    """
    The order maps of one or more rpm spectrograms of one channel, reduced
    so that no spectrogram needs to be held (CONTEXT.md Dominant order):
    `grid` on the Grid (`order_resolution`) finds candidates, `fine` at
    REFINE_RESOLUTION places them -- one map when the Grid is no coarser.
    Over several spectrograms each order's max energy is its highest in any
    of them and its summed energy their sum; `holders[i]` is the index of
    the spectrogram whose max energy `fine` holds at its order i.
    """
    grid: OrderMap
    fine: OrderMap
    holders: np.ndarray


def build_order_envelope(
    block: NVHDataBlock,
    index: int,
    *,
    order_min: float = DEFAULT_ORDER_MIN,
    order_max: float = DEFAULT_ORDER_MAX,
    min_order_distance: float = DEFAULT_MIN_ORDER_DISTANCE,
    order_resolution: float = DEFAULT_ORDER_RESOLUTION,
    **_unused: float,
) -> Optional[OrderEnvelope]:
    """The envelope of one rpm spectrogram, its holder `index`; None for any
    other block. Its maps are built as `build_order_map` builds them;
    `_unused` takes the rest of the Evaluation's parameters."""
    if not is_rpm_spectrogram(block):
        return None

    def order_map(resolution: float) -> OrderMap:
        return build_order_map(block, order_min=float(order_min), order_max=float(order_max),
                               order_resolution=resolution, min_order_distance=float(min_order_distance))

    grid = order_map(float(order_resolution))
    fine = order_map(REFINE_RESOLUTION) if _is_coarse(float(order_resolution)) else grid
    return OrderEnvelope(grid, fine, np.full(fine.orders.size, int(index), dtype=np.int64))


def join_order_envelopes(held: Optional[OrderEnvelope], added: Optional[OrderEnvelope]
                         ) -> Optional[OrderEnvelope]:
    """The envelope of the spectrograms of `held` and of `added`: either may be None."""
    if held is None or added is None:
        return held if added is None else added

    def joined(first: OrderMap, second: OrderMap) -> OrderMap:
        return OrderMap(first.orders, np.maximum(first.max_energy, second.max_energy),
                        first.summed_energy + second.summed_energy, first.rows_used + second.rows_used)

    fine = joined(held.fine, added.fine)
    grid = fine if held.grid is held.fine else joined(held.grid, added.grid)
    holders = np.where(added.fine.max_energy > held.fine.max_energy, added.holders, held.holders)
    return OrderEnvelope(grid, fine, holders)


def detect_from_order_envelope(
    envelope: Optional[OrderEnvelope],
    *,
    n: int = DEFAULT_N,
    min_order_distance: float = DEFAULT_MIN_ORDER_DISTANCE,
    min_prominence_db: float = DEFAULT_MIN_PROMINENCE_DB,
    order_resolution: float = DEFAULT_ORDER_RESOLUTION,
    **_unused: float,
) -> Tuple[Tuple[float, int], ...]:
    """
    Up to `n` Dominant orders of the envelope, each with the index of the
    spectrogram holding its peak: the default detector's Local maxima on the
    envelope's max energy and centroids on its summed energy. A coarse Grid's
    candidate is placed again at its highest fine point inside its cell, as
    `_refine_orders` places it. `_unused` takes the rest of the Evaluation's
    parameters (`order_width` reads values, the range built the maps).
    """
    if envelope is None or envelope.grid.orders.size == 0 or envelope.grid.rows_used == 0:
        return ()
    grid, fine = envelope.grid, envelope.fine
    half_width = float(min_order_distance) / 2.0
    coarse = _is_coarse(float(order_resolution))

    def refine(indices: Sequence[int]) -> List[float]:
        refined = []
        for index in indices:
            if coarse:
                in_cell = np.abs(fine.orders - grid.orders[index]) <= float(order_resolution) / 2.0 + 1e-9
                index = int(np.argmax(np.where(in_cell, fine.max_energy, -np.inf)))
            refined.append(_centroid_order(fine, index, half_width))
        return refined

    orders = _pick_orders(grid, int(n), float(min_order_distance), float(min_prominence_db), refine)
    return tuple((order, int(envelope.holders[int(np.argmin(np.abs(fine.orders - order)))]))
                 for order in orders)


def _is_coarse(order_resolution: float) -> bool:
    """A Grid that only finds candidates."""
    return order_resolution > REFINE_RESOLUTION + 1e-12


def rank_dominant_rows(rows: Sequence[SingleValue]) -> Tuple[SingleValue, ...]:
    """Dominant-order rows by amplitude, strongest first, empty ones last."""
    return tuple(sorted(rows, key=_amplitude_rank))


def extract_dominant_orders(
    block: NVHDataBlock,
    identity: CurveIdentity,
    n: int = DEFAULT_N,
    order_min: float = DEFAULT_ORDER_MIN,
    order_max: float = DEFAULT_ORDER_MAX,
    min_order_distance: float = DEFAULT_MIN_ORDER_DISTANCE,
    min_prominence_db: float = DEFAULT_MIN_PROMINENCE_DB,
    order_width: float = DEFAULT_ORDER_WIDTH,
    order_resolution: float = DEFAULT_ORDER_RESOLUTION,
    detector: OrderDetector = detect_from_order_map,
) -> Tuple[SingleValue, ...]:
    """Extraction on one spectrogram: zero to `n` rows,
    ranked by amplitude, never padded. A time-tracked spectrogram or any
    other block kind gives no rows."""
    if not is_rpm_spectrogram(block):
        return ()
    orders = detector(
        block, n=int(n), order_min=float(order_min), order_max=float(order_max),
        min_order_distance=float(min_order_distance), min_prominence_db=float(min_prominence_db),
        order_resolution=float(order_resolution),
    )
    if not orders:
        return ()
    return rank_dominant_rows(order_rows_from_spectrogram(block, identity, orders, order_width))


def _amplitude_rank(row: SingleValue) -> Tuple[bool, float]:
    # Canonical Linear RMS: the ranking must not depend on the table's
    # display switches. Empty rows ("--") go last.
    if row.is_empty:
        return True, 0.0
    return False, -float(row.block.values[row.sample_index])
