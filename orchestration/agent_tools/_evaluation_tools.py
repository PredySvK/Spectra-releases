"""
evaluate over the open project (mcp-tools §1.353 b.4, b.5, b.7): Evaluations
over Result sets and over measurements' Imported results, their rows the
Evaluation card's Export XLSX values.

The curves reach the Evaluation the way they reach the card, through the
one path export takes too (`run_picked_curves`): a Result set lands as Load
Result Sets lands it, an Imported result as a dropped channel -- a curve as
a curve, a spectrogram as a spectrogram; a spectrogram goes in as the card
wraps a spectrogram dock's block. The pairs, the table and its shaping are the
card's own functions, with the user's units and the card's default Format
and Amplitude.

A job (mcp-server §1.359): the curves are read and the Evaluations run on
the host's job runner, so a GUI host's window stays responsive; what goes
on the card's table and its shaping run on the owning thread. A short one
answers within the call, a long one with its `job_id`.
"""

import inspect
import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from core.evaluation import CurveIdentity, EvaluationTable
from core.jobs import job_step
from orchestration.trace_filter import resolve_curve_metadata_sources
from session.settings import UNIT_PREFERENCE_KEYS, build_unit_preferences
from signal_processing.evaluation import EVALUATIONS, evaluate
from view_models.agent_tools import (
    COMPUTE,
    EVALUATE,
    EVALUATION_COLUMN,
    EVALUATION_TYPED_ORDERS,
    NOT_FOUND,
    EvaluatedTable,
    EvaluationFacts,
    build_evaluation_table,
    build_tool_error,
)
from view_models.evaluation import (
    DEFAULT_AMPLITUDE_MODE,
    DEFAULT_SPECTRUM_FORMAT,
    NO_VALUE_CELL,
    EvaluationTableView,
    build_table_view,
    curve_identities_for_items,
    resolve_shown_cells,
)

from ._agent_host import AgentHost
from ._agent_jobs import AgentJob, run_as_job, run_job_steps
from ._curve_pick import resolve_curves_argument, resolve_item_header
from ._curve_reads import CurveSources, PickedCurves, run_picked_curves, run_spectrogram_processing
from ._graph_pngs import GraphDisplay, keep_drawn_curves
from ._tool_call import ToolCall, ToolError, build_invalid_argument
from ._tool_paging import resolve_page_window
from ._tool_path import resolve_project

# Arguments of an extract function that are not the Agent's to set.
_NOT_PARAMETERS = frozenset({"block", "identity", "amplitude_mode", "detector"})
_EXAMPLE_ORDERS = '{"orders": [2, 4]}'


@dataclass(frozen=True)
class EvaluatedViews:
    """
    What the Evaluations ran to: one card table view per Evaluation, in the
    order they ran, with its `EvaluationFacts`; `skipped` names each
    Evaluation that fit but did not run and why, `warnings` what could not
    be read. `tables` holds each Evaluation's table itself, by name -- its
    rows' identities and blocks, before the card's units shape them.
    """

    views: Sequence[Tuple[str, EvaluationTableView]]
    evaluations: Sequence[EvaluationFacts]
    skipped: Sequence[str]
    warnings: Sequence[str]
    tables: Mapping[str, EvaluationTable]

    @property
    def only_view(self) -> EvaluationTableView:
        """The card view of the one Evaluation that ran; more than one is a bug."""
        ((_name, view),) = self.views
        return view


