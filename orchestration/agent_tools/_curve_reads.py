"""
The curves evaluate and export read, read as their job's background work
(mcp-server §1.359 b.8): what to read is planned on the host's owning thread
-- each Result set's read as Load Result Sets plans one, each measurement's
Imported result channels as a dropped channel is read, and what of them
cannot be read -- and the files are read on the job's runner, one step per
source, so a GUI host's window never waits for them. A Result set's
spectrograms come as references, as a graph holds them; whoever needs their
values reads and processes them in a job too (`run_spectrogram_processing`),
retaining only the processed outputs.

`run_picked_curves` is the one path from the sources to the curves for
evaluate, export and the Report (#1250): read, landed as the window lands
them -- a Result set's items as Load Result Sets lands them
(`apply_result_set_items`), an Imported result as a dropped channel, a
curve as a curve, a spectrogram as a spectrogram -- and narrowed by the
`curves` pick, so a PNG and the table under it hold the same curves.
"""

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from core.block_kinds import is_map_kind
from core.item_location import MeasurementChannel
from core.jobs import job_step
from core.models import READING_IMPORTED_RESULT, resolve_channel_reading
from io_modules.project_store import project_folder
from io_modules.item_location import read_item, read_result_set_items, read_spectrogram
from io_modules.result_cache import find_missing_result_set_files
from orchestration.result_sets import apply_result_set_items, plan_result_set_read
from selection.channel_identity import format_channel_name
from selection.curve_pick import CurvePickRequest
from session.trace_resolution import DeadLink
from view_models.agent_tools import COMPUTE
from view_models.plot import GraphContent, Spectrogram, Trace, build_stored_curve_arguments

from ._agent_host import AgentHost
from ._agent_jobs import AgentJob, run_job_steps
from ._curve_pick import resolve_picked_items
from ._project_lookup import resolve_result_set, resolve_source
from ._tool_call import build_invalid_argument


@dataclass(frozen=True)
class _ImportedRead:
    """One measurement's Imported result channels to read: its Source ID, its run, the channels."""

    source_id: str
    run: Any
    channels: Sequence[Any]


@dataclass(frozen=True)
class CurveReadPlan:
    """
    What to read: (Result set ref, its read plan item) per readable Result
    set, the measurements' Imported results, and `warnings` for what cannot
    be read.
    """

    result_sets: Sequence[Tuple[Any, Any]]
    measurements: Sequence[_ImportedRead]
    warnings: Sequence[str]


@dataclass
class CurvesRead:
    """
    What was read: a Result set's items (`ResultSetItem`s: curves with
    values, spectrograms as references) by its ref's id, the Imported result
    blocks in measurement and channel order, and every warning, the plan's
    first.
    """

    result_set_curves: Dict[str, list] = field(default_factory=dict)
    imported_blocks: list = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def plan_curve_reads(host: AgentHost, written: str, refs: Sequence[Any],
                     source_ids: Sequence[str], *, tool: str) -> CurveReadPlan:
    """
    The read of the Result sets `refs` and the Imported results of the
    measurements `source_ids`. An unknown Source ID is not_found, one
    without Imported results invalid_argument; a Result set without its
    measurements or its file and a measurement not in the Data Pool are
    warnings.
    """
    session = host.session
    warnings: List[str] = []
    result_sets = []
    for ref in refs:
        item = plan_result_set_read(session.project, project_folder(session.path or written), ref)
        if item is None:
            warnings.append(f"Result set '{ref.label}' has no measurement the project still holds.")
        elif find_missing_result_set_files([item.file_path]):
            warnings.append(f"Result set '{ref.label}' has no file on disk; compute it again.")
        else:
            result_sets.append((ref, item))
    measurements = []
    for source_id in source_ids:
        entry = resolve_source(host, written, source_id, tool)
        path = session.source_location.path_for_entry(entry.id)
        run = host.pool.run_lookup(path) if path else None
        if run is None or isinstance(run, DeadLink) or host.pool.is_missing(run.file_path):
            warnings.append(f"Measurement '{source_id}' is not in the Data Pool; its file was not read.")
            continue
        channels = [meta for meta in run.available_channels.values()
                    if resolve_channel_reading(meta) == READING_IMPORTED_RESULT]
        if not channels:
            raise build_invalid_argument(
                written, f"Measurement '{source_id}' has no Imported results.",
                f"Call {COMPUTE} for a Result set over it and use that.")
        measurements.append(_ImportedRead(source_id, run, channels))
    return CurveReadPlan(result_sets, measurements, warnings)


