"""
The owning thread of the Agent tools (mcp-server §1.351 b.4, §1.359 b.3):
`AgentLoop` runs the tool calls, what the background job runner posts back
and the host's clock from one queue, and starts the tool core lazily on the
first call through the start function it is given.

Light on purpose (mcp-gui-host §1.361 b.3): standard library and the tool
list's wording only, never `orchestration.agent_tools` -- nothing that
computes, reads measurements or draws loads before the first call. Qt-free;
spectra_mcp.py runs it on its main thread, the tests' rig on theirs.
"""

from orchestration.agent_loop._agent_loop import AgentLoop, Clock, ToolCore

__all__ = ["AgentLoop", "Clock", "ToolCore"]
