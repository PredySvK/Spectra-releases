"""
The frame every Report template runs in (mcp-tools §1.389, #1229): what the
`report` tool does whatever the template is. A Report template supplies only
its own part -- what it computes, what it evaluates, which slides it builds
and its answer -- as a `ReportTemplate`; the frame gives it the rest:

- `ReportRequest`: the Report's free name and folder, the saved Measurement
  selection, the DSP choice (DSP Defaults or Current DSP parameters, one
  FFT) and the template's Report parameters -- one its template does not
  take is refused -- checked before the job starts;
- `ReportRun`: the one background job, which drives the template's
  generator of steps (`drive`) -- computing a Result set under the
  Report's name, evaluating, taking back what it committed when the job ends
  without success (unless a window took the project meanwhile: removing them
  would save over the window's project, so they stay), and writing the
  `.pptx` dressed in the Slide master of Settings > Reports, or in the
  built-in one, which the answer's `warnings` say.

The Result sets stay in the project, named `<name>_<suffix>`; a repeat takes
the first free `<name>_2`, ... and writes to a new folder, so nothing is
overwritten. Overrides such as `RPM_TRACKED` (compute's) never touch the Current DSP
parameters.
"""

import dataclasses
import functools
import os
from typing import Any, Callable, Dict, Generator, List, Mapping, Optional, Sequence, Tuple

from core.dsp_configs import COLOR_SCALE_DB
from core.project_model import SourceEntry
from core.legend_config import LegendConfig
from core.report import Report
from core.settings import REPORT_SLIDE_MASTER_KEY
from io_modules.atomic_write import is_folder_name_taken
from io_modules.report import write_report_pptx
from io_modules.result_cache import sanitize_result_set_label
from selection.curve_pick import CurvePickRequest
from view_models.agent_tools import (
    COMPUTE_ORDER_CUT,
    COMPUTE_OVERALL_LEVEL,
    COMPUTE_SPECTROGRAM,
    DSP_CURRENT,
    DSP_DEFAULTS,
    REPORT,
    build_computation_gap_lines,
    build_fft_mismatch_error,
    build_kept_entry,
    build_no_slide_master_warning,
    build_report_name_error,
    build_take_back_failed_entry,
    build_unused_slide_master_warning,
    build_window_took_report,
)
from view_models.analysis_kinds import ANALYSIS_ORDERS, ANALYSIS_OVERALL_LEVEL, ANALYSIS_SPECTROGRAM
from view_models.evaluation import DEFAULT_AMPLITUDE_MODE, DEFAULT_SPECTRUM_FORMAT
from view_models.plot import ReportGraphLook

from ._agent_host import AgentHost, window_holds_open_project
from ._agent_jobs import AgentJob, run_as_job
from ._computation_run import ComputedResultSet, DspChoice, PlannedComputation, plan_computation, resolve_dsp_choice, run_computation
from ._project_lookup import resolve_selection
from ._curve_reads import CurveSources
from ._dominant_order_search import DominantOrdersFound, run_dominant_order_search
from ._evaluation_tools import EvaluatedViews, run_evaluated_views
from ._export_tools import resolve_files_parent, write_new_folder
from ._graph_pngs import (
    PER_MEASUREMENT_CHANNEL,
    GraphDisplay,
    GraphFilter,
    GraphPng,
    PerChannelCurve,
    require_png_renderer,
    run_graph_pngs,
)
from ._tool_call import ToolCall, ToolError
from ._tool_path import resolve_project
from ._write_rules import run_write

# Where a Report goes when no `folder` is given, inside the Project folder.
REPORTS_FOLDER = "reports"
# The analyses a Report computes: compute kind -> analysis kind.
_ANALYSES = {
    COMPUTE_SPECTROGRAM: ANALYSIS_SPECTROGRAM,
    COMPUTE_OVERALL_LEVEL: ANALYSIS_OVERALL_LEVEL,
    COMPUTE_ORDER_CUT: ANALYSIS_ORDERS,
}
# Compute kind -> the suffix its Result set's name takes after the Report's.
_SUFFIXES = {
    COMPUTE_SPECTROGRAM: "Spectrogram",
    COMPUTE_OVERALL_LEVEL: "Overall_Level",
    COMPUTE_ORDER_CUT: "Order_cuts",
}
_FFT_SIZE = "fft_size"
# The channel graphs show what the Max under them is evaluated in: RMS, linear, without dB; the
# spectrogram, which no number on a slide is read from, its colour scale in dB, where the orders and
# resonances under the strongest one still show.
_CHANNEL_GRAPH_DISPLAY = GraphDisplay(spectrum_format=DEFAULT_SPECTRUM_FORMAT, amplitude=DEFAULT_AMPLITUDE_MODE,
                                      db=False, color_scale=COLOR_SCALE_DB)


