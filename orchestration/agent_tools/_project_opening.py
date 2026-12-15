"""How a project that did not open -- by open_project, created by it, or re-read before a call -- is told to the Agent."""

from core.project_model import PROJECT_EXTENSION
from view_models.agent_tools import FAILED, NOT_FOUND, REFUSED, build_project_exists_error, build_tool_error

from ._agent_host import ProjectOpening
from ._tool_call import ToolError


def check_opening(written: str, opening: ProjectOpening) -> None:
    """
    Raises the error of a project that did not open -- by open_project, or
    re-read before a call -- worded the same both ways.
    """
    if opening.exists:
        raise ToolError(build_project_exists_error(written))
    if opening.refused:
        raise ToolError(build_tool_error(
            REFUSED, f"Spectra would not open the project: {opening.refused}", project=written,
            next_step="Tell the user why; try again once they have dealt with it."))
    error = opening.unreadable
    if isinstance(error, FileNotFoundError):
        raise ToolError(build_tool_error(
            NOT_FOUND, f"There is no project file at '{written}'.", project=written,
            next_step=f"Check the path with the user and send the absolute path of an "
                      f"existing {PROJECT_EXTENSION} file."))
    if error is not None:
        raise ToolError(build_tool_error(
            FAILED, f"The project file could not be read ({type(error).__name__}: {error}).",
            project=written,
            next_step="Tell the user; open the project in the Spectra window to see what is wrong."))
