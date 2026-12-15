"""
How a job speaks to the Agent (mcp-server §1.359, mcp-tools §1.354 b.4, b.8):
the answer of a job still queued or running, with its progress in the one
spelling notifications, `job status` and `job wait` share; a cancelled job's
`outcome`; an unknown `job_id`; and open_project refused while a job runs.
"""

from typing import Any, Dict, Optional

from ._job_tool import JOB, JOB_CANCEL, JOB_WAIT
from ._tool_result import NOT_FOUND, REFUSED, build_tool_error, build_tool_result

# The states a job is in, as the Agent reads them.
JOB_QUEUED = "queued"
JOB_RUNNING = "running"

# The `outcome` of a cancelled job: neither a success nor an error (§1.354 b.4).
OUTCOME_CANCELLED = "cancelled"


def build_job_progress(state: str, done: int = 0, total: int = 0, current: str = "",
                       ahead: int = 0) -> str:
    """
    A job's progress in one short line: `60/212 channels, Gearbox/run_1.asc`,
    or `queued behind 1 job` while another runs first.
    """
    if state == JOB_QUEUED:
        return f"queued behind {ahead} job{'s' if ahead != 1 else ''}"
    if total <= 0:
        return "starting"
    return f"{done}/{total} channels{', ' + current if current else ''}"


def build_job_running(tool: str, job_id: str, state: str, progress: str,
                      project: Optional[str]) -> Dict[str, Any]:
    """
    A job not yet ended, as `tool`'s first answer and `job status` / `job
    wait` give it: its id, state and progress, and how to get its result.
    """
    return build_tool_result(
        f"{tool} runs as job '{job_id}' ({state}): {progress}.",
        project=project, job_id=job_id, state=state, progress=progress,
        next_step=(f'Call {JOB}(action="{JOB_WAIT}", job_id="{job_id}") for its result; it ends '
                   f'on its own. {JOB}(action="{JOB_CANCEL}") stops it and writes nothing -- only '
                   f"when the user asks."))


def build_job_cancelled(tool: str, job_id: str, project: Optional[str],
                        reason: str = "") -> Dict[str, Any]:
    """
    A job that was cancelled -- by `job cancel`, in Spectra's Jobs dock, or
    because what it worked for ended (`reason`: "project replaced"): nothing written.
    """
    why = f" ({reason})" if reason else ""
    return build_tool_result(
        f"Job '{job_id}' ({tool}) was cancelled{why}; nothing was written.",
        project=project, job_id=job_id, outcome=OUTCOME_CANCELLED,
        next_step=f"Do not run {tool} again unless the user asks for it.")


def build_job_not_found(job_id: str) -> Dict[str, Any]:
    """An unknown `job_id`: never started here, or Spectra restarted since (§1.359 b.10)."""
    return build_tool_error(
        NOT_FOUND, f"Spectra knows no job '{job_id}'; a job lives only until the Spectra MCP "
                   f"server restarts.",
        next_step="Look with describe(what=\"project\") whether its Result set was written; "
                  "if not, start the work again.")


def build_job_refusal(tool: str, job_id: str, job_tool: str, running_project: str,
                      project: Optional[str]) -> Dict[str, Any]:
    """`tool` refused while job `job_id` runs on `running_project` (mcp-project §1.356 b.5)."""
    return build_tool_error(
        REFUSED, f"Job '{job_id}' ({job_tool}) runs on the project {running_project}; {tool} "
                 f"has to wait until it ends.",
        project=project,
        next_step=(f'Call {JOB}(action="{JOB_WAIT}", job_id="{job_id}") until it ends, or '
                   f'{JOB}(action="{JOB_CANCEL}") if the user wants it stopped; then call '
                   f"{tool} again."))