def run_evaluate(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """
    evaluate(project, result_sets | measurements, curves, evaluation,
    parameters, format, amplitude, page...) over the curves read; the
    tool's entry is `run_evaluate_over_source`.
    """
    written = arguments["project"]
    resolve_project(host, written)
    result_sets = resolve_source_names(arguments, "result_sets", written, EVALUATE)
    measurements = resolve_source_names(arguments, "measurements", written, EVALUATE)
    spectrum_format = arguments.get("format", DEFAULT_SPECTRUM_FORMAT)
    amplitude_mode = arguments.get("amplitude", DEFAULT_AMPLITUDE_MODE)
    chosen, given = arguments.get("evaluation"), arguments.get("parameters")
    pick = resolve_curves_argument(arguments, written, EVALUATE)

    sources = CurveSources(result_sets, measurements, pick)

    def work(job: AgentJob) -> None:
        run_evaluated_views(job, host, written, sources, chosen, given,
                            spectrum_format, amplitude_mode,
                            lambda evaluated: job.succeed(build_evaluate_answer(
                                arguments, sources.names, evaluated)),
                            tool=EVALUATE)

    run_as_job(call, written, work)


def build_evaluate_answer(arguments: Mapping[str, Any], sources: Sequence[str],
                          evaluated: EvaluatedViews) -> Dict[str, Any]:
    """
    evaluate's answer: one page of the card views' export rows, one Evaluation
    after another, the numbers rounded as the card shows them. EVALUATION_COLUMN
    leads only when more than one Evaluation ran; `evaluations` names a lone one.
    """
    written = arguments["project"]
    named = len(evaluated.views) > 1
    columns: Sequence[str] = ()
    rows: List[List[Any]] = []
    for name, view in evaluated.views:
        columns = ((EVALUATION_COLUMN,) if named else ()) + tuple(view.export_headers)
        rows.extend([*((name,) if named else ()),
                     *(None if value == NO_VALUE_CELL else value for value in resolve_shown_cells(row))]
                    for row in view.export_rows)
    window = resolve_page_window(arguments, len(rows), project=written)
    return build_evaluation_table(written, EvaluatedTable(
        sources=sources, spectrum_format=arguments.get("format", DEFAULT_SPECTRUM_FORMAT),
        evaluations=evaluated.evaluations,
        columns=columns, rows=rows, skipped=evaluated.skipped, warnings=evaluated.warnings,
        over_selection="selection" in arguments), window)


def run_evaluated_views(job: AgentJob, host: AgentHost, written: str,
                        sources: CurveSources, chosen: Optional[str], given: Optional[Mapping[str, Any]],
                        spectrum_format: str, amplitude_mode: str,
                        evaluated: Callable[[EvaluatedViews], None], *, tool: str) -> None:
    """
    The Evaluations `chosen` (every one that fits when None) over the curves
    of `sources` its pick keeps (`run_picked_curves`) and a graph tab of them
    draws in `spectrum_format` (`keep_drawn_curves`), each as the card's
    table view in the user's units -- evaluate's rows and export's XLSX --
    handed to `evaluated` on the owning thread. The curves are read
    and the Evaluations run on `job`'s runner, the curves together, then the
    spectrograms one at a time (mcp-server §1.359). A refusal names `tool` as
    the one to call again.
    """
    def read(picked: PickedCurves) -> None:
        read_warnings = list(picked.warnings)
        picked = keep_drawn_curves(host, picked, GraphDisplay(spectrum_format=spectrum_format), read_warnings)
        traces, spectrograms = picked.traces, list(picked.spectrograms)
        if not traces and not spectrograms:
            raise _nothing_read(written, read_warnings)

        # Chosen over every item, so a refusal comes before any work; the answer is chosen
        # again once the spectrograms are read, over the ones that could be.
        names, _skipped = _resolve_evaluations(written, chosen, _kinds_of([*traces, *spectrograms]), tool)
        parameters = resolve_evaluation_parameters(written, chosen, given or {}, tool) if chosen else {}
        schema, curve_pairs, spectrogram_identities = resolve_curve_identities(host, traces, spectrograms)

        def evaluate_spectrogram(index: int, spectrogram: Any) -> Tuple[str, List[EvaluationTable]]:
            pairs = [(spectrogram.block, spectrogram_identities[index])]
            return spectrogram.block.kind, [evaluate(name, pairs, parameters) for name in names]

        def curves_evaluated(tables: List[EvaluationTable], errors: Dict[int, str]) -> None:
            if errors:
                # An Evaluation that raises over curves read cleanly is a bug, not a fact about the data.
                raise RuntimeError("; ".join(f"{names[index]}: {message}"
                                             for index, message in sorted(errors.items())))

            def spectrograms_evaluated(parts: List[Tuple[str, List[EvaluationTable]]], unread: List[str]) -> None:
                warnings = [*read_warnings, *unread]
                if not traces and not parts:
                    raise _nothing_read(written, warnings)
                kinds = _kinds_of(traces) | {kind for kind, _tables in parts}
                answering, skipped = _resolve_evaluations(written, chosen, kinds, tool)
                joined = {name: table.joined([part_tables[index] for _kind, part_tables in parts])
                          for index, (name, table) in enumerate(zip(names, tables, strict=True))}
                evaluated(build_evaluated_views(host, {name: joined[name] for name in answering}, parameters,
                                       spectrum_format, amplitude_mode, schema, skipped, warnings))

            run_spectrogram_processing(job, spectrograms, spectrograms_evaluated,
                                       process=evaluate_spectrogram)

        run_job_steps(job, "evaluate",
                      [job_step(EVALUATIONS[name].label, evaluate, name, curve_pairs, parameters)
                       for name in names], curves_evaluated)

    run_picked_curves(job, host, written, sources, read, tool=tool)


def build_evaluated_views(host: AgentHost, tables: Mapping[str, EvaluationTable], parameters: Mapping[str, Any],
                 spectrum_format: str, amplitude_mode: str, schema: Any, skipped: Sequence[str],
                 warnings: Sequence[str]) -> EvaluatedViews:
    """Each Evaluation's table as the card's view in the user's units, in the order of `tables`."""
    host.settings.reload(UNIT_PREFERENCE_KEYS)  # the window may have changed the units since
    preferences = build_unit_preferences(host.settings, host.session.x_axis_unit)
    views: List[Tuple[str, EvaluationTableView]] = []
    facts: List[EvaluationFacts] = []
    for name, table in tables.items():
        view = build_table_view(table, spectrum_format, amplitude_mode, preferences, (), schema)
        views.append((name, view))
        facts.append(EvaluationFacts(name, EVALUATIONS[name].label,
                                     _effective_parameters(name, parameters), len(view.export_rows)))
    return EvaluatedViews(views, facts, skipped, warnings, dict(tables))


def _nothing_read(written: str, warnings: Sequence[str]) -> ToolError:
    """The not_found when no curve and no spectrogram of the sources could be read."""
    return ToolError(build_tool_error(
        NOT_FOUND, "Nothing to evaluate could be read: " + " ".join(warnings), project=written,
        next_step=f"Call {COMPUTE} to compute the Result set again, or choose other sources."))


def _kinds_of(items: Sequence[Any]) -> set:
    """The block kinds of graph items -- traces or spectrograms."""
    return {item.block.kind for item in items}


def resolve_curve_identities(host: AgentHost, traces: Sequence[Any], spectrograms: Sequence[Any]
                        ) -> Tuple[Any, List[Tuple[Any, CurveIdentity]], List[CurveIdentity]]:
    """
    The metadata schema, the traces' (block, identity) pairs and the
    spectrograms' identities, worked out in one pass over the traces and the
    spectrograms' headers together, as the card pairs a graph's items: a
    Parameter Set is numbered among all of them, before any spectrogram is read.
    """
    sources = resolve_curve_metadata_sources(host.session, host.pool)
    if sources is None:
        # An Agent host always holds a session and a pool; None here is a bug.
        raise RuntimeError("evaluate ran without a project session or a Data Pool.")
    schema, identity_context = sources
    curves = [trace for trace in traces if trace.block is not None]
    headers = [resolve_item_header(spectrogram) for spectrogram in spectrograms]
    # One pair per item holding a block, in order: every item here holds one.
    pairs = curve_identities_for_items([*curves, *headers], identity_context.sources_by_path,
                                       identity_context.result_set_labels, schema)
    return schema, pairs[:len(curves)], [identity for _block, identity in pairs[len(curves):]]


def resolve_source_names(arguments: Mapping[str, Any], key: str, written: str, tool: str) -> List[str]:
    """`arguments[key]` as a list of names without repeats; every item must be a string."""
    values = arguments.get(key) or []
    if not all(isinstance(value, str) for value in values):
        raise build_invalid_argument(written, f"Every item of `{key}` must be a string.",
                                     f"Call {tool} again with `{key}` as a list of names.")
    return list(dict.fromkeys(values))


# ---- which Evaluations, with which parameters ------------------------------

def _resolve_evaluations(written: str, chosen: Any, kinds: set, tool: str) -> Tuple[List[str], List[str]]:
    """The Evaluations that run over curves of `kinds`, and why any that fit did not."""
    if chosen:
        accepted = EVALUATIONS[chosen].accepted_block_kinds
        if not kinds & set(accepted):
            raise build_invalid_argument(written,
                                         f"{EVALUATIONS[chosen].label} reads {', '.join(accepted)} curves; "
                                         f"these sources hold {', '.join(sorted(kinds))}.",
                                         f"Call {tool} without `evaluation` to run every Evaluation that fits.")
        return [chosen], []
    names, skipped = [], []
    for name, spec in EVALUATIONS.items():
        if not kinds & set(spec.accepted_block_kinds):
            continue
        if name == EVALUATION_TYPED_ORDERS:
            skipped.append(f"{EVALUATION_TYPED_ORDERS} did not run: it needs `orders`, "
                           f'e.g. parameters={_EXAMPLE_ORDERS}.')
            continue
        names.append(name)
    if not names and not skipped:
        raise build_invalid_argument(written, f"No Evaluation reads {', '.join(sorted(kinds))} curves.",
                                     f"Call {tool} over a Result set of spectra, order cuts, Overall Level "
                                     "or spectrograms.")
    return names, skipped


def _signature_defaults(name: str) -> Dict[str, Any]:
    """The parameters `name`'s extraction takes from the Agent, with their defaults."""
    return {parameter.name: parameter.default
            for parameter in inspect.signature(EVALUATIONS[name].extract).parameters.values()
            if parameter.name not in _NOT_PARAMETERS
            and parameter.kind in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY)}


