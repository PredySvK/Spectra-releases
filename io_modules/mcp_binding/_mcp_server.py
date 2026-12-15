"""The MCP server over the official SDK: tools/list, tools/call and stdio (mcp-server §1.351 b.3)."""

import asyncio
import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

import mcp.server.stdio
import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.shared.exceptions import MCPError

# reply(result, is_error): how the tool core answers a call, from any thread.
ToolAnswer = Callable[[Dict[str, Any], bool], None]
# progress(done, total, message): how far the work is that a call waits for,
# from any thread; a progress notification when the Client asked for them.
ToolProgress = Callable[[float, Optional[float], str], None]
# submit(name, arguments, reply, progress): hands a call to the host's owning
# thread. Called on the SDK's event loop, so it must not block.
ToolSubmit = Callable[[str, Dict[str, Any], ToolAnswer, ToolProgress], None]
# answer_unexpected(error, during): the error dict for an exception the binding
# caught itself (the host words it and logs it); must not raise.
ToolUnexpected = Callable[[Exception, str], Dict[str, Any]]
# on_client(client): the Client's name and version, as "<name> <version>".
ClientIntroduced = Callable[[str], None]

# The key of Spectra's one question among a round's input requests (MCP 2026-07-28).
_CONFIRM_REQUEST = "confirm"
# A yes/no question asks for no field: the answer is the action alone.
_YES_OR_NO = {"type": "object", "properties": {}}


@dataclass(frozen=True)
class ToolConfirmation:
    """
    How a tool's answer asks for the user's yes, in the host's words
    (mcp-project §1.355 b.4): `ask(result)` is (question, token) for an
    answer that waits for the user's yes, None for any other; the token goes
    back to the tool in the argument `argument`; `decline(name, arguments)`
    is the answer when the user says no.
    """

    ask: Callable[[Mapping[str, Any]], Optional[Tuple[str, str]]]
    argument: str
    decline: Callable[[str, Dict[str, Any]], Dict[str, Any]]