def run_curve_reads(job: AgentJob, plan: CurveReadPlan,
                    read: Callable[[CurvesRead], None]) -> None:
    """Reads `plan` on `job`'s runner, then calls `read(CurvesRead)` on the owning thread."""
    steps = [job_step(f"Result set '{ref.label}'", read_result_set_items, [item])
             for ref, item in plan.result_sets]
    steps += [job_step(f"Measurement '{imported.source_id}'", _read_imported_channels, imported)
              for imported in plan.measurements]
    names = [f"Result set '{ref.label}'" for ref, _item in plan.result_sets]
    names += [f"Measurement '{imported.source_id}'" for imported in plan.measurements]

    def steps_done(results: List[Any], errors: Dict[int, str]) -> None:
        curves = CurvesRead(warnings=list(plan.warnings))
        for index, (ref, _item) in enumerate(plan.result_sets):
            if index in errors:
                curves.warnings.append(f"{names[index]}: not read -- {errors[index]}")
                continue
            set_curves, _channels, warnings = results[index]
            curves.result_set_curves[ref.id] = set_curves
            curves.warnings.extend(warnings)
        for index in range(len(plan.result_sets), len(steps)):
            if index in errors:
                curves.warnings.append(f"{names[index]}: not read -- {errors[index]}")
                continue
            blocks, warnings = results[index]
            curves.imported_blocks.extend(blocks)
            curves.warnings.extend(warnings)
        read(curves)

    run_job_steps(job, "read curves", steps, steps_done)


@dataclass(frozen=True)
class CurveSources:
    """
    What a tool reads curves from: the Result sets by name, the measurements
    whose Imported results it reads by Source ID, and the `curves` pick
    (None: every curve).
    """

    result_sets: Sequence[str] = ()
    measurements: Sequence[str] = ()
    pick: Optional[CurvePickRequest] = None

    @property
    def names(self) -> List[str]:
        """The sources as the Agent named them: the Result sets, then the measurements."""
        return [*self.result_sets, *self.measurements]


@dataclass(frozen=True)
class PickedCurve:
    """
    One curve the pick kept: its `trace` as it landed on a graph of its own
    kind -- what an Evaluation pairs -- and the `GraphContent.add_curve`
    `arguments` it lands on another graph with, in that graph's settings.
    """

    trace: Trace
    arguments: Mapping[str, Any]

    @property
    def kind(self) -> str:
        """The block kind of the curve: every curve here was drawn from a block."""
        return self.arguments["block"].kind


@dataclass(frozen=True)
class PickedCurves:
    """
    What `run_picked_curves` read and the pick kept: the curves and the
    spectrograms (a Result set's as references, an Imported result's holding
    its values), each in the sources' order, and every warning -- what could
    not be read, then what the pick named and the sources lack.
    """

    curves: Sequence[PickedCurve]
    spectrograms: Sequence[Spectrogram]
    warnings: Sequence[str]

    @property
    def traces(self) -> List[Trace]:
        """The curves as they landed, in order."""
        return [curve.trace for curve in self.curves]


def run_picked_curves(job: AgentJob, host: AgentHost, written: str,
                      sources: CurveSources, picked: Callable[[PickedCurves], None], *, tool: str) -> None:
    """
    The Result sets and the Imported results of the measurements `sources`
    names, read on `job`'s runner (`plan_curve_reads`, `run_curve_reads`),
    landed as the window lands them and narrowed by its pick;
    `picked(PickedCurves)` on the owning thread. An unknown source raises
    before any read, naming `tool` as the one to call again.
    """
    refs = [resolve_result_set(host, written, name, tool) for name in sources.result_sets]
    plan = plan_curve_reads(host, written, refs, sources.measurements, tool=tool)

    def read(curves: CurvesRead) -> None:
        landed: List[PickedCurve] = []
        spectrograms: List[Spectrogram] = []
        for ref in refs:
            set_curves, set_spectrograms = _land_result_set(
                ref.id, curves.result_set_curves.get(ref.id, ()), host.session.source_location)
            landed += set_curves
            spectrograms += set_spectrograms
        imported_curves, imported_spectrograms = _land_imported_results(curves.imported_blocks)
        landed += imported_curves
        spectrograms += imported_spectrograms
        kept, pick_warnings = resolve_picked_items(sources.pick, [*(curve.trace for curve in landed), *spectrograms])
        picked(PickedCurves([landed[index] for index in kept if index < len(landed)],
                            [spectrograms[index - len(landed)] for index in kept if index >= len(landed)],
                            [*curves.warnings, *pick_warnings]))

    run_curve_reads(job, plan, read)


def _land_result_set(result_set_id: str, items: Sequence[Any], source_location: Any
                     ) -> Tuple[List[PickedCurve], List[Spectrogram]]:
    """
    One Result set's items landed on a graph of their own as Load Result
    Sets lands them (`apply_result_set_items`): its curves, and its
    spectrograms -- references, their values read before they are used.
    The read is `run_curve_reads`' (`read_result_set_items`), not
    `run_result_set_load`'s, so a failed read names the set.
    """
    graph = GraphContent()
    graph.result_sets.request([result_set_id])
    drawn: List[Dict[str, Any]] = []

    def draw(curve: Any) -> None:
        arguments = build_stored_curve_arguments(curve)
        drawn.append(arguments)
        graph.add_curve(**arguments)

    apply_result_set_items(graph.result_sets, result_set_id, items, source_location, draw)
    return _pair_with_arguments(graph.all_traces(), drawn), list(graph.spectrograms)


