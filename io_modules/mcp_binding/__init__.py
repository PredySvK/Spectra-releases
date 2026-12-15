"""
MCP binding: the one place Spectra speaks the Model Context Protocol through
the official SDK `mcp` (mcp-server §1.351 b.3, §1.359).

`build_mcp_server(name, instructions, tools, submit, answer_unexpected,
on_client, confirmation, version)` builds a server, introduced to the Client
as `name` `version`, that lists the given tool definitions (MCP wire
dicts) and hands every call to `submit(name, arguments, reply, progress)`;
`reply(result, is_error)` and `progress(done, total, message)` -- a progress
notification -- may come from any thread. When `submit` raises or an answer cannot be written
as JSON, `answer_unexpected(error, during)` gives the error to answer with.
`on_client(client)` hears once which Client connected. `confirmation`
(`ToolConfirmation`) turns an answer that waits for the user's yes into an
Elicitation where the Client has one (mcp-project §1.355 b.4).
`serve_stdio(server)` serves it over stdin/stdout until the Client hangs up.

The binding knows neither the tools nor a host: the host hands it the list
and the function that runs a call.

What does NOT belong here: the tools, their list or results
(view_models/agent_tools, orchestration/agent_tools), threads and the process
(spectra_mcp.py). The name carries MCP; a bare `mcp` would shadow the SDK.
"""

from ._mcp_server import (
    ClientIntroduced,
    ToolAnswer,
    ToolConfirmation,
    ToolProgress,
    ToolSubmit,
    ToolUnexpected,
    build_mcp_server,
    serve_stdio,
)

__all__ = [
    "ClientIntroduced",
    "ToolAnswer",
    "ToolConfirmation",
    "ToolProgress",
    "ToolSubmit",
    "ToolUnexpected",
    "build_mcp_server",
    "serve_stdio",
]