@dataclasses.dataclass(frozen=True)
class ReportRequest:
    """
    One `report` call as the frame checked it before the job: the project as
    the Agent wrote it, the Report template's name (`template_name`), the saved Measurement
    selection, the folder the Report's folder goes in, the Report's free
    name (`base`), its name as a slide shows it (`title`: the typed one, else
    the template's), the DSP choice -- its parameters read once, so every
    Result set of the Report is computed with the same -- and the call's
    `arguments`, where the template reads its Report parameters.
    """

    host: AgentHost
    written: str
    template_name: str
    selection: Any
    parent: str
    base: str
    dsp: DspChoice
    title: str = ""
    arguments: Mapping[str, Any] = dataclasses.field(default_factory=dict)

    def plan(self, kind: str, overrides: Mapping[str, Any]) -> PlannedComputation:
        """The computation of `kind` over the selection with `overrides`, into the Report's Result set."""
        return plan_computation(self.host, self.written, kind, self.selection.name,
                                build_set_name(self.base, kind), self.dsp, overrides, tool=REPORT)

    def plan_order_cuts(self, orders: Sequence[float]) -> PlannedComputation:
        """The computation of the order cuts of `orders` over the selection, into the Report's Result set."""
        return self.plan(COMPUTE_ORDER_CUT, {"orders_to_extract": ", ".join(f"{order:g}" for order in orders)})

    def resolve_sources(self, source_ids: Sequence[str]) -> List[SourceEntry]:
        """The project's measurement entries of `source_ids`, in their order; one it does not know is left out."""
        by_id = {entry.id: entry for entry in self.host.session.project.sources}
        return [by_id[source_id] for source_id in source_ids if source_id in by_id]

    def resolve_measurement_name(self, source_id: str) -> str:
        """The measurement's name as a slide shows it: its file's name without the extension."""
        entries = self.resolve_sources([source_id])
        if not entries or not entries[0].relpath:
            return source_id
        return os.path.splitext(resolve_file_name(entries[0]))[0]


def resolve_file_name(entry: SourceEntry) -> str:
    """The measurement's file name with its extension; its Source ID when the project knows no file."""
    return os.path.basename(entry.relpath.replace("\\", "/")) if entry.relpath else entry.id


# A step of a Report template: it takes the callback its result comes back to.
ReportStep = Callable[[Callable[[Any], None]], None]
# A Report template's work: a generator of `ReportRun` steps, each step's result sent back into it.
ReportWork = Callable[["ReportRun"], Generator[ReportStep, Any, None]]


