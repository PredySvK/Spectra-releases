"""
What update_data_pool and open_project(create) tell the Agent (mcp-tools
§1.352 b.8, mcp-project §1.355 b.3): how many measurements were added and how
many the Data Pool has, which files did not fit their Import template, which
folders could not be read -- never a measurement removed, never a project
written over.
"""

from dataclasses import dataclass
from typing import Any, Dict, Sequence, Tuple

from ._project_summary import build_listed
from ._describe_tool import DESCRIBE, DESCRIBE_PROJECT
from ._find_measurements_tool import FIND_MEASUREMENTS
from ._open_project_tool import OPEN_PROJECT
from ._save_selection_tool import SAVE_SELECTION
from ._update_data_pool_tool import UPDATE_DATA_POOL
from ._tool_result import FAILED, INVALID_ARGUMENT, build_tool_error, build_tool_result


@dataclass(frozen=True)
class DataPoolUpdate:
    """
    One update of the Data Pool as orchestration found it: `added` new
    measurements, `measurements` in the Data Pool after it, `misfits` as
    (file, Import template, why) and `failures` as (folder, why).
    """

    added: int
    measurements: int
    misfits: Tuple[Tuple[str, str, str], ...] = ()
    failures: Tuple[Tuple[str, str], ...] = ()


def _update_fields(update: DataPoolUpdate) -> Dict[str, Any]:
    fields: Dict[str, Any] = {"added": update.added, "measurements": update.measurements}
    if update.misfits:
        fields["misfits"] = build_listed([{"file": path, "import_template": template, "reason": reason}
                                          for path, template, reason in update.misfits])
    if update.failures:
        fields["unread_folders"] = build_listed([{"folder": folder, "reason": reason}
                                                 for folder, reason in update.failures])
    return fields


def _update_next(project: str, update: DataPoolUpdate) -> str:
    if update.misfits:
        return ("Tell the user which files did not fit their Import template; then "
                f'{DESCRIBE}(what="{DESCRIBE_PROJECT}", project="{project}") for a summary.')
    return (f'Call {DESCRIBE}(what="{DESCRIBE_PROJECT}", project="{project}") for a summary, or '
            f"{FIND_MEASUREMENTS} to look for measurements.")


def build_data_pool_update(project: str, update: DataPoolUpdate) -> Dict[str, Any]:
    """update_data_pool's answer."""
    message = (f"Added {update.added} measurement(s) to the Data Pool; it has "
               f"{update.measurements} now.")
    if update.failures:
        message += f" {len(update.failures)} folder(s) could not be read."
    return build_tool_result(message, project=project, **_update_fields(update),
                             next_step=_update_next(project, update))


def build_created_project(project: str, name: str, update: DataPoolUpdate,
                          unreadable_files: Sequence[str] = (),
                          partially_read: Sequence[str] = ()) -> Dict[str, Any]:
    """
    open_project(create)'s answer: the new project, open, with what its data
    folders brought and the Read problems describe(what=project) would list --
    a new project has no Measurement selection or Result set yet, but its
    Test setups and metadata fields only describe(what=project) lists.
    """
    message = f"Created the project '{name}' with {update.measurements} measurement(s)."
    if update.failures:
        message += f" {len(update.failures)} folder(s) could not be read."
    problems = len(unreadable_files) + len(partially_read)
    if problems:
        message += f" {problems} file(s) could not be read in full."
    return build_tool_result(message, project=project, name=name, created=True,
                             **_update_fields(update),
                             read_problems={"unreadable_files": build_listed(list(unreadable_files)),
                                            "partially_read": build_listed(list(partially_read))},
                             next_step=_created_next(update, problems))


def _created_next(update: DataPoolUpdate, problems: int) -> str:
    if not update.measurements:
        return f"Call {UPDATE_DATA_POOL} with `add` to bring measurements into the Data Pool."
    find = (f'call {DESCRIBE}(what="{DESCRIBE_PROJECT}") for its Test setups and metadata fields -- the '
            f"column keys {FIND_MEASUREMENTS} and {SAVE_SELECTION} filter by -- or {FIND_MEASUREMENTS} "
            f"to list the measurements by Source ID.")
    if update.misfits or problems:
        return f"Tell the user which files did not fit their Import template or could not be read; then {find}"
    return find[0].upper() + find[1:]


def build_data_pool_update_failed(project: str, reasons: Sequence[str]) -> Dict[str, Any]:
    """The Data Pool's Add or Refresh failed as a whole: nothing of it was kept."""
    why = f" ({'; '.join(reasons)})" if reasons else ""
    return build_tool_error(
        FAILED, f"Updating the Data Pool failed{why}; nothing was kept.", project=project,
        next_step="Tell the user; the server's log has the details.")


def build_project_exists_error(project: str) -> Dict[str, Any]:
    """open_project(create) over an existing file: it is never written over (§1.355 b.3)."""
    return build_tool_error(
        INVALID_ARGUMENT, f"There is a project at '{project}' already; Spectra does not write "
                          f"over it.", project=project,
        next_step=f'Open it with {OPEN_PROJECT}(project="{project}"), or create the new project '
                  f"under another name. Do not delete or move the existing project to make room "
                  f"without the user's say.")
