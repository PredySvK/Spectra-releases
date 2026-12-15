"""The Measurement comparison Report as data -- see the component facade."""

import datetime
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from core.evaluation import CurveOrder, EvaluationTable, SingleValue
from core.filter_card_config import BUILTIN_COLUMN_LABELS, COLUMN_FILE_NAME
from core.legend_config import LegendConfig
from core.report import PicturesSlide, Report, SlideTable, TableSlide, TitleSlide
from selection.parameter_sets import orders_equal
from view_models.evaluation import NO_VALUE_CELL, EvaluationTableView, ShownValue
from view_models.plot import ReportGraphLook, format_curve_metadata_value

from ._maxima import (
    OVERALL_LEVEL_NAME,
    build_noted_tables,
    build_value_cells,
    group_by_unit,
    resolve_shown_rows,
    resolve_x_unit,
)
from ._order_analysis import ChannelPictures, build_channel_slide, resolve_order_union

MEASUREMENT_COMPARISON_TITLE = "Measurement comparison"
_OVERVIEW_TITLE = "Overview"
# Its graphs are drawn to be read on a white slide, whatever the user's Graph theme and fonts,
# each alone on its slide: as wide as the built-in Slide master's body for its height.
MEASUREMENT_COMPARISON_LOOK = ReportGraphLook(width=1770)
# More curves than this on one graph are hard to tell apart.
MAX_COMPARED_CURVES = 12
# A text value's runs of digits, which sort as numbers ("G2.5" before "G12").
_NUMBER_RUN = re.compile(r"(\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class ComparedField:
    """
    One metadata field (Raw or Excel) over a selection's measurements: its
    column key and label, each measurement's value (None: it has none) and
    whether it `identifies` a measurement -- every measurement of the Data
    Pool that has it has a value of its own (a file name, a test number).
    """

    key: str
    label: str
    values: Tuple[Any, ...]
    identifies: bool = False


@dataclass(frozen=True)
class ComparedFields:
    """
    What the fields of a compared selection say: `shared` -- (label, value
    as text) of each field every measurement has the one same value of --
    and `naming` -- the fields that name the curves; `by_file_name` when the
    file name (each measurement's in `file_names`) names them too, because
    the naming fields alone do not tell every measurement apart.
    """

    shared: Tuple[Tuple[str, str], ...]
    naming: Tuple[ComparedField, ...]
    by_file_name: bool
    file_names: Tuple[str, ...] = ()

    @property
    def naming_columns(self) -> Tuple[ComparedField, ...]:
        """What names a curve, and leads a Max table: the naming fields, then the file name when it names."""
        file_name = ComparedField(COLUMN_FILE_NAME, BUILTIN_COLUMN_LABELS[COLUMN_FILE_NAME], self.file_names)
        return (*self.naming, *((file_name,) if self.by_file_name else ()))

    @property
    def legend(self) -> LegendConfig:
        """The legend that names each curve of a compared graph."""
        return LegendConfig(fields=tuple(field.key for field in self.naming_columns))


@dataclass(frozen=True)
class ComparedOrders:
    """
    The orders a Measurement comparison compares: `computed` -- every order
    its one order-cut Result set holds -- and `dominant`, each channel's own
    Dominant orders by Channel name, strongest first, when it found them
    (None: the named orders, the same for every channel). Made by
    `named_orders` or `found_orders`.
    """

    computed: Tuple[float, ...]
    dominant: Optional[Mapping[str, Tuple[float, ...]]] = None

    @classmethod
    def named_orders(cls, orders: Sequence[float]) -> "ComparedOrders":
        """The orders the user named, every channel's."""
        return cls(computed=tuple(orders))

    @classmethod
    def found_orders(cls, dominant: Mapping[str, Sequence[float]]) -> "ComparedOrders":
        """Each channel's own Dominant orders, the order cuts computed over their union."""
        return cls(computed=resolve_order_union(dominant),
                   dominant={channel: tuple(orders) for channel, orders in dominant.items()})

    def of(self, channel: str) -> Tuple[float, ...]:
        """The orders `channel`'s slides and Max table show."""
        return self.computed if self.dominant is None else self.dominant.get(channel, ())

    def describe(self) -> str:
        """The title slide's line of the orders: the named ones, or that each channel has its own."""
        if self.dominant is None:
            return f"Orders: {_format_orders(self.computed)}"
        return "Orders: each channel's Dominant orders"

    def dominant_table(self) -> Optional[SlideTable]:
        """Each channel's Dominant orders, strongest first, as a table; None for named orders."""
        if self.dominant is None:
            return None
        return SlideTable(header=("Channel", "Dominant orders"),
                          rows=tuple((channel, _format_orders(orders)) for channel, orders in self.dominant.items()))


def _format_orders(orders: Sequence[float]) -> str:
    return ", ".join(f"{order:g}" for order in orders)


class MeasurementChannel(NamedTuple):
    """One compared measurement's (its index among them) channel (its Channel name)."""

    measurement: int
    channel: str


class FieldToFix(NamedTuple):
    """Too many curves on a graph: the limit, and the naming field (its label, how many values) to fix, if any."""

    limit: int
    label: Optional[str]
    values: int


@dataclass(frozen=True)
class ComparedGraph:
    """One channel's graph of one order (None: of the Overall Level): a curve per measurement, as a PNG."""

    channel: str
    order: Optional[float]
    picture: bytes


@dataclass(frozen=True)
class ComparedMax:
    """
    One curve's Max as the Evaluation card shows it: the curve's measurement
    (its index among the compared measurements), its Channel name and its
    order (None: the Overall Level).
    """

    measurement: int
    channel: str
    order: Optional[float]
    shown: ShownValue


def resolve_compared_maxima(table: EvaluationTable, view: EvaluationTableView,
                            measurement_of: Callable[[SingleValue], Optional[int]]) -> List[ComparedMax]:
    """
    Each Max of `table` (a Max Evaluation, its card view `view` built in
    DEFAULT_AMPLITUDE_MODE) of a compared measurement -- `measurement_of`
    says which, None for none of them.
    """
    maxima = []
    for row in resolve_shown_rows(table, view):
        measurement = measurement_of(row.single)
        if measurement is None:
            continue
        band = row.single.identity.order_or_band
        maxima.append(ComparedMax(measurement, row.channel, band.order if isinstance(band, CurveOrder) else None,
                                  row.shown))
    return maxima


def resolve_compared_fields(fields: Sequence[ComparedField], file_names: Sequence[str] = ()) -> ComparedFields:
    """
    Which of `fields` the title slide holds and which name the curves (each
    measurement's file name in `file_names`):
    a field of one value every measurement has is shared; one whose values
    differ names the curves, unless it identifies the measurement (a file
    name or a test number -- every curve would differ by it alone) or is a
    number the other naming fields already decide (a setup number that goes
    with its spring and unbalance). The file name names the curves when no
    field is left, or when the fields left name two measurements alike.
    """
    shared = tuple((field.label, format_curve_metadata_value(field.key, field.values[0])) for field in fields
                   if field.values and field.values[0] is not None and len(set(field.values)) == 1)
    naming = [field for field in fields if len(set(field.values)) > 1 and not field.identifies]
    for field in list(naming):
        others = [other for other in naming if other is not field]
        if _is_number_field(field) and others and _decides(others, field):
            naming.remove(field)
    measurements = len(fields[0].values) if fields else 0
    names = set(zip(*(field.values for field in naming), strict=True))
    return ComparedFields(shared=shared, naming=tuple(naming),
                          by_file_name=not naming or len(names) < measurements, file_names=tuple(file_names))


def resolve_field_to_fix(compared: ComparedFields, curves: int) -> Optional[FieldToFix]:
    """
    None when a graph of `curves` curves stays readable; else the naming
    field with the most values, fixing which narrows the selection most.
    """
    if curves <= MAX_COMPARED_CURVES:
        return None
    if not compared.naming:
        return FieldToFix(MAX_COMPARED_CURVES, None, 0)
    widest = max(compared.naming, key=lambda field: len(set(field.values)))
    return FieldToFix(MAX_COMPARED_CURVES, widest.label, len(set(widest.values)))


def build_measurement_comparison_report(title: str, date: datetime.date, compared: ComparedFields,
                                        orders: ComparedOrders, graphs: Sequence[ComparedGraph],
                                        maxima: Sequence[ComparedMax],
                                        appendix: Optional[Mapping[MeasurementChannel, ChannelPictures]] = None,
                                        resolved_range_note: str = "") -> Report:
    """
    The Measurement comparison slides written on `date`: the title slide --
    `title`, the orders, the date -- an Overview of the shared fields (and
    each channel's Dominant orders, when found), then a slide per
    channel with its Overall Level graph, a slide per channel and order with
    its graph, and a slide per channel with its Max table (`maxima`): a row
    per measurement led and sorted by what names the curves
    (`ComparedFields.naming_columns`), then each order's and the Overall
    Level's Max and its X, a table per unit. Channels in the order `graphs`
    brings them, each channel's own orders (`ComparedOrders.of`) in their order.
    With an `appendix` -- each measurement's (its index) and channel's
    spectrogram and graph of its own curves -- then each measurement's
    slides as Order analysis builds them for one measurement
    (`build_channel_slide`), measurements in the Max table's order. Each
    table of order-cut maxima has `resolved_range_note` under it -- from
    which speed the order cuts were evaluated.
    """
    by_channel: Dict[str, List[ComparedGraph]] = {}
    for graph in graphs:
        by_channel.setdefault(graph.channel, []).append(graph)
    overall = [PicturesSlide(f"{channel} · {OVERALL_LEVEL_NAME}", (graph.picture,), ())
               for channel, drawn in by_channel.items() for graph in drawn if graph.order is None]
    cuts = [PicturesSlide(f"{channel} · Order {graph.order:g}", (graph.picture,), ())
            for channel, drawn in by_channel.items()
            for order in orders.of(channel)
            for graph in drawn if graph.order is not None and orders_equal(graph.order, order)]
    tables = [_max_table_slide(channel, compared, orders.of(channel), maxima, resolved_range_note)
              for channel in by_channel]
    channel_slides = [] if appendix is None else _appendix_slides(compared, orders, list(by_channel), maxima, appendix,
                                                                  resolved_range_note)
    return Report(slides=(TitleSlide(title, (orders.describe(), date.isoformat())), *_overview(compared, orders),
                          *overall, *cuts, *tables, *channel_slides))


def _overview(compared: ComparedFields, orders: ComparedOrders) -> Tuple[TableSlide, ...]:
    """
    The slide after the title: when found, a table of each channel's
    Dominant orders, then one of the fields every measurement shares; none
    when both would be empty. Tables, not title-slide lines: a campaign
    shares ~15 fields, more than a title slide holds, and a table goes on
    over further slides.
    """
    dominant = orders.dominant_table()
    tables = [*((dominant,) if dominant is not None else ()),
              *((SlideTable(header=("Field", "Value"), rows=compared.shared),) if compared.shared else ())]
    return (TableSlide(_OVERVIEW_TITLE, (), tuple(tables)),) if tables else ()


def _appendix_slides(compared: ComparedFields, orders: ComparedOrders, channels: Sequence[str],
                     maxima: Sequence[ComparedMax], pictures: Mapping[MeasurementChannel, ChannelPictures],
                     resolved_range_note: str) -> List[PicturesSlide]:
    """
    A slide per measurement and channel it has an Overall Level Max of,
    titled by what names the measurement's curves: its pictures and, under
    them, the Max of each of the channel's orders and of its Overall Level.
    """
    found: Dict[Tuple[MeasurementChannel, Optional[float]], ShownValue] = {}
    for item in maxima:
        own = next((order for order in orders.of(item.channel)
                    if item.order is not None and orders_equal(order, item.order)), item.order)
        found[(MeasurementChannel(item.measurement, item.channel), own)] = item.shown
    measured = {item.measurement for item in maxima}
    slides = []
    for measurement in _sorted_measurements(compared, measured):
        # The measurement's name as the comparison's legend writes it.
        name = " ".join(_naming_cells(compared, measurement))
        for channel in channels:
            key = MeasurementChannel(measurement, channel)
            overall = found.get((key, None))
            if overall is None:
                continue
            slides.append(build_channel_slide(
                f"{name} · {channel}", overall,
                [(order, found.get((key, order))) for order in orders.of(channel)],
                pictures.get(key, ChannelPictures()), resolved_range_note))
    return slides


def _sorted_measurements(compared: ComparedFields, measurements: Iterable[int]) -> List[int]:
    """`measurements` (indices) sorted by what names their curves (`ComparedFields.naming_columns`), naturally."""
    leading = compared.naming_columns
    return sorted(measurements, key=lambda measurement: tuple(
        _natural_sort_key(field.values[measurement]) for field in leading))


class _MaxRow(NamedTuple):
    """One measurement's row of a Max table: its leading cells and each column's Max (None: none)."""

    names: Tuple[str, ...]
    cells: Tuple[Optional[ShownValue], ...]


def _max_table_slide(channel: str, compared: ComparedFields, orders: Sequence[float],
                     maxima: Sequence[ComparedMax], resolved_range_note: str) -> TableSlide:
    """`channel`'s Max table slide: a row per measurement it has a Max of, a table per unit,
    `resolved_range_note` under the last when the channel has orders."""
    columns: List[Optional[float]] = [*orders, None]
    found: Dict[int, List[Optional[ShownValue]]] = {}
    for item in maxima:
        index = _column_of(columns, item.order)
        if item.channel == channel and index is not None:
            found.setdefault(item.measurement, [None] * len(columns))[index] = item.shown
    leading = compared.naming_columns
    rows = [_MaxRow(_naming_cells(compared, measurement), tuple(found[measurement]))
            for measurement in _sorted_measurements(compared, found)]
    tables = []
    for block in group_by_unit(rows, _row_unit).values():
        header = [field.label for field in leading]
        for index, order in enumerate(columns):
            header += _max_header(OVERALL_LEVEL_NAME if order is None else f"Order {order:g}",
                                  [shown for row in block if (shown := row.cells[index]) is not None])
        tables.append(SlideTable(header=tuple(header), rows=tuple(
            (*row.names, *(text for shown in row.cells for text in build_value_cells(shown))) for row in block)))
    return TableSlide(f"{channel} · Max", (), build_noted_tables(tables, resolved_range_note, holds_orders=bool(orders)))


def _row_unit(row: _MaxRow) -> str:
    """The unit of a Max row's first Max."""
    return next((shown.value_unit for shown in row.cells if shown is not None), "")


def _column_of(columns: Sequence[Optional[float]], order: Optional[float]) -> Optional[int]:
    """Which of a Max table's `columns` (orders, None: the Overall Level) holds the Max of the curve of `order`."""
    return next((index for index, column in enumerate(columns)
                 if column == order or (column is not None and order is not None and orders_equal(column, order))),
                None)


def _max_header(name: str, shown: Sequence[ShownValue]) -> List[str]:
    """The headers of a curve's Max and its X, in the units of `shown`, its Maxima in one table."""
    unit = next((value.value_unit for value in shown), "")
    return [f"{name} max [{unit}]", f"{name} at [{resolve_x_unit(shown)}]"]


def _naming_cells(compared: ComparedFields, measurement: int) -> Tuple[str, ...]:
    """What names the measurement (its index), a cell per naming column (`ComparedFields.naming_columns`)."""
    return tuple(_cell_text(field.key, field.values[measurement]) for field in compared.naming_columns)


def _cell_text(key: str, value: Any) -> str:
    """A naming field's value as a Max table cell shows it; empty for none."""
    return NO_VALUE_CELL if value is None else format_curve_metadata_value(key, value)


def _natural_sort_key(value: Any) -> Tuple[Any, ...]:
    """
    How a field's value sorts: numbers by size, then text with its runs of
    digits as numbers ("G2.5" before "G12"), a measurement without one last.
    """
    if value is None:
        return (2,)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return (0, value)
    parts = _NUMBER_RUN.split(str(value).casefold())
    return (1, tuple(float(part) if index % 2 else part for index, part in enumerate(parts)))


def _is_number_field(field: ComparedField) -> bool:
    values = [value for value in field.values if value is not None]
    return bool(values) and all(isinstance(value, (int, float)) and not isinstance(value, bool)
                                for value in values)


def _decides(others: Sequence[ComparedField], field: ComparedField) -> bool:
    """Whether the values of `others` decide `field`'s value in every measurement."""
    seen: Dict[Tuple[Any, ...], Any] = {}
    for index, value in enumerate(field.values):
        key = tuple(other.values[index] for other in others)
        if seen.setdefault(key, value) != value:
            return False
    return True
