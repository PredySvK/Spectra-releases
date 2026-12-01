"""
Metadata schema orchestration: storing an edited schema in the project (#424).

Pure functions (no Qt, no AppContext) coordinating the pool update and save.
"""
from typing import TYPE_CHECKING, Dict, Iterable, List

if TYPE_CHECKING:
    from session.data_pool import DataPool

def save_metadata_schema(pool: "DataPool", schema: Dict,
                         acknowledged_conflicts: Iterable[str] = ()) -> List[str]:
    """
    Store the edited metadata schema in the project and save it, unless the project holds other unsaved edits
    (ProjectSession.save_edit).

    The one way a user's schema edit reaches the project: the Metadata Editor
    and the schema conflict dialog's Exclude both come here (DP-d25e2).
    `acknowledged_conflicts` are the conflict keys the user has just seen; they
    are recorded inside the same edit, so the save that stores the schema also
    stores them rather than leaving the project unsaved over a View change.

    If saving fails with OSError or ValueError, the pool still carries the
    schema in memory and the error message is returned for the UI to report.

    Returns:
        List of error messages, or an empty list on success.
    """
    session = pool.project_session
    acknowledged = list(acknowledged_conflicts)

    def edit():
        pool.update_project_schema(schema)
        if acknowledged:
            session.acknowledge_schema_conflicts(acknowledged)

    try:
        session.save_edit(edit)
    except (OSError, ValueError) as error:
        return [f"Metadata schema kept in memory but not saved: {error}"]
    return []
