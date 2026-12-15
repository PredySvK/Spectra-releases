"""The Order analysis Report as data -- see the component facade."""

import datetime
from dataclasses import dataclass
from typing import Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.evaluation import CurveOrder, EvaluationTable
from core.legend_config import FIELD_RESULT_NAME, LegendConfig
from core.report import PicturesSlide, Report, SlideTable, TableSlide, TitleSlide
from selection.curve_pick import OVERALL_LEVEL_PICK, CurvePickRequest
from selection.parameter_sets import orders_equal
from view_models.evaluation import (
    NO_VALUE_CELL,
    EvaluationTableView,
    ShownValue,
    format_single_channel_name,
)
from view_models.plot import ReportGraphLook

from ._maxima import (
    OVERALL_LEVEL_NAME,
    ShownRow,
    build_noted_tables,
    build_value_cells,
    group_by_unit,
    resolve_shown_rows,
    resolve_x_unit,
)

ORDER_ANALYSIS_TITLE = "Order analysis"
OVERALL_LEVEL_SUMMARY_TITLE = "Overall Level summary"
DOMINANT_ORDERS_TITLE = "Dominant orders"
# Its graphs are drawn to be read on a white slide, whatever the user's Graph theme and fonts.
ORDER_ANALYSIS_LOOK = ReportGraphLook()
# A channel's slide names the channel: its graph's legend names each curve by its Curve name
# alone ("Order 2", "OAL"), whatever the user's Default legend holds.
ORDER_ANALYSIS_LEGEND = LegendConfig(fields=(FIELD_RESULT_NAME,))
# How many Dominant orders of each channel the Report follows.
DOMINANT_ORDER_COUNT = 3
# The cells of one of a channel's orders on the Dominant orders slide: order, its max, its X.
_RANK_CELLS = 3


@dataclass(frozen=True)
class EvaluatedMaxima:
    """
    What the Order analysis summary slides are built from: the Max
    Evaluation over the Overall Level and over the order cuts of each
    channel's Dominant orders, each with its card view in the user's units
    (built in DEFAULT_AMPLITUDE_MODE), and the Dominant orders Evaluation
    that chose the orders.
    """

    overall: EvaluationTable
    overall_view: EvaluationTableView
    order_cuts: EvaluationTable
    order_cuts_view: EvaluationTableView
    dominant_orders_table: EvaluationTable


@dataclass(frozen=True)
class ChannelPictures:
    """A channel's PNGs for its slide: its spectrogram, and the graph of its order cuts and Overall Level."""

    spectrogram: Optional[bytes] = None
    graph: Optional[bytes] = None


class _RankedOrder(NamedTuple):
    """One of a channel's Dominant orders and the max of its order cut, None without one."""

    order: float
    shown: Optional[ShownValue]


def resolve_dominant_orders(dominant_orders_table: EvaluationTable) -> Dict[str, Tuple[float, ...]]:
    """
    Each channel's Dominant orders, strongest first, keyed by its Channel
    name, as the curve pick takes it; each order as `:g` writes it, so the order cut
    computed for it and the pick name the same order.
    """
    orders: Dict[str, List[float]] = {}
    for row in dominant_orders_table.rows:
        if not row.is_empty and isinstance(row.identity.order_or_band, CurveOrder):
            orders.setdefault(format_single_channel_name(row), []).append(float(f"{row.identity.order_or_band.order:g}"))
    return {name: tuple(found) for name, found in orders.items()}


def resolve_order_union(orders_by_channel: Mapping[str, Sequence[float]]) -> Tuple[float, ...]:
    """
    Every order of `orders_by_channel` once, ascending -- the orders one
    order-cut Result set over all the channels computes; orders that name
    the same order (`orders_equal`) are one.
    """
    union: List[float] = []
    for order in sorted(order for orders in orders_by_channel.values() for order in orders):
        if not union or not orders_equal(order, union[-1]):
            union.append(order)
    return tuple(union)


def build_channel_graph_pick(overall: EvaluationTable,
                             dominant: Mapping[str, Sequence[float]]) -> CurvePickRequest:
    """
    What each channel's graph holds: the order cuts of its Dominant orders
    and its Overall Level -- every channel the Overall Level Max holds, one
    without Dominant orders too, so each channel slide gets its pictures.
    """
    names = dict.fromkeys(format_single_channel_name(row) for row in overall.rows if not row.is_empty)
    return {name: [*dominant.get(name, ()), OVERALL_LEVEL_PICK] for name in names}


def build_order_analysis_report(title: str, measurement: str, date: datetime.date, maxima: EvaluatedMaxima,
                                pictures: Mapping[str, ChannelPictures]) -> Report:
    """
    The Order analysis slides of `measurement`, written on `date`: the title
    slide -- `title`, the measurement, the date -- the Overall Level summary, the Dominant orders table, then a slide
    per channel with its `pictures` (keyed by Channel name)
    and the maxima of its graph's curves. Every number is a Max of the
    Overall Level or of an order cut (`maxima`); channels of one unit share
    a table, channels stand in the order of the measurement file.
    """
    return Report(slides=(TitleSlide(title, (measurement, date.isoformat())),
                          _overall_level_summary(maxima), _dominant_orders(maxima),
                          *_channel_slides(maxima, pictures)))


def _row_unit(row: ShownRow) -> str:
    return row.shown.value_unit


