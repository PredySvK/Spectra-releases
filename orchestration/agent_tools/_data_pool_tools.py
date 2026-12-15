"""
update_data_pool, and the Data Pool update open_project(create) runs for its
data folders (mcp-tools §1.352 b.8, mcp-server §1.359 b.2): a job on the
host's job runner -- a Refresh of the project's data folders, then an Add of
what the Agent named, read with existing Import templates -- by the window's
own ingest. Nothing is ever taken out of the Data Pool. The project is kept
once the job ended; a job cancelled, or one whose project a Spectra window
took meanwhile, keeps nothing: the project is read again from its file. A
project open_project created for the update is taken back when its update is
cancelled or fails: closed, and what creating it added removed (#1187).
"""

from typing import Any, Callable, Dict, List, Optional, Sequence

from core.import_template import ImportTemplate
from core.jobs import JobState
from io_modules.project_store import ProjectCreation, project_folder, remove_project_creation
from orchestration.data_pool import IngestOutcome, IngestRequest
from view_models.agent_tools import (
    INVALID_ARGUMENT,
    UPDATE_DATA_POOL,
    DataPoolUpdate,
    build_data_pool_update,
    build_data_pool_update_failed,
    build_unknown_templates_error,
    build_window_holds_refusal,
)

from ._agent_host import AgentHost, window_holds_open_project
from ._agent_jobs import AgentJob, run_as_job
from ._import_template_tools import resolve_known_templates
from ._tool_call import ToolCall, ToolError
from ._tool_path import resolve_tool_path
from ._write_rules import run_write

# What a finished update hands on: the facts of the Data Pool it left.
UpdateAnswer = Callable[[DataPoolUpdate], None]


def run_update_data_pool(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """update_data_pool(add?, import_templates?) in the open project; the write rules ran before."""
    written = arguments["project"]
    add = resolve_added_paths(host, written, arguments.get("add") or (), argument="add")
    names = list(dict.fromkeys(arguments.get("import_templates") or ()))
    templates = resolve_named_templates(host, written, names)

    def work(job: AgentJob) -> None:
        run_pool_update(job, host, UPDATE_DATA_POOL, written, add, templates,
                        lambda update: job.succeed(build_data_pool_update(written, update)))

    run_as_job(call, written, work)


def resolve_added_paths(host: AgentHost, written: str, paths: Sequence[str], *,
                        argument: str) -> List[str]:
    """The files and folders to add, each through the one path check (mcp-project §1.357)."""
    folder = project_folder(host.session.path) if host.session.path else None
    return list(dict.fromkeys(resolve_tool_path(path, argument=argument, folder=folder, project=written)
                              for path in paths))


def resolve_named_templates(host: AgentHost, written: str,
                            names: Sequence[str]) -> List[ImportTemplate]:
    """
    The Import templates `names` names: those the window's "Add with template"
    offers (`resolve_known_templates`: built-in, then the library's), the
    project's own copy of a name first.
    Only here, not in the window's menu: the window offers the library's
    version so an Add with a changed one asks whether it replaces the copy
    (import-template §1.235); the Agent has no one to ask, so it reads with the
    copy -- as an Add without the question would -- and may name a template
    only the project holds.
    """
    if not names:
        return []
    known = {name: template for name, (_origin, template)
             in resolve_known_templates(host, with_project=True).items()}
    unknown = [name for name in names if name not in known]
    if unknown:
        raise ToolError(build_unknown_templates_error(INVALID_ARGUMENT, unknown, sorted(known), project=written))
    return [known[name] for name in names]


def run_pool_update(job: AgentJob, host: AgentHost, tool: str, written: str,
                    add: Sequence[str], templates: Sequence[ImportTemplate],
                    answer: UpdateAnswer, *, refresh: bool = True,
                    created: Optional[ProjectCreation] = None) -> None:
    """
    Runs the update as `job`'s work: with `refresh` a Refresh of the
    project's data folders first, then an Add of `add` read with `templates`,
    each on the job's runner; then keeps the project and calls `answer`.
    An update cancelled or failed keeps nothing: the project is read again
    from its file. `created`: the open project is one open_project just
    created, taken back then instead (mcp-server §1.359 b.5).
    """
    session = host.session
    before = len(host.pool.loaded_runs)
    requests: List[IngestRequest] = []
    directories = session.resolved_directories() if refresh else []
    if directories:
        requests.append(IngestRequest.refresh(directories, quiet=True))
    if add:
        requests.append(IngestRequest.add(add, import_templates=templates, quiet=True))
    outcomes: List[IngestOutcome] = []

    def drop(then: Callable[[], None]) -> None:
        # What the runs put in the Data Pool and the project is not kept:
        # the project is read again from its file (mcp-project §1.355).
        path = session.path
        if path is None:
            then()
            return
        host.open_project(path, lambda _opening: then())

    def take_back(then: Callable[[], None]) -> None:
        # All or nothing: a cancelled or failed update keeps nothing, and a
        # cancelled or failed create leaves no project behind, so the next
        # create on its path succeeds (#1187). A project a window took
        # meanwhile is the window's and stays.
        if created is None or window_holds_open_project(host):
            drop(then)
            return
        host.close_project()
        try:
            remove_project_creation(created)
        except OSError as error:
            job.log(f"{tool}: the created project {created.project_path} "
                    f"could not be removed: {error}")
        then()

    def run_next() -> None:
        if not requests:
            finished()
            return
        # The project as opened when the job began owns each ingest: a re-read
        # meanwhile stops it and ends the job cancelled (NEW-6).
        owner, on_finished = job.open_owner(
            tool, job.outcome_step(landed, lambda outcome: outcome.log_messages))
        host.start_ingest(requests.pop(0), owner, on_finished)

    def landed(outcome: IngestOutcome) -> None:
        outcomes.append(outcome)
        if outcome.state is not JobState.DONE:
            reasons = [reason for _folder, reason in outcome.failures]
            raise ToolError(build_data_pool_update_failed(written, reasons))
        run_next()

    def finished() -> None:
        if window_holds_open_project(host):
            # Only the window writes a project it holds (mcp-gui-host §1.360 b.6).
            raise ToolError(build_window_holds_refusal(tool, written))
        update = DataPoolUpdate(
            added=max(0, len(host.pool.loaded_runs) - before),
            measurements=len(host.pool.loaded_runs),
            misfits=tuple((misfit.path, misfit.template, misfit.reason)
                          for outcome in outcomes for misfit in outcome.misfits),
            failures=tuple(failure for outcome in outcomes for failure in outcome.failures))
        if not session.is_dirty:
            answer(update)
            return
        run_write(job, host, tool, written,
                  f"Data Pool updated, {update.added} measurement(s) added", lambda: answer(update))

    job.take_back(take_back)
    run_next()