class ReportRun:
    """
    The Report's one job and the steps a Report template yields to compute,
    evaluate, draw and write (`computation`, `evaluate`, `channel_pngs`,
    `dominant_order_search`, `write`). `made` holds the Result sets committed
    so far (in order), `warnings` what the answer says beside it.

    `drive` runs a template written top to bottom as a generator of those
    steps: the core never waits (mcp-server §1.351), so each step's result
    comes back into the generator on the owning thread.
    """

    def __init__(self, request: ReportRequest, job: AgentJob) -> None:
        self.request = request
        self.job = job
        self.made: List[Any] = []
        self.warnings: List[str] = []
        job.take_back(self._take_back)

    def drive(self, work: ReportWork) -> None:
        """
        Runs a Report template's `work` over this run: each step it yields starts and its
        result is sent back into it, as a step of the job; a step that raises
        as it starts is thrown into it, so the template may `try` it.
        Whatever leaves the generator fails the job as a step's error does;
        a generator that ends without the job answered fails it too. A job
        that ends without success closes the generator first, then takes back
        what the Report made.
        """
        steps = work(self)
        self.job.take_back(lambda then: _close(steps, then))
        self._advance(steps, lambda: next(steps))

    def _advance(self, steps: Generator[ReportStep, Any, None], resume: Callable[[], ReportStep]) -> None:
        try:
            step = resume()
        except StopIteration:
            if not self.job.answered:
                raise RuntimeError(f"Report template '{self.request.template_name}' ended without an answer")
            return
        sent = self.job.guarded(lambda result: self._advance(steps, lambda: steps.send(result)))
        try:
            step(sent)
        except Exception as error:              # noqa: BLE001 -- the template decides; unhandled, it fails the job
            failed = error
        else:
            return
        # Outside the except block, so what the template does next is not chained to the step's error.
        self._advance(steps, functools.partial(steps.throw, failed))

    def _take_back(self, then: Callable[[], None]) -> None:
        # However the job ends without success, what it committed goes -- the project was saved.
        if not self.made:
            then()
            return
        host = self.request.host
        for ref in reversed(self.made):
            if window_holds_open_project(host):
                self.job.log(build_kept_entry(ref.label))
                continue
            try:
                host.session.remove_result_set(ref.id)
            except (OSError, ValueError) as error:
                self.job.log(build_take_back_failed_entry(ref.label, error))
        host.keep_write(lambda _kept: then())

    def computation(self, planned: PlannedComputation) -> ReportStep:
        """Runs `planned` by `ReportRequest.plan`; its result is the Result set committed."""
        request = self.request

        def step(then: Callable[[Any], None]) -> None:
            def committed(computed: ComputedResultSet) -> None:
                ref = computed.ref
                self.made.append(ref)
                self.warnings.extend(build_computation_gap_lines(computed.gaps.skipped, computed.gaps.partial,
                                                                 result_set=ref.label))
                then(ref)

            run_computation(self.job, request.host, planned, committed,
                            refusal=lambda: build_window_took_report(request.written,
                                                                     [ref.label for ref in self.made]))
        return step

    def evaluate(self, result_set: Any, evaluation: str, parameters: Optional[Mapping[str, Any]] = None,
                 pick: Optional[CurvePickRequest] = None) -> ReportStep:
        """Evaluates `result_set` as evaluate does, RMS linear; its result is the `EvaluatedViews`, its
        warnings join the answer's."""
        def step(then: Callable[[Any], None]) -> None:
            def evaluated(views: EvaluatedViews) -> None:
                self.warnings.extend(views.warnings)
                then(views)

            run_evaluated_views(self.job, self.request.host, self.request.written,
                                CurveSources([result_set.label], pick=pick), evaluation, parameters,
                                DEFAULT_SPECTRUM_FORMAT, DEFAULT_AMPLITUDE_MODE, evaluated, tool=REPORT)
        return step

    def channel_pngs(self, result_sets: Sequence[Any], pick: Optional[CurvePickRequest],
                     legend: LegendConfig, look: ReportGraphLook,
                     comparing: Optional[GraphFilter] = None) -> ReportStep:
        """
        Draws a graph per measurement and channel of the curves `pick` keeps
        and a PNG per spectrogram of `result_sets` -- with `comparing`, a graph
        per channel and curve of every measurement instead, those it keeps --
        RMS linear without dB, the spectrogram in dB, named by `legend` and
        drawn in `look`; its result is the `GraphPng`s, their warnings join the answer's.
        """
        def step(then: Callable[[Any], None]) -> None:
            def drawn(pngs: List[GraphPng], png_warnings: List[str]) -> None:
                self.warnings.extend(png_warnings)
                then(pngs)

            grouping = PER_MEASUREMENT_CHANNEL if comparing is None else PerChannelCurve(comparing)
            run_graph_pngs(self.job, self.request.host, self.request.written,
                           CurveSources([ref.label for ref in result_sets], pick=pick), _CHANNEL_GRAPH_DISPLAY,
                           grouping, drawn, tool=REPORT, legend=legend, look=look)
        return step

    def dominant_order_search(self, planned: PlannedComputation, parameters: Mapping[str, Any]) -> ReportStep:
        """Finds each channel's Dominant orders by evaluate's selection search (nothing written); its result
        is the `DominantOrdersFound`, its warnings join the answer's."""
        def step(then: Callable[[Any], None]) -> None:
            def found(search: DominantOrdersFound) -> None:
                self.warnings.extend(search.warnings)
                then(search)

            run_dominant_order_search(self.job, self.request.written, planned, parameters, found)
        return step

    def write(self, build: Callable[[], Report], what: str,
              answer: Callable[[str, int], Dict[str, Any]]) -> ReportStep:
        """
        Writes the Report `build` makes as `<base>.pptx` into a new folder `<parent>/<base>`
        under the write rules; `what` names the write in the log and `answer`
        builds the job's answer from the written file's path and how many slides it holds.
        The job then has its answer: nothing comes back.
        """
        def step(_then: Callable[[Any], None]) -> None:
            self._write(build, what, answer)
        return step

    def _write(self, build: Callable[[], Report], what: str,
               answer: Callable[[str, int], Dict[str, Any]]) -> None:
        request = self.request
        host = request.host
        host.settings.reload((REPORT_SLIDE_MASTER_KEY,))  # the window may have picked another since
        slide_master = host.settings.value(REPORT_SLIDE_MASTER_KEY)
        written_pptx = write_report_pptx(build(), slide_master)
        data = written_pptx.data
        if not slide_master:
            self.warnings.append(build_no_slide_master_warning())
        elif written_pptx.unused_master:
            self.warnings.append(build_unused_slide_master_warning(slide_master, written_pptx.unused_master))
        file_name = f"{request.base}.pptx"

        def written() -> None:
            folder = write_new_folder(request.written, "The Report", request.parent, request.base,
                                      [(file_name, data)])
            self.job.succeed(answer(os.path.join(folder, file_name), written_pptx.slides))

        run_write(self.job, host, REPORT, request.written, what, written)