def _overall_level_summary(maxima: EvaluatedMaxima) -> TableSlide:
    """The highest Overall Level max of each unit, then a table per unit of every channel's maximum."""
    lines, tables = [], []
    for unit, rows in group_by_unit(resolve_shown_rows(maxima.overall, maxima.overall_view), _row_unit).items():
        x_unit = resolve_x_unit([row.shown for row in rows])
        valued = [(row.shown.number, row) for row in rows if row.shown.number is not None]
        if valued:
            _number, highest = max(valued, key=lambda pair: pair[0])
            lines.append(f"Highest Overall Level max: {highest.shown.value} {unit} "
                         f"on {highest.channel} at {highest.shown.x} {x_unit}")
        tables.append(SlideTable(
            header=("Channel", f"Overall Level max [{unit}]", f"at [{x_unit}]"),
            rows=tuple((row.channel, row.shown.value, row.shown.x) for row in rows)))
    return TableSlide(OVERALL_LEVEL_SUMMARY_TITLE, tuple(lines), tuple(tables))


def _dominant_orders(maxima: EvaluatedMaxima) -> TableSlide:
    """
    A table per unit: each channel's Dominant orders with their order cuts'
    maxima, highest max first -- the Dominant orders only chose the orders.
    """
    dominant = resolve_dominant_orders(maxima.dominant_orders_table)
    tables = []
    for unit, rows in group_by_unit(resolve_shown_rows(maxima.order_cuts, maxima.order_cuts_view), _row_unit).items():
        tables.append(SlideTable(
            header=("Channel", *_rank_header(unit, resolve_x_unit([row.shown for row in rows]))),
            rows=tuple((name, *_ranked_cells(_ranked(dominant.get(name, ()), found)))
                       for name, found in _order_cuts_by_channel(rows).items())))
    return TableSlide(DOMINANT_ORDERS_TITLE, (),
                      build_noted_tables(tables, maxima.order_cuts_view.resolved_range_note, holds_orders=True))


def _channel_slides(maxima: EvaluatedMaxima, pictures: Mapping[str, ChannelPictures]) -> List[PicturesSlide]:
    """
    A slide per channel, in the order of the measurement file: its
    spectrogram and graph, under the graph the maxima of its Dominant
    orders' order cuts, highest first, then of its Overall Level.
    """
    dominant = resolve_dominant_orders(maxima.dominant_orders_table)
    cuts = _order_cuts_by_channel(resolve_shown_rows(maxima.order_cuts, maxima.order_cuts_view))
    return [build_channel_slide(row.channel, row.shown, _ranked(dominant.get(row.channel, ()), cuts.get(row.channel, [])),
                                pictures.get(row.channel, ChannelPictures()), maxima.order_cuts_view.resolved_range_note)
            for row in resolve_shown_rows(maxima.overall, maxima.overall_view)]


def build_channel_slide(title: str, overall: ShownValue, orders: Sequence[Tuple[float, Optional[ShownValue]]],
                        pictures: ChannelPictures, resolved_range_note: str = "") -> PicturesSlide:
    """
    One measurement's channel slide titled `title`: its spectrogram and
    graph (`pictures`), under the graph a table of the max of each of
    `orders`' order cuts (None: no max), in their order, then of its
    Overall Level (`overall`) -- each as the Evaluation card shows it --
    with `resolved_range_note` under it when it holds an order.
    """
    shown = [overall, *(value for _order, value in orders if value is not None)]
    table = SlideTable(
        header=("Curve", f"Max [{overall.value_unit}]", f"at [{resolve_x_unit(shown)}]"),
        rows=(*((f"Order {order:g}", *build_value_cells(value)) for order, value in orders),
              (OVERALL_LEVEL_NAME, *build_value_cells(overall))))
    return PicturesSlide(title, tuple(picture for picture in (pictures.spectrogram, pictures.graph)
                                      if picture is not None),
                         build_noted_tables([table], resolved_range_note, holds_orders=bool(orders)))


def _order_cuts_by_channel(rows: Sequence[ShownRow]) -> Dict[str, List[Tuple[float, ShownValue]]]:
    """Each (order, max) of the order-cut rows of `rows` by their Channel name."""
    cuts: Dict[str, List[Tuple[float, ShownValue]]] = {}
    for row in rows:
        if isinstance(row.single.identity.order_or_band, CurveOrder):
            cuts.setdefault(row.channel, []).append(
                (row.single.identity.order_or_band.order, row.shown))
    return cuts


def _ranked(orders: Sequence[float], cuts: Sequence[Tuple[float, ShownValue]]) -> List[_RankedOrder]:
    """
    Each of `orders` (at most DOMINANT_ORDER_COUNT) with the max of its order
    cut, highest max first, an order without one last.
    """
    found = [_RankedOrder(order, next((shown for cut_order, shown in cuts if orders_equal(cut_order, order)), None))
             for order in orders[:DOMINANT_ORDER_COUNT]]
    found.sort(key=lambda item: -item.shown.number if item.shown and item.shown.number is not None
               else float("inf"))
    return found


def _ranked_cells(ranked: Sequence[_RankedOrder]) -> Tuple[str, ...]:
    """Order, max and its X of each ranked order; a rank without an order stays empty."""
    cells: List[str] = []
    for item in ranked:
        cells += [f"{item.order:g}", *build_value_cells(item.shown)]
    return (*cells, *[NO_VALUE_CELL] * (_RANK_CELLS * DOMINANT_ORDER_COUNT - len(cells)))


def _rank_header(unit: str, x_unit: str) -> Tuple[str, ...]:
    """The `_RANK_CELLS` headers of each rank."""
    return tuple(header for rank in range(1, DOMINANT_ORDER_COUNT + 1)
                 for header in (f"#{rank} order", f"#{rank} max [{unit}]", f"#{rank} at [{x_unit}]"))