def build_mcp_server(name: str, instructions: str, tools: Sequence[Mapping[str, Any]],
                     submit: ToolSubmit, answer_unexpected: ToolUnexpected,
                     on_client: Optional[ClientIntroduced] = None,
                     confirmation: Optional[ToolConfirmation] = None,
                     version: str = "") -> Server:
    """
    An MCP server, introducing itself to the Client as `name` `version`, that lists `tools` (MCP wire dicts) and hands every call of
    one of them to `submit`, awaiting its reply without blocking the event
    loop: ping and cancellation stay served while the host works.

    A success goes into `structuredContent` and, as the same JSON, into the
    text (§1.353 b.3); an error only into the text, with `isError` (§1.354
    b.3). Only an unknown tool is a protocol error (b.1); the SDK's own input
    validation is off, the core answers a bad argument with the valid values.

    No exception reaches the SDK (§1.354 b.1): when `submit` raises or the
    answer cannot be written as JSON, the call answers with the error dict
    `answer_unexpected` gives for it.

    `on_client` hears once which Client connected, at its first tools/list or
    tools/call (the server log names it).

    `progress` goes to the Client as progress notifications of the call, when
    it sent a progress token (mcp-server §1.359 b.6); a Client that stopped
    waiting for the call gets none, and the work goes on.

    An answer that waits for the user's yes (`confirmation.ask`) is asked
    through Elicitation where the Client declares form elicitation
    (mcp-project §1.355 b.4): on a protocol before 2026-07-28 within the call,
    from 2026-07-28 as an `input_required` result that the Client answers by
    calling again, the token riding `requestState`. Yes runs the call again
    with the token; no or a dismissed question is `confirmation.decline`. A
    Client without Elicitation, or one whose question failed, gets the answer
    as it is: the model asks in the chat.
    """
    listed = [types.Tool.model_validate(dict(tool)) for tool in tools]
    known = {tool.name for tool in listed}
    client_named = False

    def introduce(context) -> None:
        nonlocal client_named
        if on_client is None or client_named:
            return
        client_named = True
        try:
            info = context.session.client_params.client_info
            on_client(f"{info.name} {info.version}")
        except Exception:                   # noqa: BLE001, S110 -- a Client that did not say who it is
            pass

    async def list_tools(context, _params) -> types.ListToolsResult:
        introduce(context)
        return types.ListToolsResult(tools=listed)

    async def run(context, tool: str, arguments: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
        """One call handed to the host, awaited without blocking the loop; its notifications sent first."""
        loop = asyncio.get_running_loop()
        answer: asyncio.Future = loop.create_future()

        def settle(result: Dict[str, Any], is_error: bool) -> None:
            # A request the Client cancelled has no one waiting any more.
            if not answer.done():
                answer.set_result((result, is_error))

        def reply(result: Dict[str, Any], is_error: bool) -> None:
            try:
                loop.call_soon_threadsafe(settle, result, is_error)
            except RuntimeError:   # the loop has closed: the Client is gone
                pass

        notifying = []

        def notify(done: float, total: Optional[float], message: str) -> None:
            # Nothing once the call is answered or the Client stopped waiting.
            if not answer.done():
                notifying.append(loop.create_task(_report_progress(context, done, total, message)))

        def progress(done: float, total: Optional[float], message: str) -> None:
            try:
                loop.call_soon_threadsafe(notify, done, total, message)
            except RuntimeError:   # the loop has closed: the Client is gone
                pass

        try:
            submit(tool, arguments, reply, progress)
        except Exception as error:          # noqa: BLE001 -- nothing reaches the SDK (§1.354 b.1)
            return answer_unexpected(error, "the call could not be handed over"), True
        result, is_error = await answer
        # Every notification goes out before the answer it led to.
        await asyncio.gather(*notifying)
        return result, is_error

    async def call_tool(context, params: types.CallToolRequestParams
                        ) -> types.CallToolResult | types.InputRequiredResult:
        introduce(context)
        if params.name not in known:
            raise MCPError(types.INVALID_PARAMS, f"Unknown tool: {params.name}")
        arguments = dict(params.arguments or {})
        if confirmation is not None:
            replied = _confirm_reply(params)
            if replied is not None:
                # The Client calls again with the user's answer (2026-07-28).
                if not replied:
                    return _call_tool_result(confirmation.decline(params.name, arguments), False)
                arguments[confirmation.argument] = params.request_state
        result, is_error = await run(context, params.name, arguments)
        asked = None if is_error or confirmation is None else confirmation.ask(result)
        if asked is not None and _client_asks(context):
            question, token = asked
            if not context.session.can_send_request:
                return types.InputRequiredResult(
                    input_requests={_CONFIRM_REQUEST: types.ElicitRequest(
                        params=types.ElicitRequestFormParams(message=question,
                                                             requested_schema=_YES_OR_NO))},
                    request_state=token)
            said = await _ask(context, question)
            if said is True:
                result, is_error = await run(context, params.name,
                                             {**arguments, confirmation.argument: token})
            elif said is False:
                result, is_error = confirmation.decline(params.name, arguments), False
        try:
            return _call_tool_result(result, is_error)
        except Exception as error:          # noqa: BLE001 -- e.g. a value JSON cannot carry
            return _call_tool_result(answer_unexpected(error, "the answer could not be written as JSON"), True)

    return Server(name, version=version, instructions=instructions,
                  on_list_tools=list_tools, on_call_tool=call_tool)


def _client_asks(context) -> bool:
    """
    Whether the Client declared form elicitation; a bare `elicitation: {}`,
    the one shape before modes existed, counts as form.
    """
    try:
        elicitation = context.session.client_params.capabilities.elicitation
    except AttributeError:
        return False
    return elicitation is not None and (elicitation.form is not None or elicitation.url is None)


async def _ask(context, question: str) -> Optional[bool]:
    """The user's answer to `question` within the call: yes, no, or None when the Client could not ask."""
    try:
        answer = await context.session.elicit_form(question, _YES_OR_NO,
                                                   related_request_id=context.request_id)
    except Exception:                       # noqa: BLE001 -- the model asks in the chat instead
        return None
    return answer.action == "accept"


def _confirm_reply(params: types.CallToolRequestParams) -> Optional[bool]:
    """
    The user's answer a call carries back to Spectra's question (2026-07-28):
    yes or no; None for a call that answers none, or one without the token.
    """
    responses = params.input_responses or {}
    if _CONFIRM_REQUEST not in responses or not params.request_state:
        return None
    response = responses[_CONFIRM_REQUEST]
    action = response.get("action") if isinstance(response, Mapping) else getattr(response, "action", None)
    return action == "accept"


async def _report_progress(context, done: float, total: Optional[float], message: str) -> None:
    """One progress notification for the call `context` serves; none when the Client asked for none."""
    try:
        await context.session.report_progress(done, total, message)
    except Exception:                       # noqa: BLE001, S110 -- a lost notification is not an error
        pass


def _call_tool_result(result: Mapping[str, Any], is_error: bool) -> types.CallToolResult:
    """One answer dict as MCP carries it: both channels for a success, text only for an error."""
    text = [types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]
    structured: Optional[Dict[str, Any]] = None if is_error else dict(result)
    return types.CallToolResult(content=text, structured_content=structured, is_error=is_error)


def serve_stdio(server: Server) -> None:
    """
    Serves `server` over stdin and stdout until the Client closes stdin. While
    it serves, the SDK points file descriptor 1 at stderr, so nothing but the
    protocol reaches stdout (§1.361 b.2).
    """
    async def serve() -> None:
        async with mcp.server.stdio.stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())

    asyncio.run(serve())