def _close(steps: Generator[ReportStep, Any, None], then: Callable[[], None]) -> None:
    """Closes a template's steps whose job ended without success, then goes on to the take-back."""
    try:
        steps.close()
    finally:
        then()


@dataclasses.dataclass(frozen=True)
class ReportTemplate:
    """
    One Report template's own part: `title` names a Report when the Agent
    gives no name, `kinds` says which compute kinds a call with its
    arguments computes (one FFT over them all with dsp=current), and `plan`
    checks the request before the job (raising ToolError to refuse) and
    returns the job's work: a generator of `ReportRun` steps, written top to
    bottom, that `ReportRun.drive` runs. Which Report parameters it takes is the tool
    list's (TOOL_ACTIONS, mcp-tools §1.352 b.9).
    """

    title: str
    kinds: Callable[[Mapping[str, Any]], Tuple[str, ...]]
    plan: Callable[[ReportRequest], ReportWork]


def run_report_template(call: ToolCall, host: AgentHost, arguments: Dict[str, Any],
                        template: ReportTemplate) -> None:
    """report(project, template, selection, name?, dsp?, folder?, Report parameters) over `template`; the write
    rules ran before."""
    written = arguments["project"]
    path = resolve_project(host, written)
    selection = resolve_selection(host, written, arguments["selection"], REPORT)
    parent = resolve_files_parent(path, written, arguments.get("folder"), REPORTS_FOLDER)
    base = _resolve_base_name(call, host, written, arguments.get("name"), parent, template.title)
    dsp = resolve_dsp_choice(host, arguments.get("dsp", DSP_DEFAULTS))
    require_png_renderer(host, written, "Ask for the Report in a Spectra that draws PNGs, or export the "
                                        "Result sets as values or xlsx.")

    if dsp.name == DSP_CURRENT:
        fft_sizes = {kind: str(dsp.parameters.value(_ANALYSES[kind], _FFT_SIZE)) for kind in template.kinds(arguments)}
        if len(set(fft_sizes.values())) > 1:
            raise ToolError(build_fft_mismatch_error(written, fft_sizes))

    request = ReportRequest(host=host, written=written, template_name=arguments["template"],
                            selection=selection, parent=parent, base=base, dsp=dsp,
                            title=(arguments.get("name") or "").strip() or template.title, arguments=arguments)
    work = template.plan(request)
    run_as_job(call, written, lambda job: ReportRun(request, job).drive(work), claim=base)


def _resolve_base_name(call: ToolCall, host: AgentHost, written: str, typed: Any, parent: str, title: str) -> str:
    """
    The name the Report, its folder and its Result sets carry: the typed one
    or the Report template's `title`, as a folder name; the first of `name`,
    `name_2`, ... no Result set of it has yet, no folder in `parent` and no
    live job writes under.
    """
    text = (typed or "").strip() or title
    name = sanitize_result_set_label(text)
    if not name:
        raise ToolError(build_report_name_error(written, text))
    taken = {ref.label for ref in host.session.project.result_sets}
    candidate, number = name, 1
    while (any(build_set_name(candidate, kind) in taken for kind in _SUFFIXES)
           or is_folder_name_taken(parent, candidate)
           or call.jobs.find_claim(candidate) is not None):
        number += 1
        candidate = f"{name}_{number}"
    return candidate


def build_set_name(base: str, kind: str) -> str:
    """The name of the Report's Result set of compute kind `kind`."""
    return f"{base}_{_SUFFIXES[kind]}"
