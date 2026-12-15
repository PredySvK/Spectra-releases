"""
Result-set orchestration: decide which cached curves a dock may read, and read
them onto it.

This floor turns project state into a read plan and reports decisions that need
the GUI's involvement, such as a curve-count confirmation. Once the GUI has
confirmed the plan, ``run_result_set_load`` runs the whole Load Result Sets
job: pending bookkeeping, plan order, error and Cancel cleanup, adoption of
live curves and the summary line. The GUI only draws the finished curves.
``plan_result_set_read`` is what reading one set reads, of any kind, and
``resolve_stored_item`` a read item as it goes onto a graph and
``apply_result_set_items`` a read set landing on one --
the Agent's evaluate reads a set through both; ``resolve_result_set_files``
is where the files of the sets the project knows sit.
Carrying result sets along on Save As is `orchestration.project_folder`.

What does not belong here: Qt dialogs and dock widgets (gui/), project/session
mutation (session/), or HDF5 reading itself (io_modules/).
"""

from orchestration.result_sets._load_plan import (
    ResultSetLoadPlan,
    plan_result_set_load,
    plan_result_set_read,
    resolve_result_set_files,
)
from orchestration.result_sets._load_run import apply_result_set_items, resolve_stored_item, run_result_set_load

__all__ = [
    "ResultSetLoadPlan",
    "plan_result_set_load",
    "plan_result_set_read",
    "resolve_result_set_files",
    "apply_result_set_items",
    "resolve_stored_item",
    "run_result_set_load",
]
