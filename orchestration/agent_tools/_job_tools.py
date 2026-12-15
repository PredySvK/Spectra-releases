"""
The `job` tool (mcp-server §1.359, mcp-tools §1.354 b.8): job(status | wait |
cancel) follows the Agent job a tool answered with its `job_id`.
"""

from typing import Any, Dict

from view_models.agent_tools import JOB_CANCEL, JOB_STATUS, build_job_not_found

from ._agent_host import AgentHost
from ._agent_jobs import JOB_WAIT_S
from ._tool_call import ToolCall, ToolError


def run_job(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """job(action, job_id): status now, wait up to JOB_WAIT_S, or cancel and wait for its end."""
    job = call.jobs.find(arguments["job_id"])
    if job is None:
        raise ToolError(build_job_not_found(arguments["job_id"]))
    action = arguments["action"]
    if action == JOB_STATUS:
        if job.result is not None:
            call.deliver(*job.result)
        else:
            call.jobs.answer_running(job, call)
        return
    if action == JOB_CANCEL:
        call.jobs.cancel(job)
    call.jobs.wait(job, JOB_WAIT_S, call)
