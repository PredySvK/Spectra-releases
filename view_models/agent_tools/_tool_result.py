"""The one shape of every Agent tool's answer: a short dict (mcp-tools §1.353, §1.354)."""

import secrets
import traceback
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple

# The six stable codes an error carries (mcp-tools §1.354 b.2).
INVALID_ARGUMENT = "invalid_argument"
NO_PROJECT = "no_project"
NOT_FOUND = "not_found"
REFUSED = "refused"
FAILED = "failed"
INTERNAL = "internal"
ERROR_CODES = (INVALID_ARGUMENT, NO_PROJECT, NOT_FOUND, REFUSED, FAILED, INTERNAL)

# An invalid_argument names at most this many valid values; the rest is a count.
MAX_VALID_VALUES = 20


def build_tool_result(message: str, *, next_step: str, project: Optional[str] = None,
                      warnings: Iterable[str] = (), files: Sequence[Dict[str, Any]] = (),
                      **data: Any) -> Dict[str, Any]:
    """
    A success: `message` (one sentence on what happened), the tool's own data,
    `files` (only when something was written) and `next` (the next step; left
    out when `next_step` is "", an answer with no step to add).

    `project` is the project path exactly as the Agent wrote it
    (mcp-project §1.357 b.5). `warnings` are the reservations of a success, such
    as what a partial computation skipped (§1.354 b.5).
    """
    result: Dict[str, Any] = {"message": message}
    if project is not None:
        result["project"] = project
    result.update(data)
    warnings = list(warnings)
    if warnings:
        result["warnings"] = warnings
    if files:
        result["files"] = [dict(entry) for entry in files]
    if next_step:
        result["next"] = next_step
    return result


def build_tool_error(code: str, message: str, *, next_step: str, project: Optional[str] = None,
                     valid: Optional[Sequence[Any]] = None, **details: Any) -> Dict[str, Any]:
    """
    A failure: the success shape plus `error`, which carries one of the six
    codes. `next` is required -- the Agent must learn how to go on.

    `valid` lists what an invalid_argument would have accepted: at most
    MAX_VALID_VALUES of them, then how many more there are. `details` go into
    `error` as they are (an `internal` error's id, for one).
    """
    if code not in ERROR_CODES:
        raise ValueError(f"unknown error code {code!r}")
    if not next_step:
        raise ValueError("an error needs a next step")
    error: Dict[str, Any] = {"code": code}
    if valid is not None:
        values = list(valid)
        error["valid"] = values[:MAX_VALID_VALUES]
        if len(values) > MAX_VALID_VALUES:
            error["more"] = f"and {len(values) - MAX_VALID_VALUES} more; see describe"
    error.update(details)
    result: Dict[str, Any] = {"message": message}
    if project is not None:
        result["project"] = project
    result["error"] = error
    result["next"] = next_step
    return result


def build_internal_error(error: BaseException, *, log_path: str,
                         during: str = "") -> Tuple[Dict[str, Any], str]:
    """
    What an unexpected exception becomes (mcp-tools §1.354 b.6): the result,
    with its type and message, a short random id and the path of the server
    log, and the log entry, with the traceback under the same id -- never in
    the result. `during` says what was being done, for the log.
    """
    error_id = secrets.token_hex(4)
    entry = (f"INTERNAL ERROR {error_id}{': ' + during if during else ''}:\n"
             + "".join(traceback.format_exception(error)).rstrip())
    kind = type(error).__name__
    return build_tool_error(
        INTERNAL, f"Spectra hit an unexpected error ({kind}: {error}).",
        next_step=(f"Tell the user Spectra failed with error {error_id}; the server log "
                   f"{log_path} has the details. Do not retry the same call."),
        id=error_id, type=kind, detail=str(error), log=log_path,
    ), entry
