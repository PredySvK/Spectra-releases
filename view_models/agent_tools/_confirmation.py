"""
How Spectra asks for the user's yes before a deletion or a replacement
(mcp-project §1.355 b.1, b.4; mcp-tools §1.354 b.4): the `needs_confirmation`
answer with its question and one-time confirm token, what the MCP binding
reads of it to ask through Elicitation instead, and the `declined` answer
when the user says no. Neither is an error.
"""

from typing import Any, Dict, Mapping, Optional, Tuple

from ._tool_result import build_tool_result

# The `outcome` of a call that waits for the user's yes, and of one they said no to.
OUTCOME_NEEDS_CONFIRMATION = "needs_confirmation"
OUTCOME_DECLINED = "declined"
# The argument a confirm token goes back in.
CONFIRM_ARGUMENT = "confirm"

# The schema of the confirm argument, the same in every tool that may ask.
CONFIRM_SCHEMA = {
    "type": "string",
    "description": ("Only after the user said yes: the confirm token Spectra's "
                    "needs_confirmation answer gave. Never invent one."),
}


def build_needs_confirmation(tool: str, question: str, token: str, *, project: Optional[str],
                             stale: bool = False) -> Dict[str, Any]:
    """
    A call Spectra holds until the user says yes: nothing was changed. The
    MCP binding asks `question` through Elicitation where the Client can;
    otherwise the model asks in the chat and calls again with `token`.
    `stale`: the call carried a token that no longer holds.
    """
    warnings = [
        "The confirm token sent is used up, expired, or was for another change or an older "
        "state of it; the user must be asked again."] if stale else []
    return build_tool_result(
        f"Nothing was changed yet: Spectra needs the user's yes first. {question}",
        project=project, outcome=OUTCOME_NEEDS_CONFIRMATION, question=question,
        warnings=warnings, **{CONFIRM_ARGUMENT: token},
        next_step=(f"Ask the user exactly this question. Only if they say yes, call {tool} again "
                   f"with the same arguments and {CONFIRM_ARGUMENT}=\"{token}\" (it works once, "
                   f"for a few minutes). If they say no, change nothing."))


def resolve_confirmation(result: Mapping[str, Any]) -> Optional[Tuple[str, str]]:
    """(question, token) of a `needs_confirmation` answer; None for any other answer."""
    if result.get("outcome") != OUTCOME_NEEDS_CONFIRMATION:
        return None
    question, token = result.get("question"), result.get(CONFIRM_ARGUMENT)
    if not isinstance(question, str) or not isinstance(token, str):
        return None
    return question, token


def build_declined(tool: str, arguments: Mapping[str, Any]) -> Dict[str, Any]:
    """The user said no when Spectra asked (Elicitation): nothing was changed."""
    project = arguments.get("project")
    return build_tool_result(
        f"The user said no, so {tool} changed nothing.",
        project=project if isinstance(project, str) else None, outcome=OUTCOME_DECLINED,
        next_step="Do not try this again unless the user asks for it.")


def build_delete_question(what: str, name: str, project_name: str, *,
                          detail: str = "") -> str:
    """The yes/no question before delete: it stands alone, the user may see only it."""
    return f"Delete the {what} '{name}' from the Spectra project '{project_name}'?{_detail(detail)}"


def build_replace_question(what: str, name: str, project_name: str, *, detail: str = "") -> str:
    """The yes/no question before a save or a computation replaces what an existing name holds."""
    return (f"Replace the {what} '{name}' in the Spectra project '{project_name}'? What it holds "
            f"now is lost.{_detail(detail)}")


def build_deleted(project: str, what: str, name: str) -> Dict[str, Any]:
    """The delete result: the object is gone and the project saved."""
    return build_tool_result(
        f"Deleted the {what} '{name}'.", project=project, deleted=name,
        next_step="describe(what=\"project\") lists what the project still has.")


def _detail(detail: str) -> str:
    return f" {detail}" if detail else ""
