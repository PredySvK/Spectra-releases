"""Which tool a call runs, with which arguments (mcp-server §1.351 b.1)."""

from typing import Any, Callable, Dict, Mapping, Optional

from view_models.agent_tools import (
    CHANGE_DSP_PARAMETERS,
    COMPUTE,
    DELETE,
    DESCRIBE,
    DESCRIBE_DSP_PARAMETERS,
    DESCRIBE_IMPORT_TEMPLATE,
    DESCRIBE_WITHOUT_PROJECT,
    EVALUATE,
    EXPORT,
    FIND_MEASUREMENTS,
    JOB,
    OPEN_PROJECT,
    PROJECT_NONE,
    PROJECT_WRITES,
    REPORT,
    SAVE_IMPORT_TEMPLATE,
    SAVE_PROJECT,
    SAVE_SELECTION,
    TOOL_DEFINITIONS,
    UPDATE_DATA_POOL,
    ToolDefinition,
)

from ._agent_host import AgentHost
from ._agent_jobs import AgentJobs, build_job_id
from ._confirmations import AgentConfirmations
from ._computation_tools import run_compute, run_describe_dsp_parameters
from ._data_pool_tools import run_update_data_pool
from ._delete_tools import run_delete
from ._dsp_parameters_tools import run_change_dsp_parameters
from ._describe_tools import run_describe
from ._dominant_order_search import run_evaluate_over_source
from ._export_tools import run_export
from ._find_tools import run_find_measurements
from ._import_template_tools import run_describe_import_template, run_save_import_template
from ._job_tools import run_job
from ._project_tools import run_open_project, run_save_project
from ._report_tools import run_report
from ._selection_tools import run_save_selection
from ._tool_arguments import resolve_tool_arguments
from ._tool_call import ToolCall, ToolProgress, ToolReply, build_invalid_argument
from ._write_rules import ToolRun, run_over_project

# Every tool's run; whether it is over the open project and writes it is in
# its definition (`project_access`, mcp-project §1.355).
_RUNS: Dict[str, ToolRun] = {
    OPEN_PROJECT: run_open_project,
    DESCRIBE: run_describe,
    FIND_MEASUREMENTS: run_find_measurements,
    UPDATE_DATA_POOL: run_update_data_pool,
    SAVE_SELECTION: run_save_selection,
    DELETE: run_delete,
    SAVE_PROJECT: run_save_project,
    COMPUTE: run_compute,
    CHANGE_DSP_PARAMETERS: run_change_dsp_parameters,
    EVALUATE: run_evaluate_over_source,
    EXPORT: run_export,
    REPORT: run_report,
    JOB: run_job,
    SAVE_IMPORT_TEMPLATE: run_save_import_template,
}

_DEFINITIONS: Dict[str, ToolDefinition] = {tool.name: tool for tool in TOOL_DEFINITIONS}

# How describe runs each of DESCRIBE_WITHOUT_PROJECT: the user's, not a
# project's, so with no open project (mcp-project §1.356 b.1).
_DESCRIBES_WITHOUT_PROJECT: Dict[str, ToolRun] = {
    DESCRIBE_DSP_PARAMETERS: run_describe_dsp_parameters,
    DESCRIBE_IMPORT_TEMPLATE: run_describe_import_template,
}


class AgentToolCore:
    """
    The tools' side of one host: built over `host`, it keeps the register of
    the Agent's jobs (their work on the host's job runner, below its project
    Job owner) and the register of confirm tokens, both on the host's clock, for as long as it lives (mcp-server
    §1.351 b.7, §1.359 b.7). One core per host: a window host and a headless
    host in one process share nothing. `build_job_id` makes a job's id.
    """

    def __init__(self, host: AgentHost, *, build_job_id: Callable[[], str] = build_job_id):
        self.host = host
        self.jobs = AgentJobs(host.job_runner, lambda: host.project_owner, host.after,
                              build_id=build_job_id)
        self.confirmations = AgentConfirmations(host.after)

    def call(self, name: str, arguments: Optional[Mapping[str, Any]],
             reply: ToolReply, progress: Optional[ToolProgress] = None) -> None:
        """
        Runs the tool `name` on the host, on the host's owning thread, and
        answers through `reply(result, is_error)` exactly once -- now, or
        later from a host's callback. Does not wait and raises nothing: every
        failure is an error result (§1.354 b.1). `progress(done, total,
        message)` hears how far a job is that the call waits for (§1.359 b.6).
        """
        call = ToolCall(self, reply, name, arguments, progress=progress)
        call.guarded(_dispatch)(call, self.host, name, arguments)


def _dispatch(call: ToolCall, host: AgentHost, name: str,
              arguments: Optional[Mapping[str, Any]]) -> None:
    definition = _DEFINITIONS.get(name)
    if definition is None:
        raise build_invalid_argument(
            None, f"Spectra has no tool '{name}'.", "Call one of the tools Spectra lists.",
            valid=sorted(_DEFINITIONS))
    checked = resolve_tool_arguments(definition.build_wire(), arguments)
    run = _RUNS[name]
    if name == DESCRIBE and checked["what"] in DESCRIBE_WITHOUT_PROJECT:
        _DESCRIBES_WITHOUT_PROJECT[checked["what"]](call, host, checked)
        return
    if definition.project_access == PROJECT_NONE:
        run(call, host, checked)
        return
    if "project" not in checked:
        raise build_invalid_argument(
            None, f"{name} needs `project`: the project you opened.",
            "Call open_project first, then call again with its `project`.")
    writes = definition.project_access == PROJECT_WRITES
    run_over_project(call, host, name, checked, run, writes=writes)
