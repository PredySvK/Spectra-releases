"""
open_project -- open, create, show in Spectra -- and save_project, and what
describe(what=project) tells of the project it opened.
"""

from typing import Any, Dict, List, Tuple

from core.project_model import PROJECT_EXTENSION
from io_modules.project_store import ProjectCreation, project_folder, read_project_creation
from selection.field_offer import build_field_offer
from view_models.agent_tools import (
    DESCRIBE,
    DESCRIBE_PROJECT,
    OPEN_PROJECT,
    SAVE_PROJECT,
    DataPoolUpdate,
    ProjectFacts,
    build_created_project,
    build_job_refusal,
    build_tool_result,
)
from view_models.data_pool import group_by_setup

from ._agent_host import AgentHost, ProjectOpening
from ._agent_jobs import AgentJob, run_as_job
from ._data_pool_tools import run_pool_update
from ._spectra_window import run_show_in_spectra
from ._tool_call import ToolCall, ToolError, build_invalid_argument
from ._project_opening import check_opening
from ._tool_path import resolve_open_project_folder, resolve_tool_path
from ._write_rules import run_write


def run_open_project(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """
    Opens `project` in the host -- or with `create` makes it, empty, never
    over an existing file, and adds `data_folders` to its Data Pool as a job
    (mcp-project §1.355 b.3), taken back when that job is cancelled or
    fails -- and answers once it is open and its Data
    Pool read; with `show_in_spectra` only once a Spectra window holds it
    (mcp-gui-host §1.360 b.7). Refused while a job runs or waits to run.
    """
    written = arguments["project"]
    live = call.jobs.live
    if live is not None:
        # The job's run would lose its project underneath (mcp-project §1.356 b.5).
        raise ToolError(build_job_refusal(OPEN_PROJECT, live.job_id, live.tool,
                                          live.project or "open", written))
    path = resolve_tool_path(written, argument="project", folder=resolve_open_project_folder(host),
                             project=written)
    if not path.lower().endswith(PROJECT_EXTENSION):
        raise build_invalid_argument(
            written, f"'{written}' is not a Spectra project file ({PROJECT_EXTENSION}).",
            f"Pass the path of a {PROJECT_EXTENSION} file.")
    show = bool(arguments.get("show_in_spectra"))
    if not arguments.get("create"):
        host.open_project(path, call.guarded(
            lambda opening: _answer_opening(call, host, written, opening, show)))
        return
    folders = [resolve_tool_path(folder, argument="data_folders", folder=project_folder(path),
                                 project=written)
               for folder in dict.fromkeys(arguments.get("data_folders") or ())]
    # What creating adds to the disk, so a cancelled or failed Add takes all
    # of it back (mcp-server §1.359 b.5); a few small checks (§1.137).
    creation = read_project_creation(path)
    host.create_project(path, call.guarded(
        lambda opening: _answer_creation(call, host, written, opening, folders, show, creation)))


def _answer_opening(call: ToolCall, host: AgentHost, written: str, opening: ProjectOpening,
                    show: bool) -> None:
    check_opening(written, opening)
    project = host.session.project
    measurements = len(host.pool.loaded_runs)
    _answer_open(call, host, show, build_tool_result(
        f"Opened the project '{project.name}' with {measurements} measurement(s).",
        project=written, name=project.name, measurements=measurements,
        next_step=f'Call {DESCRIBE}(what="{DESCRIBE_PROJECT}", project="{written}") for a summary.'))


def _answer_creation(call: ToolCall, host: AgentHost, written: str, opening: ProjectOpening,
                     folders: List[str], show: bool, creation: ProjectCreation) -> None:
    check_opening(written, opening)
    name = host.session.project.name
    if not folders:
        _answer_open(call, host, show, build_created_project(
            written, name, DataPoolUpdate(added=0, measurements=len(host.pool.loaded_runs)),
            *resolve_read_problems(host)))
        return

    def work(job: AgentJob) -> None:
        run_pool_update(job, host, OPEN_PROJECT, written, folders, (),
                        lambda update: _answer_open(job, host, show, build_created_project(
                            written, name, update, *resolve_read_problems(host))),
                        refresh=False, created=creation)

    run_as_job(call, written, work)


def _answer_open(call: ToolCall, host: AgentHost, show: bool, opened: Dict[str, Any]) -> None:
    if show:
        run_show_in_spectra(call, host, opened)
    else:
        call.succeed(opened)


def run_save_project(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """
    save_project; the write rules ran before. The host keeps every write as
    it is made -- headless saves the project after each (mcp-project §1.355
    b.7) -- so with nothing unsaved this only confirms it; whatever is still
    unsaved is kept as any write is, and a save that fails is `failed`.
    """
    written = arguments["project"]

    def saved() -> None:
        call.succeed(build_tool_result(
            f"The project '{host.session.project.name}' is saved; Spectra saves it after every "
            f"change the tools make.",
            project=written, saved=True,
            next_step=f'Call {DESCRIBE}(what="{DESCRIBE_PROJECT}", project="{written}") to see it.'))

    if not host.session.is_dirty:
        saved()
        return
    run_write(call, host, SAVE_PROJECT, written, "unsaved changes saved", saved)


def build_project_facts(host: AgentHost) -> ProjectFacts:
    """The open project and its Data Pool as `ProjectFacts`, in the order the window shows them."""
    session, pool = host.session, host.pool
    project = session.project
    runs = pool.loaded_runs
    by_setup = group_by_setup(project.setup_labels(), runs, session.source_location.entries_by_path)
    offer = build_field_offer(pool.schema().master)
    unreadable, partially_read = resolve_read_problems(host)
    return ProjectFacts(
        name=project.name,
        measurements=len(runs),
        test_setups=tuple((label, len(setup_runs)) for label, setup_runs in by_setup.items()),
        raw_fields=tuple(offer.raw),
        excel_fields=tuple(offer.excel),
        selections=tuple(selection.name for selection in project.selections),
        result_sets=tuple((result_set.label, result_set.kind) for result_set in project.result_sets),
        missing_measurements=len(pool.missing_paths),
        unreadable_files=unreadable,
        partially_read=partially_read,
    )


def resolve_read_problems(host: AgentHost) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """The Data Pool's Read problems: its unreadable files and those read only in part, each described."""
    pool = host.pool
    unreadable = tuple(problem.describe() for directory in pool.pool_directories
                       for problem in pool.unreadable_in(directory))
    partially_read = tuple(problem.describe() for directory in pool.pool_directories
                           for problem in pool.partially_read_in(directory))
    return unreadable, partially_read
