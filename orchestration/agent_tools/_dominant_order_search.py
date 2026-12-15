"""
The Dominant-order search over a Measurement selection (#1231, CONTEXT.md
Dominant order): for each channel of the selection, the Dominant orders of
the envelope over its measurements -- each order's highest level in any of
them -- with the existing detector and its parameters, behind
evaluate(selection=...).

Nothing is written to the project: the rpm-tracked spectrograms are planned
as compute plans them (`plan_computation`, the selection's channels and the
chosen DSP parameters) and run through the same graph by
`run_unsaved_computation`, a job step per measurement; each spectrogram is
reduced to its order maps on the worker as soon as it is made, so none is
held: what waits for the envelope is a few arrays per channel and
measurement. The level and rpm of each found order are then read
by the Dominant orders' value path on the spectrogram holding its peak,
computed again for those measurements and channels only.
"""

import dataclasses
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Sequence, Tuple

from core.block_kinds import KIND_SPECTROGRAM
from core.data_block import build_block_header
from core.evaluation import CurveIdentity, EvaluationTable, SingleValue
from signal_processing.evaluation import (
    DEFAULT_ORDER_WIDTH,
    OrderEnvelope,
    build_order_envelope,
    detect_from_order_envelope,
    join_order_envelopes,
    order_rows_from_spectrogram,
    rank_dominant_rows,
)
from view_models.agent_tools import (
    COMPUTE,
    COMPUTE_SPECTROGRAM,
    DSP_DEFAULTS,
    EVALUATE,
    EVALUATION_DOMINANT_ORDERS,
    NOT_FOUND,
    build_computation_gap_lines,
    build_invalid_samples_warning,
    build_tool_error,
)
from view_models.evaluation import DEFAULT_AMPLITUDE_MODE, DEFAULT_SPECTRUM_FORMAT
from view_models.trace_filter import ItemHeader, build_item_header

from ._agent_host import AgentHost
from ._agent_jobs import AgentJob, run_as_job
from ._computation_run import (
    RPM_TRACKED,
    DspChoice,
    Keep,
    PlannedComputation,
    UnsavedComputation,
    narrow_computation_channels,
    plan_computation,
    resolve_dsp_choice,
    run_unsaved_computation,
)
from ._curve_pick import CURVES_ARGUMENT, resolve_curves_argument, resolve_picked_channel_labels
from ._project_lookup import resolve_selection
from ._evaluation_tools import (
    build_evaluate_answer,
    build_evaluated_views,
    resolve_curve_identities,
    resolve_evaluation_parameters,
    run_evaluate,
)
from ._tool_call import ToolCall, ToolError, build_invalid_argument

# The identity a value row carries until the caller names its curve.
_UNNAMED = CurveIdentity(channel="", direction="", measurement="", source="", parameter_set="",
                         order_or_band=None)
# Per channel label, its Dominant orders, strongest first, each with the
# index of the measurement holding its peak.
_HeldOrders = Mapping[str, Tuple[Tuple[float, int], ...]]


@dataclass(frozen=True)
class OrderValues:
    """
    The order rows of one channel read on one spectrogram (`header`): the
    level and rpm of each Dominant order that spectrogram's measurement
    holds the peak of, the rows' identities still unnamed.
    """

    channel: str
    header: ItemHeader
    rows: Tuple[SingleValue, ...]


@dataclass(frozen=True)
class DominantOrdersFound:
    """
    What the search found: per channel label, in the selection's channel
    order, its Dominant orders, strongest first; the `OrderValues` of each
    channel and measurement holding a peak; how many measurements were
    searched; what could not be computed and which measurements had gaps.
    """

    orders: Mapping[str, Tuple[float, ...]]
    values: Sequence[OrderValues]
    measurements: int
    warnings: Sequence[str]


def plan_dominant_order_search(host: AgentHost, written: str, selection: str, dsp: DspChoice, *,
                               tool: str) -> PlannedComputation:
    """
    The rpm-tracked spectrogram computation over the saved Measurement
    selection `selection` with `dsp` -- run by the search, never written; a
    selection that cannot run is `tool`'s invalid_argument, saying why.
    """
    return plan_computation(host, written, COMPUTE_SPECTROGRAM, selection, "", dsp, RPM_TRACKED, tool=tool)


