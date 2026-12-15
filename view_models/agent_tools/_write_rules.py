"""
How the write rules speak to the Agent (mcp-project §1.355, mcp-gui-host
§1.360, mcp-tools §1.354 b.9): the note on a read while a Spectra window
holds the project, the refusal of a write then, the error of a write the
project could not keep, and the server log's line of every write.
"""

from typing import Any, Dict, Optional

from ._open_project_tool import OPEN_PROJECT
from ._tool_result import FAILED, REFUSED, build_tool_error

# A read while a window holds the project reads the file: what the user has
# not saved in the window is not in it (§1.355 b.5).
WINDOW_HOLDS_WARNING = (
    "The project is open in a Spectra window; this reads the project file, so changes "
    "not yet saved in the window are not visible here.")


def build_window_holds_refusal(tool: str, project: str) -> Dict[str, Any]:
    """A write while a window holds the project: only the window writes it (§1.360 b.5 b, b.6)."""
    return build_tool_error(
        REFUSED, f"The project is open in a Spectra window, so {tool} cannot change it: only "
                 f"that window writes the project.",
        project=project,
        next_step="Ask the user to close the project in the Spectra window (saving what they "
                  "want to keep), then call again.")


def build_unsaved_write_error(project: str, done: str, error: BaseException,
                              reverted: bool) -> Dict[str, Any]:
    """
    A write the project file could not take (§1.354 b.9): `done` says what
    was made in memory, `reverted` whether the project was re-read from disk,
    so nothing of it was kept.
    """
    reason = f"{type(error).__name__}: {error}"
    if reverted:
        return build_tool_error(
            FAILED, f"{done}, but the project could not be saved ({reason}); nothing was kept.",
            project=project,
            next_step="Tell the user the project file could not be written (full disk, "
                      "read-only file or folder?); do not retry until they have fixed it.")
    return build_tool_error(
        FAILED, f"{done}, but the project could not be saved ({reason}), and re-reading it "
                f"from disk failed too.",
        project=project,
        next_step=f'Tell the user; then call {OPEN_PROJECT}(project="{project}") to re-read '
                  f"the project before anything else.")


def build_write_entry(tool: str, done: str, project_path: str,
                      error: Optional[BaseException] = None) -> str:
    """
    One write as one line of the server log (§1.355 b.9): what the tool did
    to which project and whether the project file took it. Names only, never
    data.
    """
    ending = "saved" if error is None else f"NOT saved ({type(error).__name__}: {error})"
    return f"write {tool}: {done} in {project_path} -> {ending}"
