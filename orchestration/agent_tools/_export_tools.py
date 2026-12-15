"""
export over the open project (mcp-tools §1.353 b.1, b.6, mcp-project §1.357
b.4): curve values as a CSV, the Evaluation card's XLSX, graphs as PNGs --
files the user opens; the answer carries only their paths.

The curves come the one way evaluate's come (`run_picked_curves`): read,
landed as the window lands them and narrowed by the `curves` pick. The CSV
holds the values of the one graph `run_composed_graph` puts them on -- the
display settings a new tab of the first curve's kind gets, the Default
legend, the user's units and fresh pens; the PNGs are that graph drawn by
`run_graph_pngs`, one, or with `per_channel` one per measurement and
channel. A spectrogram gets its own PNG per measurement and channel and is
not in a values CSV. The XLSX is the card's own bytes (`build_xlsx_bytes`)
over evaluate's views.

Files go to a new folder `<folder>/<name>` -- `<name>_2` and on when it
exists, so nothing is overwritten -- each through an atomic write, so a
killed write leaves no half file.

A job (mcp-server §1.359): the curves are read -- and the XLSX's
Evaluations run -- on the host's job runner; the graph, the PNGs (the
renderer owns the `QApplication`, so its thread draws) and the files are
made on the owning thread; each PNG is drawn before the next map is read.
A job cancelled before writing leaves nothing, not even its folder.
"""

import dataclasses
import os
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

import numpy as np

from io_modules.atomic_write import write_files_in_new_folder
from io_modules.project_store import project_folder
from io_modules.result_cache import sanitize_result_set_label
from selection.channel_identity import format_channel_name
from view_models.agent_tools import (
    EXPORT,
    EXPORT_PNG,
    EXPORT_VALUES,
    EXPORT_XLSX,
    NOT_FOUND,
    PNG_HEIGHT,
    PNG_WIDTH,
    ExportedFile,
    ValuesCurve,
    build_export_entry,
    build_exported_files,
    build_files_not_written,
    build_tool_error,
    build_unique_file_name,
    build_values_csv,
)
from view_models.display_prefix import resolve_number_format
from view_models.evaluation import DEFAULT_AMPLITUDE_MODE, DEFAULT_SPECTRUM_FORMAT, build_xlsx_bytes
from view_models.plot import format_display_unit, resolve_graph_x_axis

from ._agent_host import AgentHost
from ._agent_jobs import AgentJob, run_as_job
from ._curve_pick import resolve_curves_argument
from ._curve_reads import CurveSources
from ._evaluation_tools import (
    EvaluatedViews,
    resolve_source_names,
    run_evaluated_views,
)
from ._graph_pngs import (
    ONE_GRAPH,
    PER_MEASUREMENT_CHANNEL,
    ComposedGraph,
    GraphDisplay,
    GraphPng,
    note_hidden_curves,
    require_png_renderer,
    resolve_trace_source_id,
    run_composed_graph,
    run_graph_pngs,
)
from ._tool_call import ToolCall, ToolError, build_invalid_argument
from ._tool_path import resolve_project, resolve_tool_path

# Where an export goes by default: this folder of the Project folder.
EXPORTS_FOLDER = "exports"
# The folder name when no source leaves one.
DEFAULT_EXPORT_NAME = "export"
# What a folder name may not hold, on any of the systems the project travels to.
_NOT_IN_FOLDER_NAME = frozenset('/\\<>:"|?*')
# Names Windows keeps for devices, whatever the extension.
_RESERVED_NAMES = frozenset({"con", "prn", "aux", "nul", *(f"com{n}" for n in range(1, 10)),
                             *(f"lpt{n}" for n in range(1, 10))})
# Longer folder names break Windows paths soon enough.
_MAX_NAME_LENGTH = 100


