"""
The Order analysis Report template (spec #1206): a Report of one run. Over a
Measurement selection of exactly one measurement it computes an rpm-tracked
spectrogram and Overall Level, finds each channel's 3 Dominant orders in the
spectrogram and computes one order-cut Result set over their union -- each
step compute's and evaluate's own path. Each channel's slide gets its
spectrogram and a graph of its Dominant orders' order cuts and its Overall
Level, drawn per measurement and channel with the curve pick
(`ReportRun.channel_pngs` over `_graph_pngs.py`, as export png's `per_channel`),
in RMS, linear, without dB, as the Max under it is evaluated. Naming, refusal, DSP choice, the job, take-back, the Slide master
and writing the `.pptx` are the frame's (`_report_run.py`).
"""

import dataclasses
import datetime
from typing import Any, Dict, Generator, Sequence

from view_models.agent_tools import (
    COMPUTE_ORDER_CUT,
    COMPUTE_OVERALL_LEVEL,
    COMPUTE_SPECTROGRAM,
    EVALUATION_DOMINANT_ORDERS,
    EVALUATION_MAX,
    ReportFacts,
    build_no_dominant_orders_error,
    build_several_measurements_error,
    build_written_report,
)
from view_models.report import (
    DOMINANT_ORDER_COUNT,
    ORDER_ANALYSIS_LEGEND,
    ORDER_ANALYSIS_LOOK,
    ORDER_ANALYSIS_TITLE,
    ChannelPictures,
    EvaluatedMaxima,
    build_channel_graph_pick,
    build_order_analysis_report,
    resolve_dominant_orders,
    resolve_order_union,
)

from ._computation_run import RPM_TRACKED
from ._evaluation_tools import EvaluatedViews
from ._graph_pngs import GraphPng
from ._report_run import ReportWork, ReportRequest, ReportRun, ReportStep, ReportTemplate
from ._tool_call import ToolError

_KINDS = (COMPUTE_SPECTROGRAM, COMPUTE_OVERALL_LEVEL, COMPUTE_ORDER_CUT)


def plan_order_analysis(request: ReportRequest) -> ReportWork:
    """The Order analysis job over `request`; refuses a selection of other than one measurement."""
    spectrogram = request.plan(COMPUTE_SPECTROGRAM, RPM_TRACKED)
    overall = request.plan(COMPUTE_OVERALL_LEVEL, RPM_TRACKED)
    covered = spectrogram.covered
    if len(covered) != 1:
        raise ToolError(build_several_measurements_error(request.written, request.template_name,
                                                         request.selection.name, len(covered)))
    measurement = request.resolve_measurement_name(covered[0])

    def work(run: ReportRun) -> Generator[ReportStep, Any, None]:
        spectrogram_set = yield run.computation(spectrogram)
        overall_set = yield run.computation(overall)
        found: EvaluatedViews = yield run.evaluate(spectrogram_set, EVALUATION_DOMINANT_ORDERS,
                                                   {"n": DOMINANT_ORDER_COUNT})
        dominant_table = found.tables.get(EVALUATION_DOMINANT_ORDERS)
        dominant = resolve_dominant_orders(dominant_table) if dominant_table else {}
        orders = list(resolve_order_union(dominant))
        if dominant_table is None or not orders:
            raise ToolError(build_no_dominant_orders_error(request.written, spectrogram_set.label))
        order_cut_set = yield run.computation(request.plan_order_cuts(orders))
        overall_max: EvaluatedViews = yield run.evaluate(overall_set, EVALUATION_MAX)
        # Each channel's order cuts of its own Dominant orders, out of the one Result set over their union.
        cuts: EvaluatedViews = yield run.evaluate(order_cut_set, EVALUATION_MAX,
                                                  pick={channel: list(own) for channel, own in dominant.items()})
        maxima = EvaluatedMaxima(overall=overall_max.tables[EVALUATION_MAX], overall_view=overall_max.only_view,
                                 order_cuts=cuts.tables[EVALUATION_MAX], order_cuts_view=cuts.only_view,
                                 dominant_orders_table=dominant_table)
        pngs = yield run.channel_pngs([spectrogram_set, overall_set, order_cut_set],
                                      build_channel_graph_pick(maxima.overall, dominant),
                                      ORDER_ANALYSIS_LEGEND, ORDER_ANALYSIS_LOOK)
        pictures = resolve_channel_pictures(pngs)
        yield run.write(lambda: build_order_analysis_report(request.title, measurement, datetime.date.today(),
                                                            maxima, pictures),
                        f"Report '{request.base}' of '{measurement}'",
                        lambda file, _slides: build_written_report(request.written, ReportFacts(
                            name=request.base, template=request.template_name, measurement=measurement,
                            file=file, result_sets=[(ref.label, ref.kind) for ref in run.made],
                            dsp=request.dsp.name, orders=orders), run.warnings))

    return work


ORDER_ANALYSIS = ReportTemplate(title=ORDER_ANALYSIS_TITLE, kinds=lambda _arguments: _KINDS,
                                plan=plan_order_analysis)


def resolve_channel_pictures(pngs: Sequence[GraphPng]) -> Dict[str, ChannelPictures]:
    """Each channel's spectrogram and graph, keyed by its Channel name."""
    pictures: Dict[str, ChannelPictures] = {}
    for png in pngs:
        if png.channel is None:
            continue
        held = pictures.get(png.channel, ChannelPictures())
        pictures[png.channel] = (dataclasses.replace(held, spectrogram=png.data) if png.spectrogram
                                 else dataclasses.replace(held, graph=png.data))
    return pictures
