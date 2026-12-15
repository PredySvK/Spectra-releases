"""
The Measurement comparison Report template (spec #1228, #1232, #1233, #1234):
a Report comparing the measurements of a Measurement selection. Over the
selection it computes one order-cut Result set of the named orders -- or,
with dominant_count, of the union of each channel's Dominant orders, found
by evaluate's selection search (`_dominant_order_search.py`, nothing
written), each channel's slides showing only its own -- and one
rpm-tracked Overall Level Result set (compute's path), evaluates the Max of
both (evaluate's path), then draws a graph per channel of every
measurement's Overall Level and per channel and order of that order's cut of
every measurement (`ReportRun.channel_pngs` with `comparing`, a graph per channel
and curve across measurements, in RMS, linear, without dB), each curve named by the metadata
fields that differ within the selection; the Max table of each channel holds
the Maxima. The selection decides measurements and channels. Naming,
refusal, DSP choice, the job, take-back, the Slide master and writing the
`.pptx` are the frame's (`_report_run.py`). With per_measurement (#1235)
it also computes an rpm-tracked spectrogram Result set over the selection
and appends, measurement by measurement, the channel slides Order analysis
builds for one measurement -- its spectrogram, a graph of its own order cuts
and Overall Level (`ReportRun.channel_pngs` per measurement, as Order analysis
draws them) and their Max under it, out of the same Max Evaluations.
"""

import datetime
from typing import Any, Callable, Dict, Generator, List, Mapping, Optional, Sequence, Tuple, Union

from core.evaluation import SingleValue
from core.project_model import SourceEntry
from selection.channel_identity import format_channel_name
from selection.curve_pick import OVERALL_LEVEL_PICK
from selection.parameter_sets import orders_equal
from view_models.agent_tools import (
    COLUMN_BUILT_IN,
    COMPUTE_ORDER_CUT,
    COMPUTE_OVERALL_LEVEL,
    COMPUTE_SPECTROGRAM,
    EVALUATION_MAX,
    REPORT,
    REPORT_DOMINANT_COUNT,
    REPORT_ORDERS,
    REPORT_PER_MEASUREMENT,
    ComparisonFacts,
    build_dominant_count_error,
    build_orders_error,
    build_too_many_curves_warning,
    build_written_comparison,
)
from view_models.report import (
    MEASUREMENT_COMPARISON_LOOK,
    MEASUREMENT_COMPARISON_TITLE,
    ORDER_ANALYSIS_LEGEND,
    ORDER_ANALYSIS_LOOK,
    ChannelPictures,
    ComparedField,
    ComparedGraph,
    ComparedMax,
    ComparedOrders,
    MeasurementChannel,
    build_measurement_comparison_report,
    resolve_compared_fields,
    resolve_compared_maxima,
    resolve_field_to_fix,
)

from ._agent_host import AgentHost
from ._computation_run import RPM_TRACKED
from ._dominant_order_search import DominantOrdersFound, plan_dominant_order_search
from ._evaluation_tools import EvaluatedViews, is_order_list, resolve_parameter_problem
from ._graph_pngs import GraphPng
from ._pool_columns import (
    resolve_column_values,
    resolve_pool_columns,
    resolve_pool_schema,
    resolve_pool_sources,
    resolve_shown_value,
)
from ._order_analysis import resolve_channel_pictures
from ._report_run import ReportWork, ReportRequest, ReportRun, ReportStep, ReportTemplate, resolve_file_name
from ._tool_call import ToolError

_KINDS = (COMPUTE_ORDER_CUT, COMPUTE_OVERALL_LEVEL)


