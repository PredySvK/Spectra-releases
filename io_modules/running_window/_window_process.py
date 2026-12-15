"""Starting a Spectra window on a project from a process that has none -- the MCP server (mcp-gui-host §1.360 b.7)."""

import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from core.asset_paths import build_installed_path, is_frozen_build

# Where main.py lies when Spectra runs from its sources: the repository's root.
_SOURCE_ROOT = Path(__file__).resolve().parents[2]


def build_window_command(project_path: str, *, frozen: Optional[bool] = None,
                         executable: Optional[str] = None,
                         source_root: Optional[Path] = None) -> List[str]:
    """
    The command line that opens a Spectra window on `project_path`: the
    Spectra executable beside this one in an installed Spectra (spectra-mcp.exe
    lies in the same folder as Spectra.exe), else this Python running main.py
    of the sources. main.py itself raises the window that holds the project
    already, if one does.
    """
    frozen = is_frozen_build() if frozen is None else frozen
    executable = executable or sys.executable
    if frozen:
        return [build_installed_path("Spectra.exe", executable), project_path]
    return [executable, str((source_root or _SOURCE_ROOT) / "main.py"), project_path]


def run_spectra_window(project_path: str) -> None:
    """
    Starts a Spectra window on `project_path` as a process of its own, which
    outlives this one; returns once it is started, without waiting for the
    window. Raises OSError when it cannot be started.
    """
    command = build_window_command(project_path)
    options = {}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    # Never this process's stdio: in the MCP server stdout is the protocol (mcp-gui-host §1.361 b.2).
    # The folder of the program itself, the executable or main.py: never this process's.
    subprocess.Popen(command, cwd=str(Path(command[-2]).parent),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, **options)