def _effective_parameters(name: str, given: Mapping[str, Any]) -> Dict[str, Any]:
    """What `name` ran with: its defaults, the given ones over them; no value is left out."""
    merged = {**_signature_defaults(name), **given}
    return {key: list(value) if isinstance(value, tuple) else value
            for key, value in merged.items() if value is not None}


def resolve_evaluation_parameters(written: str, name: str, given: Mapping[str, Any], tool: str) -> Dict[str, Any]:
    """`given` checked for the Evaluation `name`, or an invalid_argument saying what is wrong."""
    allowed = _signature_defaults(name)
    for key, value in given.items():
        if key not in allowed:
            raise build_invalid_argument(written, f"{EVALUATIONS[name].label} has no parameter '{key}'.",
                                         f"Call {tool} with only its parameters"
                                         + ("." if allowed else ", it takes none."),
                                         valid=list(allowed))
        problem = resolve_parameter_problem(key, value)
        if problem:
            raise build_invalid_argument(written, f"The parameter '{key}' {problem}.",
                                         f"Call {tool} again with a valid '{key}'.")
    if name == EVALUATION_TYPED_ORDERS and not given.get("orders"):
        raise build_invalid_argument(written, f"{EVALUATIONS[name].label} needs `orders`: the orders to follow.",
                                     f"Call {tool} again with parameters={_EXAMPLE_ORDERS}.")
    if "order_min" in given or "order_max" in given:
        low = given.get("order_min", allowed.get("order_min"))
        high = given.get("order_max", allowed.get("order_max"))
        if high <= low:
            raise build_invalid_argument(written, f"order_max ({high:g}) must be above order_min ({low:g}).",
                                         f"Call {tool} again with order_min < order_max.")
    # As on the card: a min_distance of 0 is Auto, 5 % of the curve's X range.
    return {key: value for key, value in given.items() if not (key == "min_distance" and value == 0)}


def resolve_parameter_problem(key: str, value: Any) -> str:
    """Why `value` cannot be the Evaluation parameter `key` (`n`: a count); empty when it can."""
    if key == "orders":
        return "" if is_order_list(value) else "must be a non-empty list of positive numbers"
    if key == "n":
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            return "must be a whole number from 1"
        return ""
    if not _is_number(value) or value < 0:
        return "must be a number from 0"
    if key in ("order_width", "order_resolution") and value <= 0:
        return "must be above 0"
    return ""


def is_order_list(value: Any) -> bool:
    """Whether `value` lists orders: a non-empty list of finite numbers above 0."""
    return isinstance(value, list) and bool(value) and all(_is_number(order) and order > 0 for order in value)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
