"""
Spectra's own yes before a deletion or a replacement (mcp-project §1.355
b.1, b.4): a call that would delete or replace a Measurement selection or a
Result set changes nothing until it carries a confirm token Spectra issued
for exactly that change.

`AgentConfirmations` is the host's register of tokens, in the memory of the
process that serves MCP. A token is random, holds once -- presented, it is
spent, whether it matched or not -- and for CONFIRM_TTL_S on the host's
clock; it is bound to the tool, the action, the target, the project, the
target's state and the call's other arguments, so another target, another
project or a target that changed meanwhile does not take it.

`confirm_change` is what a tool calls right before such a change: True when
the call carries a token for it; else it answers `needs_confirmation` with a
fresh token -- which the MCP binding turns into an Elicitation where the
Client has one -- and the tool stops.
"""

import json
import os
import secrets
from typing import Any, Dict, Tuple

from core.project_model import ResultSetRef

from io_modules.project_store import project_identity
from view_models.agent_tools import CONFIRM_ARGUMENT, build_needs_confirmation

from ._agent_host import AgentHost
from ._agent_jobs import After
from ._tool_call import ToolCall

# How long a confirm token holds: a user who reads the question and answers.
CONFIRM_TTL_S = 300.0


class AgentConfirmations:
    """Confirm token -> the change it confirms, each for CONFIRM_TTL_S on the host's clock `after`."""

    def __init__(self, after: After):
        self._after = after
        self._issued: Dict[str, Any] = {}

    def issue(self, change: Any) -> str:
        """A new token for `change`; it lapses after CONFIRM_TTL_S."""
        token = secrets.token_urlsafe(16)
        self._issued[token] = change
        self._after(CONFIRM_TTL_S, lambda: self._issued.pop(token, None))
        return token

    def redeem(self, token: str, change: Any) -> bool:
        """Whether `token` confirms `change`; a known token is spent either way."""
        issued = self._issued.pop(token, None)
        return issued is not None and issued == change


def confirm_change(call: ToolCall, host: AgentHost, arguments: Dict[str, Any], *,
                   action: str, target: Tuple[str, str], state: Any, question: str) -> bool:
    """
    True when `arguments` carry a confirm token for this change: `action`
    (delete, replace) of `target` ((kind, name)) in the open project, in its
    `state` now, with these very arguments. Otherwise answers the call
    `needs_confirmation` with `question` and a fresh token and returns False.
    """
    change = (call.name, action, target, project_identity(host.session.path or ""), state,
              _canonical(arguments))
    sent = arguments.get(CONFIRM_ARGUMENT)
    if sent and call.confirmations.redeem(sent, change):
        return True
    token = call.confirmations.issue(change)
    call.succeed(build_needs_confirmation(call.name, question, token,
                                          project=arguments.get("project"), stale=bool(sent)))
    return False


def _canonical(arguments: Dict[str, Any]) -> str:
    """The call's arguments but the token, one spelling for the same arguments."""
    return json.dumps({key: value for key, value in arguments.items() if key != CONFIRM_ARGUMENT},
                      sort_keys=True, default=str)


def resolve_result_set_key(ref: ResultSetRef) -> Any:
    """What makes a Result set the one the user was asked about: a recompute changes it."""
    return (ref.id, ref.kind, ref.params_hash, ref.created_utc, ref.status)


def resolve_project_name(host: AgentHost, written: str) -> str:
    """The project as the user knows it, for a question that stands alone: its file's name."""
    return os.path.basename(host.session.path or written)