def run_dominant_order_search(job: AgentJob, written: str, planned: PlannedComputation,
                              parameters: Mapping[str, Any], found: Callable[[DominantOrdersFound], None]) -> None:
    """
    Runs the search planned by `plan_dominant_order_search` on `job`'s runner
    with the Dominant orders' `parameters` (checked by the caller), then
    hands what it found to `found` on the owning thread. Not one spectrogram
    computed is not_found. The envelopes are joined in the measurements'
    order, whichever finishes first, so the same selection gives the same
    answer.
    """
    def keep_envelope(index: int) -> Keep:
        def keep(label: str, _meta: Any, blocks: list) -> Tuple[str, Any]:
            envelope = None
            for block in blocks:
                envelope = join_order_envelopes(envelope, build_order_envelope(block, index, **parameters))
            return label, envelope
        return keep

    def detected(run: UnsavedComputation) -> None:
        warnings = [*build_computation_gap_lines(run.gaps.skipped, run.gaps.partial),
                    *(build_invalid_samples_warning(source_id) for source_id in run.invalid_samples)]
        envelopes: Dict[str, OrderEnvelope] = {}
        for kept in run.kept:
            for per_channel in kept.values():
                for label, envelope in per_channel:
                    if envelope is not None:
                        envelopes[label] = join_order_envelopes(envelopes.get(label), envelope)
        if not envelopes:
            raise _not_found(written, "No rpm-tracked spectrogram of the selection could be computed: "
                                      + (" ".join(warnings) or "it holds no channel to compute."))
        held: _HeldOrders = {label: detect_from_order_envelope(envelope, **parameters)
                             for label, envelope in envelopes.items()}
        _run_holder_values(job, written, planned, held, parameters,
                           lambda values: found(DominantOrdersFound(
                               orders={label: tuple(order for order, _holder in orders)
                                       for label, orders in held.items()},
                               values=values, measurements=len(run.kept), warnings=warnings)))

    run_unsaved_computation(job, planned, keep_envelope, detected, label="search Dominant orders")


def _run_holder_values(job: AgentJob, written: str, planned: PlannedComputation, held: _HeldOrders,
                       parameters: Mapping[str, Any], valued: Callable[[List[OrderValues]], None]) -> None:
    """
    The `OrderValues` of every found order, read on the spectrogram of the
    measurement holding its peak: those measurements' spectrograms computed
    again, only of the channels they hold a peak of. A holder that fails now
    is not_found, saying why.
    """
    wanted: Dict[int, Dict[str, List[float]]] = {}
    for label, orders in held.items():
        for order, holder in orders:
            wanted.setdefault(holder, {}).setdefault(label, []).append(order)
    order_width = float(parameters.get("order_width", DEFAULT_ORDER_WIDTH))

    def keep_rows(index: int) -> Keep:
        orders_by_label = wanted[index]

        def keep(label: str, _meta: Any, blocks: list) -> List[OrderValues]:
            return [OrderValues(label, build_item_header(build_block_header(block)),
                                order_rows_from_spectrogram(block, _UNNAMED, orders_by_label[label], order_width))
                    for block in blocks if block.kind == KIND_SPECTROGRAM]
        return keep

    def read(run: UnsavedComputation) -> None:
        failures = build_computation_gap_lines(run.gaps.skipped, run.gaps.partial)
        if failures:
            raise _not_found(written, "The measurement holding a Dominant order could not be computed again "
                                      "to read its level: " + " ".join(failures))
        valued([values for kept in run.kept for per_channel in kept.values()
                for found_values in per_channel for values in found_values])

    run_unsaved_computation(job, planned, keep_rows, read, label="read Dominant orders",
                            channels={index: set(labels) for index, labels in wanted.items()})


def _not_found(written: str, message: str) -> ToolError:
    return ToolError(build_tool_error(NOT_FOUND, message, project=written,
                                      next_step="Tell the user why; choose another selection."))


