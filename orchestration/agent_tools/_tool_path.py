"""
The one check every path from a tool's input goes through, and the one way
`project` is matched against the open project (mcp-project §1.357).
"""

import ntpath
import os
from typing import Optional

from io_modules.project_store import project_folder, project_identity
from view_models.agent_tools import NO_PROJECT, OPEN_PROJECT, build_tool_error

from ._agent_host import AgentHost
from ._tool_call import ToolError, build_invalid_argument

_SEND_ABSOLUTE = "Send an absolute path."


def resolve_tool_path(path: str, *, argument: str, folder: Optional[str],
                      project: Optional[str] = None) -> str:
    """
    `path` from the `argument` of a tool, made absolute and normalised.

    An absolute path -- on Windows one with a drive or UNC share, see
    `is_rooted_without_drive` -- passes as it is: there is no allow-list in v1 (§1.357
    b.1), so this is where one would plug in. A relative path is only good
    inside the Project folder `folder` and is resolved against it; with no
    project open, or leaving that folder, it is refused. The working folder of
    this process is never used -- every Client sets it differently (b.3).
    `project` is what the error echoes back.
    """
    def refuse(message: str) -> ToolError:
        return build_invalid_argument(project, message, _SEND_ABSOLUTE)

    if not path.strip():
        raise refuse(f"The argument '{argument}' is empty.")
    if is_rooted_without_drive(path):
        raise refuse(f"The argument '{argument}' ({path}) has no drive letter or network share.")
    if os.path.isabs(path):
        return os.path.normpath(path)
    if folder is None:
        raise refuse(f"The argument '{argument}' is a relative path ({path}) and no project "
                     f"is open to resolve it against.")
    folder = os.path.normpath(folder)
    resolved = os.path.normpath(os.path.join(folder, path))
    try:
        inside = os.path.normcase(os.path.commonpath([resolved, folder])) == os.path.normcase(folder)
    except ValueError:   # another drive on Windows
        inside = False
    if not inside:
        raise refuse(f"The argument '{argument}' is a relative path ({path}) that leaves the "
                     f"Project folder.")
    return resolved


def is_rooted_without_drive(path: str, pathmod=os.path) -> bool:
    r"""
    True for a Windows path like `\proj\p.nvhproject`: it starts at a root but
    names no drive or UNC share. Python before 3.13 calls it absolute and
    `realpath` puts the drive of this process's working folder in front, which
    §1.357 b.3 forbids. Never true outside Windows; `pathmod` lets a test ask
    as Windows would.
    """
    if pathmod is not ntpath:
        return False
    drive, rest = ntpath.splitdrive(path)
    return not drive and rest[:1] in ("\\", "/")


def resolve_open_project_folder(host: AgentHost) -> Optional[str]:
    """The Project folder relative paths resolve against; None with no saved project open."""
    path = host.session.path
    return project_folder(path) if path is not None else None


def resolve_project(host: AgentHost, project: str) -> str:
    """
    The open project's path when `project` names it, else a `no_project`
    error: nothing opens on its own (§1.356 b.2). Two paths name the same
    project when `project_identity` says so -- a symlink, a mapped drive and
    its UNC path are one project.
    """
    path = resolve_tool_path(project, argument="project", folder=resolve_open_project_folder(host),
                             project=project)
    open_path = host.session.path
    if open_path is not None and project_identity(path) == project_identity(open_path):
        return open_path
    message = ("No project is open." if open_path is None else
               f"Spectra has the project '{host.session.project.name}' open, not this one.")
    raise ToolError(build_tool_error(
        NO_PROJECT, message, project=project,
        next_step=f'Call {OPEN_PROJECT}(project="{project}") first.'))