def plan_measurement_comparison(request: ReportRequest) -> ReportWork:
    """
    The Measurement comparison job over `request`; refuses orders it cannot
    compare. With dominant_count the job first finds each channel's Dominant
    orders by the selection search evaluate runs (nothing written), then
    cuts the union of them all; with per_measurement it computes the
    spectrogram after them and draws each measurement's slides.
    """
    choice = _resolve_order_choice(request)
    overall = request.plan(COMPUTE_OVERALL_LEVEL, RPM_TRACKED)
    per_measurement = bool(request.arguments.get(REPORT_PER_MEASUREMENT))
    spectrogram = request.plan(COMPUTE_SPECTROGRAM, RPM_TRACKED) if per_measurement else None
    # Planned before the job, so a selection or orders that cannot run are refused at once.
    dominant_search = (plan_dominant_order_search(request.host, request.written, request.selection.name,
                                                  request.dsp, tool=REPORT) if isinstance(choice, int) else None)
    named = None if isinstance(choice, int) else request.plan_order_cuts(choice.computed)
    covered = overall.covered
    sources = request.resolve_sources(covered)
    compared = resolve_compared_fields(_compared_fields(request.host, sources),
                                       [resolve_file_name(source) for source in sources])
    field_to_fix = resolve_field_to_fix(compared, len(covered))
    measurement_numbers = _measurement_numbers(sources)
    measurement_of = _measurement_index(request.host, measurement_numbers)

    def maxima_of(views: EvaluatedViews) -> List[ComparedMax]:
        return resolve_compared_maxima(views.tables[EVALUATION_MAX], views.only_view, measurement_of)

    def work(run: ReportRun) -> Generator[ReportStep, Any, None]:
        if dominant_search is not None:
            search: DominantOrdersFound = yield run.dominant_order_search(dominant_search, {"n": choice})
            # Each order as `:g` writes it, as the order cut computed for it is named (Order analysis's too).
            orders = ComparedOrders.found_orders({format_channel_name(label): [float(f"{order:g}") for order in found]
                                                  for label, found in search.orders.items()})
            order_cuts = request.plan_order_cuts(orders.computed)
        else:
            assert not isinstance(choice, int) and named is not None
            orders, order_cuts = choice, named
        order_cut_set = yield run.computation(order_cuts)
        overall_set = yield run.computation(overall)
        spectrogram_set = (yield run.computation(spectrogram)) if spectrogram is not None else None
        overall_max: EvaluatedViews = yield run.evaluate(overall_set, EVALUATION_MAX)
        cuts: EvaluatedViews = yield run.evaluate(order_cut_set, EVALUATION_MAX)
        maxima = [*maxima_of(cuts), *maxima_of(overall_max)]

        def shows(channel: str, order: Optional[float]) -> bool:
            return order is None or any(orders_equal(order, own) for own in orders.of(channel))

        pngs: List[GraphPng] = yield run.channel_pngs([order_cut_set, overall_set], None, compared.legend,
                                                      MEASUREMENT_COMPARISON_LOOK, comparing=shows)
        appendix = None
        if spectrogram_set is not None:
            # Each channel's graph holds its own orders' cuts and its Overall Level, as Order analysis's does.
            pick = {channel: [*orders.of(channel), OVERALL_LEVEL_PICK]
                    for channel in dict.fromkeys(png.channel for png in pngs if png.channel is not None)}
            own = yield run.channel_pngs([spectrogram_set, order_cut_set, overall_set], pick,
                                         ORDER_ANALYSIS_LEGEND, ORDER_ANALYSIS_LOOK)
            appendix = _measurement_pictures(own, measurement_numbers)
        graphs = [ComparedGraph(png.channel, png.order, png.data) for png in pngs if png.channel is not None]
        if field_to_fix is not None:
            run.warnings.append(build_too_many_curves_warning(len(covered), *field_to_fix))
        report = build_measurement_comparison_report(request.title, datetime.date.today(), compared,
                                                     orders, graphs, maxima, appendix,
                                                     cuts.only_view.resolved_range_note)
        yield run.write(lambda: report, f"Report '{request.base}' of '{request.selection.name}'",
                        lambda file, slides: build_written_comparison(request.written, ComparisonFacts(
                            name=request.base, template=request.template_name,
                            selection=request.selection.name, measurements=len(covered),
                            channels=len({graph.channel for graph in graphs}), slides=slides,
                            file=file, result_sets=[(ref.label, ref.kind) for ref in run.made],
                            dsp=request.dsp.name, orders=orders.computed, dominant_orders=orders.dominant),
                            run.warnings))

    return work