def run_evaluate_over_source(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """
    evaluate: over a Measurement selection the Dominant-order search, else
    `run_evaluate` over the curves Result sets and Imported results hold;
    `dsp` only chooses how a selection's spectrograms are computed. Which
    arguments go with `selection` the common check settled (TOOL_COMBINATIONS).
    """
    if arguments.get("selection"):
        _run_selection_evaluate(call, host, arguments)
        return
    run_evaluate(call, host, arguments)


def _run_selection_evaluate(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """
    evaluate(selection, evaluation=dominant_orders, parameters, dsp, curves):
    the Dominant orders of each channel -- those `curves` picks -- over the
    Measurement selection's measurements, searched without writing anything
    (#1231, #1244).
    """
    written = arguments["project"]
    chosen = arguments.get("evaluation") or EVALUATION_DOMINANT_ORDERS
    if chosen != EVALUATION_DOMINANT_ORDERS:
        raise build_invalid_argument(
            written, f"Over a Measurement selection only {EVALUATION_DOMINANT_ORDERS} runs: "
                     f"{chosen} reads curves a Result set holds.",
            f"Call {COMPUTE} over the selection and {EVALUATE} its Result set, or call "
            f'{EVALUATE} with evaluation="{EVALUATION_DOMINANT_ORDERS}".')
    parameters = resolve_evaluation_parameters(written, chosen, arguments.get("parameters") or {}, EVALUATE)
    selection = resolve_selection(host, written, arguments["selection"], EVALUATE)
    planned = plan_dominant_order_search(host, written, selection.name,
                                         resolve_dsp_choice(host, arguments.get("dsp", DSP_DEFAULTS)), tool=EVALUATE)
    planned, pick_warnings = _narrow_to_picked_channels(written, planned, arguments)

    def work(job: AgentJob) -> None:
        def found(search: DominantOrdersFound) -> None:
            schema, _pairs, identities = resolve_curve_identities(
                host, [], [values.header for values in search.values])
            named: Dict[str, List[SingleValue]] = {}
            for values, identity in zip(search.values, identities, strict=True):
                named.setdefault(values.channel, []).extend(dataclasses.replace(
                    row, identity=dataclasses.replace(identity, order_or_band=row.identity.order_or_band))
                    for row in values.rows)
            # Channel by channel in the selection's order, each strongest first.
            rows = [row for label in search.orders for row in rank_dominant_rows(named.get(label, ()))]
            table = EvaluationTable(evaluation_name=chosen, params=dict(parameters), rows=tuple(rows))
            job.succeed(build_evaluate_answer(arguments, [selection.name], build_evaluated_views(
                host, {chosen: table}, parameters, DEFAULT_SPECTRUM_FORMAT,
                arguments.get("amplitude", DEFAULT_AMPLITUDE_MODE), schema, [],
                [*pick_warnings, *search.warnings])))

        run_dominant_order_search(job, written, planned, parameters, found)

    run_as_job(call, written, work)


def _narrow_to_picked_channels(written: str, planned: PlannedComputation, arguments: Mapping[str, Any]
                               ) -> Tuple[PlannedComputation, List[str]]:
    """
    `planned` searching only the channels `curves` picks (#1244), every one
    without it, and a warning for each channel it names that the selection
    lacks. The search finds the orders itself, so a channel listing orders
    or an Overall Level is refused; a pick none of whose channels the
    selection holds is not_found.
    """
    pick = resolve_curves_argument(arguments, written, EVALUATE)
    if pick is None:
        return planned, []
    listing = [channel for channel, entries in pick.items() if entries]
    if listing:
        empty = ", ".join(f'"{channel}": []' for channel in pick)
        raise build_invalid_argument(
            written, f"Over a Measurement selection `{CURVES_ARGUMENT}` only picks channels: "
                     f"{EVALUATION_DOMINANT_ORDERS} finds the orders itself, so "
                     f"{', '.join(repr(channel) for channel in listing)} cannot list orders or an Overall Level.",
            f"Call {EVALUATE} again with {CURVES_ARGUMENT}={{{empty}}}.")
    labels = list(dict.fromkeys(label for step in planned.chain.batch.steps for label in step.channel_labels))
    picked = resolve_picked_channel_labels(pick, labels)
    if not picked.labels:
        raise ToolError(build_tool_error(
            NOT_FOUND, f"No channel `{CURVES_ARGUMENT}` names is in the selection: " + " ".join(picked.warnings),
            project=written, next_step=f"Call {EVALUATE} again naming channels the selection holds."))
    return narrow_computation_channels(planned, picked.labels), picked.warnings
