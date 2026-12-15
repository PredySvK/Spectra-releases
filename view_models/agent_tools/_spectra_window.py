"""
What open_project(show_in_spectra) tells the Agent (mcp-gui-host §1.360 b.7):
the project is open in a Spectra window -- said only once the window holds
its claim -- or the window did not take it in time.
"""

from typing import Any, Dict

from ._describe_tool import DESCRIBE, DESCRIBE_PROJECT
from ._open_project_tool import OPEN_PROJECT
from ._tool_result import FAILED, REFUSED, build_tool_error


def build_shown_in_spectra(opened: Dict[str, Any]) -> Dict[str, Any]:
    """
    `opened` -- open_project's answer for the project it opened or created --
    once a window holds the project: the user works on it there, the tools
    only read it.
    """
    project = opened["project"]
    shown = {key: value for key, value in opened.items() if key != "next"}
    shown["message"] = f"{opened['message']} It is open in a Spectra window for the user."
    shown["shown_in_spectra"] = True
    shown["next"] = (f'Tell the user it is open in Spectra. The tools still read it '
                     f'({DESCRIBE}(what="{DESCRIBE_PROJECT}", project="{project}")), but they '
                     f"cannot change it until the user closes it in that window.")
    return shown


def build_window_not_shown(project: str, seconds: float) -> Dict[str, Any]:
    """No window took the project within `seconds` -- it may be asking the user something."""
    return build_tool_error(
        REFUSED, f"Spectra was started, but no window took the project within {seconds:.0f} s.",
        project=project,
        next_step=f"Ask the user to look at Spectra (it may be asking them something); call "
                  f'{OPEN_PROJECT}(project="{project}", show_in_spectra=true) again if no '
                  f"window shows the project.")


def build_window_not_started(project: str, error: BaseException) -> Dict[str, Any]:
    """Spectra itself could not be started."""
    return build_tool_error(
        FAILED, f"Spectra could not be started ({type(error).__name__}: {error}).",
        project=project,
        next_step="Tell the user; they can open the project in Spectra themselves.")