def _computed_kinds(arguments: Mapping[str, Any]) -> Tuple[str, ...]:
    """The order cuts and Overall Level; with per_measurement the spectrogram too."""
    return (*_KINDS, COMPUTE_SPECTROGRAM) if arguments.get(REPORT_PER_MEASUREMENT) else _KINDS


MEASUREMENT_COMPARISON = ReportTemplate(title=MEASUREMENT_COMPARISON_TITLE, kinds=_computed_kinds,
                                        plan=plan_measurement_comparison)


def _resolve_order_choice(request: ReportRequest) -> Union[ComparedOrders, int]:
    """
    What the Agent chose: the named orders (numbers above 0, each once) or
    how many Dominant orders to find (as evaluate takes `n`); that it is
    exactly one the common argument check settled (TOOL_COMBINATIONS).
    """
    arguments = request.arguments
    if REPORT_DOMINANT_COUNT in arguments:
        count = arguments[REPORT_DOMINANT_COUNT]
        problem = resolve_parameter_problem("n", count)
        if problem:
            raise ToolError(build_dominant_count_error(request.written, problem))
        return count
    orders = arguments[REPORT_ORDERS]
    if not is_order_list(orders):
        raise ToolError(build_orders_error(request.written))
    return ComparedOrders.named_orders([float(order) for order in dict.fromkeys(orders)])


def _measurement_numbers(sources: Sequence[SourceEntry]) -> Dict[str, int]:
    """Each compared measurement's index among `sources`, by its Source ID."""
    return {source.id: number for number, source in enumerate(sources)}


def _measurement_pictures(pngs: Sequence[GraphPng], numbers: Mapping[str, int]
                          ) -> Dict[MeasurementChannel, ChannelPictures]:
    """Each compared measurement's (`numbers` by Source ID) and channel's spectrogram and graph."""
    by_source: Dict[str, List[GraphPng]] = {}
    for png in pngs:
        if png.source_id in numbers:
            by_source.setdefault(png.source_id, []).append(png)
    return {MeasurementChannel(numbers[source_id], channel): pictures for source_id, own in by_source.items()
            for channel, pictures in resolve_channel_pictures(own).items()}


def _measurement_index(host: AgentHost, index: Mapping[str, int]) -> Callable[[SingleValue], Optional[int]]:
    """Which compared measurement (`index` by Source ID) the curve a Single value was read from is of; None for none."""

    def measurement_of(single: SingleValue) -> Optional[int]:
        entry = host.session.source_location.entry_for_path(single.block.source.file_path)
        return index.get(entry.id) if entry is not None else None

    return measurement_of


def _compared_fields(host: AgentHost, sources: Sequence[SourceEntry]) -> List[ComparedField]:
    """
    Each metadata field (Raw and Excel) of the Data Pool over the measurement
    entries `sources`, in the order the Filter offers them; a field identifies a
    measurement when every measurement of the Data Pool that has it has a
    value of its own. A field with several values in one measurement is its
    channels', not a condition of the measurement: it is left out.
    """
    schema = resolve_pool_schema(host)
    pool = resolve_pool_sources(host)
    fields = []
    for column in resolve_pool_columns(schema):
        if column.source == COLUMN_BUILT_IN:
            continue
        values = tuple(_measurement_value(source, column.key, schema) for source in sources)
        if any(isinstance(value, list) for value in values):
            continue
        pool_values = [value for value in (_measurement_value(source, column.key, schema) for source in pool)
                       if value is not None and not isinstance(value, list)]
        fields.append(ComparedField(column.key, column.label, values,
                                    identifies=len(pool_values) > 1 and len(set(pool_values)) == len(pool_values)))
    return fields


def _measurement_value(source: Any, key: str, schema: Any) -> Any:
    """The measurement's value of the field `key` as the Filter shows it; a list when its channels differ."""
    return resolve_shown_value(resolve_column_values(source, key, schema))

