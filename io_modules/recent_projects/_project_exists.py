"""One recent project file: is it still there?"""

import os
from typing import Tuple


def read_project_exists(path: str) -> Tuple[str, bool]:
    """`(path, exists)` -- the path travels with the answer so a job step's result names its project."""
    return path, os.path.exists(path)