def _pair_with_arguments(traces: Sequence[Trace], drawn: Sequence[Mapping[str, Any]]) -> List[PickedCurve]:
    """
    Each of `traces` with the `add_curve` arguments it was drawn with. A
    trace keeps its block through every rebuild of the graph (as a cursor
    follows it), so the block -- by identity -- tells which arguments are its;
    a graph may drop some of what was drawn (`all_traces`), never add one.
    """
    by_block = {id(arguments["block"]): arguments for arguments in drawn}
    pairs = []
    for trace in traces:
        arguments = by_block.get(id(trace.block))
        if arguments is None or arguments["block"] is not trace.block:
            raise RuntimeError(f"The graph holds the curve '{trace.label}' that no landed argument drew.")
        pairs.append(PickedCurve(trace, arguments))
    return pairs


def _land_imported_results(blocks: Sequence[Any]) -> Tuple[List[PickedCurve], List[Spectrogram]]:
    """
    Imported result blocks as dropped channels land: a curve as a trace on a
    graph of its kind -- a channel block, not a Result set's stored curve, so
    `build_stored_curve_arguments` is not its -- a spectrogram as a spectrogram
    (`land_imported_spectrogram`), holding its values.
    """
    graphs: Dict[str, GraphContent] = {}
    maps = GraphContent()
    for block in blocks:
        if is_map_kind(block.kind):
            land_imported_spectrogram(maps, block)
        else:
            graphs.setdefault(block.kind, GraphContent()).add_curve(block=block)
    return ([PickedCurve(trace, {"block": trace.block}) for graph in graphs.values() for trace in graph.all_traces()],
            list(maps.spectrograms))


def _read_imported_channels(imported: _ImportedRead) -> Tuple[list, List[str]]:
    """One measurement's Imported result channels, as a dropped channel is read, and what failed."""
    blocks, warnings = [], []
    for meta in imported.channels:
        try:
            blocks.extend(read_item(MeasurementChannel(imported.run, meta)).blocks)
        except Exception as error:  # noqa: BLE001 -- an unreadable channel is a fact to report
            warnings.append(f"Measurement '{imported.source_id}' · {format_channel_name(meta.name)}: not read -- "
                            f"{type(error).__name__}: {error}")
    return blocks, warnings


def land_imported_spectrogram(graph: GraphContent, block: Any) -> None:
    """An Imported result spectrogram `block` on `graph` as a dropped channel lands on a spectrogram graph."""
    source = block.source
    graph.land_spectrogram({"file_path": source.file_path, "file_name": source.file_name,
                            "channel_index": source.channel_index,
                            "channel_name": source.channel_name or block.name}, block)


def run_spectrogram_processing(job: AgentJob, spectrograms: Sequence[Spectrogram],
                               read: Callable[[List[Any], List[str]], None], *,
                               process: Callable[[int, Spectrogram], Any], on_owner: bool = False) -> None:
    """Read and process one spectrogram per step, retaining only processed results.

    `process(index, spectrogram)` gets the spectrogram with its values and its
    index in `spectrograms` -- what the caller worked out over all of them
    beforehand (a Parameter Set, a file name) is looked up by that index.
    Processing runs on the worker unless it draws PNG (`on_owner`). A mutable
    delivery box is emptied by the owning callback: even a runner retaining
    its last outcome cannot keep the matrix alive before the next read.
    Unreadable locations are warnings; processing failures remain job errors.
    """
    on_worker, on_owning_thread = (_as_read, process) if on_owner else (process, _as_read)
    steps = [job_step(f"Spectrogram {format_channel_name(item.channel_name)}", _read_spectrogram_into_box, index, item, on_worker)
             for index, item in enumerate(spectrograms)]
    warnings: List[str] = []

    def consume(payload: Any, index: int) -> Any:
        if isinstance(payload, _Unread):
            warnings.append(payload.warning)
            return None
        return on_owning_thread(index, payload.pop())

    def steps_done(results: List[Any], errors: Dict[int, str]) -> None:
        if errors:
            raise RuntimeError("; ".join(errors[index] for index in sorted(errors)))
        read([result for result in results if result is not None], warnings)

    run_job_steps(job, "process spectrograms", steps, steps_done, consume=consume, max_parallel=1)


@dataclass(frozen=True)
class _Unread:
    """A spectrogram whose values could not be read, and why."""

    warning: str


def _as_read(_index: int, spectrogram: Any) -> Any:
    """The spectrogram unchanged: processing happens on the other thread."""
    return spectrogram


def _read_spectrogram_into_box(index: int, spectrogram: Spectrogram,
                               process: Callable[[int, Spectrogram], Any]) -> Union[list, _Unread]:
    """Read one location and `process` it; a one-item box the owning thread empties, or why it was not read."""
    if not spectrogram.holds_values:
        try:
            spectrogram = dataclasses.replace(spectrogram, block=read_spectrogram(spectrogram.location))
        except Exception as error:
            return _Unread(f"Spectrogram {format_channel_name(spectrogram.channel_name)}: not read -- "
                           f"{type(error).__name__}: {error}")
    return [process(index, spectrogram)]
