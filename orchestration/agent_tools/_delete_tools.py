"""
delete: the Agent deletes a Measurement selection or a Result set by name,
after the user said yes (mcp-tools §1.352 b.8, mcp-project §1.355 b.1).

The click's own functions do it (mcp-server §1.351 b.6):
`ProjectSession.remove_selection`, and for a Result set
`ProjectSession.remove_result_set` -- the session step of the Result Pool's
Delete (#1149), which takes the set off the project, deletes its folder and
saves as one unit. The headless host has no open graphs to unload it from.
A Result set is not deleted while an Agent job runs: the job may be reading
or writing it.
"""

from typing import Any, Dict

from view_models.agent_tools import (
    DELETE,
    DELETE_SELECTION,
    FAILED,
    build_delete_question,
    build_deleted,
    build_job_refusal,
    build_tool_error,
)

from ._agent_host import AgentHost
from ._confirmations import confirm_change, resolve_project_name, resolve_result_set_key
from ._project_lookup import resolve_result_set, resolve_selection
from ._selection_tools import resolve_rule_key
from ._tool_call import ToolCall, ToolError
from ._write_rules import run_write

_SELECTION = "Measurement selection"
_RESULT_SET = "Result set"


def run_delete(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """delete(what, name) in the open project; the write rules ran before."""
    if arguments["what"] == DELETE_SELECTION:
        _delete_selection(call, host, arguments)
    else:
        _delete_result_set(call, host, arguments)


def _delete_selection(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    written, name = arguments["project"], arguments["name"]
    session = host.session
    selection = resolve_selection(host, written, name, DELETE)
    used_by = session.workflows_using_selection(name)
    detail = (f"The workflow(s) {', '.join(used_by)} use it and will show \"Not ready\"."
              if used_by else "")
    question = build_delete_question(_SELECTION, name, resolve_project_name(host, written), detail=detail)
    if not confirm_change(call, host, arguments, action="delete", target=(_SELECTION, name),
                          state=resolve_rule_key(selection), question=question):
        return
    session.remove_selection(name)
    run_write(call, host, DELETE, written, f"{_SELECTION} '{name}' deleted",
              lambda: call.succeed(build_deleted(written, _SELECTION, name)))


def _delete_result_set(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    written, name = arguments["project"], arguments["name"]
    session = host.session
    found = resolve_result_set(host, written, name, DELETE)
    live = call.jobs.live
    if live is not None:
        raise ToolError(build_job_refusal(DELETE, live.job_id, live.tool,
                                          live.project or "open", written))
    question = build_delete_question(
        _RESULT_SET, name, resolve_project_name(host, written),
        detail=f"It is a {found.kind} over {len(found.source_ids)} measurement(s); its curves "
               f"are deleted from disk too.")
    if not confirm_change(call, host, arguments, action="delete", target=(_RESULT_SET, name),
                          state=resolve_result_set_key(found), question=question):
        return
    try:
        session.remove_result_set(found.id)
    except (OSError, ValueError) as error:
        raise ToolError(build_tool_error(
            FAILED, f"Spectra could not delete the {_RESULT_SET} '{name}' ({error}); nothing "
                    f"was changed.",
            project=written,
            next_step="Tell the user why; a file of it may be open elsewhere. Call again once "
                      "that is fixed.")) from error
    run_write(call, host, DELETE, written, f"{_RESULT_SET} '{name}' deleted",
              lambda: call.succeed(build_deleted(written, _RESULT_SET, name)))