def run_export(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """export(project, format, result_sets | measurements, curves?, name?, folder?, ...); the write rules ran before."""
    written = arguments["project"]
    path = resolve_project(host, written)
    export_format = arguments["format"]
    pick = resolve_curves_argument(arguments, written, EXPORT)
    result_sets = resolve_source_names(arguments, "result_sets", written, EXPORT)
    measurements = resolve_source_names(arguments, "measurements", written, EXPORT)
    sources = CurveSources(result_sets, measurements, pick)
    name = _resolve_name(written, arguments.get("name"), sources.names)
    parent = resolve_files_parent(path, written, arguments.get("folder"), EXPORTS_FOLDER)
    if export_format == EXPORT_PNG:
        require_png_renderer(host, written, f'Call {EXPORT} with format="{EXPORT_VALUES}" or "{EXPORT_XLSX}".')

    def work(job: AgentJob) -> None:
        def write(contents: List[_Content], warnings: List[str]) -> None:
            if not contents:
                raise ToolError(build_tool_error(
                    NOT_FOUND, "Nothing to export: " + (" ".join(warnings) or "the sources hold no curve."),
                    project=written, next_step="Choose other sources, or another format."))
            folder, files = _write_files(written, parent, name, contents)
            job.log(build_export_entry(export_format, len(files), folder))
            job.succeed(build_exported_files(written, export_format, folder, files, warnings))

        if export_format == EXPORT_XLSX:
            _run_xlsx_contents(job, host, written, sources, arguments, write)
            return

        display = _resolve_display(arguments)
        if export_format == EXPORT_VALUES:
            run_composed_graph(job, host, written, sources, display,
                               lambda composed, warnings: write(_values_contents(host, composed, warnings), warnings),
                               tool=EXPORT)
            return
        grouping = PER_MEASUREMENT_CHANNEL if arguments.get("per_channel") else ONE_GRAPH
        run_graph_pngs(job, host, written, sources, display, grouping,
                       lambda pngs, warnings: write(_png_contents(pngs), warnings), tool=EXPORT,
                       size=(arguments.get("width", PNG_WIDTH), arguments.get("height", PNG_HEIGHT)))

    run_as_job(call, written, work)


# ---- arguments --------------------------------------------------------------

def _resolve_name(written: str, typed: Optional[str], sources: Sequence[str]) -> str:
    """The export folder's name: `typed` when it can name a folder, else the first source's."""
    if typed is None:
        return (sanitize_result_set_label(sources[0]) if sources else "") or DEFAULT_EXPORT_NAME
    problem = _folder_name_problem(typed)
    if problem:
        raise build_invalid_argument(written, f"'{typed}' cannot name the export folder: {problem}.",
                                     f"Call {EXPORT} again with a `name` of letters, digits, spaces, '-' and '_'.")
    return typed


def _folder_name_problem(name: str) -> str:
    """Why `name` cannot be one folder's name; empty when it can."""
    if not name.strip():
        return "it is empty"
    if name in (".", ".."):
        return "it names no new folder"
    bad = sorted({char for char in name if char in _NOT_IN_FOLDER_NAME or ord(char) < 32})
    if bad:
        return "it holds " + " ".join(repr(char) for char in bad)
    if name[-1] in ". ":
        return "it ends with a dot or a space"
    if name.split(".")[0].strip().lower() in _RESERVED_NAMES:
        return "Windows keeps it for a device"
    if len(name) > _MAX_NAME_LENGTH:
        return f"it is longer than {_MAX_NAME_LENGTH} characters"
    return ""


def _resolve_display(arguments: Mapping[str, Any]) -> GraphDisplay:
    """The Agent's spectrum_format, amplitude and db over the user's display settings."""
    return GraphDisplay(spectrum_format=arguments.get("spectrum_format"), amplitude=arguments.get("amplitude"),
                        db=arguments.get("db"))


# ---- the files, in memory --------------------------------------------------

@dataclasses.dataclass(frozen=True)
class _Content:
    """A file to write: its name in the export folder, its kind, its bytes, how many rows or
    curves, and the Source ID and Channel name of the one measurement's channel it holds."""

    name: str
    kind: str
    data: bytes
    rows: Optional[int] = None
    curves: Optional[int] = None
    source_id: Optional[str] = None
    channel: Optional[str] = None


def _values_contents(host: AgentHost, exported: ComposedGraph, warnings: List[str]) -> List[_Content]:
    """values.csv: every curve the graph draws, in the values it draws them."""
    graph = exported.graph
    for spectrogram in exported.spectrograms:
        warnings.append(f"The spectrogram of {format_channel_name(spectrogram.reference.channel_name)} "
                        "is not in the CSV; export it as png.")
    if graph.model is None:
        return []
    note_hidden_curves([graph], "CSV", warnings)
    visible = graph.visible
    prefs = exported.prefs
    x_axis = resolve_graph_x_axis(graph.model, prefs)
    # The Display prefix as a readout applies it -- the card's XLSX cells too.
    x_format = resolve_number_format(x_axis.unit, prefs, quantity=graph.model.x_domain)
    curves = []
    for trace in visible.draw:
        y_format = resolve_number_format(format_display_unit(trace.unit), prefs)
        curves.append(ValuesCurve(
            source_id=resolve_trace_source_id(host.session, trace), channel=format_channel_name(trace.channel_name), curve=trace.label,
            # In float64: a float32 curve scaled in float32 would lose digits the graph keeps.
            x=x_format.scale(np.asarray(trace.x, dtype=np.float64) * x_axis.scale),
            y=y_format.scale(np.asarray(trace.y, dtype=np.float64)),
            y_unit=y_format.shown_unit))
    text = build_values_csv(curves, x_format.shown_unit)
    rows = sum(len(curve.x) for curve in curves)
    return [_Content("values.csv", "csv", text.encode("utf-8"), rows, len(curves))]


def _png_contents(pngs: Sequence[GraphPng]) -> List[_Content]:
    """A PNG file per drawn graph, each named by its stem, `_2` and on when the name is taken."""
    taken: Set[str] = set()
    return [_Content(build_unique_file_name(png.stem, ".png", taken), "png", png.data, curves=png.curves,
                     source_id=png.source_id, channel=png.channel)
            for png in pngs]


def _run_xlsx_contents(job: AgentJob, host: AgentHost, written: str,
                       sources: CurveSources, arguments: Mapping[str, Any],
                       made: Callable[[List[_Content], List[str]], None]) -> None:
    """<evaluation>.xlsx per Evaluation: the card's Export XLSX file over evaluate's view of the curves of `sources`."""
    def evaluated(views: EvaluatedViews) -> None:
        warnings = [*views.skipped, *views.warnings]
        made([_Content(f"{name}.xlsx", "xlsx", build_xlsx_bytes(view), rows=len(view.export_rows))
              for name, view in views.views], warnings)

    run_evaluated_views(
        job, host, written, sources, arguments.get("evaluation"),
        arguments.get("parameters"), arguments.get("spectrum_format", DEFAULT_SPECTRUM_FORMAT),
        arguments.get("amplitude", DEFAULT_AMPLITUDE_MODE), evaluated, tool=EXPORT)


# ---- the files, on disk ----------------------------------------------------

def _write_files(written: str, parent: str, name: str,
                 contents: Sequence[_Content]) -> Tuple[str, List[ExportedFile]]:
    """`contents` in a new folder `<parent>/<name>` (or `<name>_2`, ...): the folder and its files."""
    folder = write_new_folder(written, "The export", parent, name,
                              [(content.name, content.data) for content in contents])
    return folder, [ExportedFile(path=os.path.join(folder, content.name), kind=content.kind,
                                 size=len(content.data), rows=content.rows, curves=content.curves,
                                 source_id=content.source_id, channel=content.channel)
                    for content in contents]


def resolve_files_parent(path: str, written: str, folder: Optional[str], default: str) -> str:
    """
    Where a tool's new folder of files goes: the `folder` argument (absolute,
    or inside the Project folder), else `<Project folder>/<default>`.
    """
    if folder is None:
        return os.path.join(project_folder(path), default)
    return resolve_tool_path(folder, argument="folder", folder=project_folder(path), project=written)


def write_new_folder(written: str, what: str, parent: str, name: str,
                     files: Sequence[Tuple[str, bytes]]) -> str:
    """`files` in a new folder `<parent>/<name>` (or `<name>_2`, ...); `failed` when it cannot be written."""
    try:
        return write_files_in_new_folder(parent, name, list(files))
    except OSError as error:
        raise ToolError(build_files_not_written(written, what, parent, error)) from error
