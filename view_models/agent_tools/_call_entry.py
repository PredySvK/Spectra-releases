"""
One tool call as one line of the server log (mcp-gui-host §1.361 b.7): the
tool, its action and project, short arguments, how long it took and how it
ended. Never curve data or values, never the Agent's text: a long string is
cut, a list or an object is only counted.
"""

from typing import Any, Dict, Mapping

# A string argument longer than this is cut in the log; a Windows path fits.
MAX_LOGGED_TEXT = 300


def build_call_entry(name: str, arguments: Any, result: Mapping[str, Any], is_error: bool,
                     seconds: float, job_id: str = "") -> str:
    """
    `call describe what='project' project='C:\\p.nvhproject' -> ok (12 ms)`;
    with `job_id` the end of the job a call started, as `job k3x9 compute ...`.
    """
    if isinstance(arguments, Mapping):
        written = " ".join(f"{key}={_short(value)}" for key, value in arguments.items())
    else:
        written = f"arguments={_short(arguments)}"
    start = f"job {job_id}" if job_id else "call"
    return (f"{start} {name}{' ' + written if written else ''} -> {_ending(result, is_error)} "
            f"({seconds * 1000:.0f} ms)")


def _ending(result: Mapping[str, Any], is_error: bool) -> str:
    if not is_error:
        outcome = result.get("outcome")
        return f"outcome {outcome}" if outcome else "ok"
    error: Dict[str, Any] = result.get("error") or {}
    code = error.get("code", "?")
    return f"error {code} {error['id']}" if "id" in error else f"error {code}"


def _short(value: Any) -> str:
    if isinstance(value, str):
        if len(value) > MAX_LOGGED_TEXT:
            return repr(value[:MAX_LOGGED_TEXT]) + f"... ({len(value)} chars)"
        return repr(value)
    if isinstance(value, Mapping):
        return f"{{{len(value)} keys}}"
    if isinstance(value, (list, tuple)):
        return f"[{len(value)} items]"
    if value is None or isinstance(value, (bool, int, float)):
        return repr(value)
    return f"<{type(value).__name__}>"
