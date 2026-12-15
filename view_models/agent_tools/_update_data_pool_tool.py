"""update_data_pool: re-read the open project's data folders and add more (mcp-project §1.355 b.3)."""

from ._argument_schemas import PROJECT_ARGUMENT
from ._tool_definition import COMBINATION_REQUIRES, PROJECT_WRITES, ArgumentCombination, ToolDefinition

UPDATE_DATA_POOL = "update_data_pool"


UPDATE_DATA_POOL_TOOL = ToolDefinition(
    name=UPDATE_DATA_POOL,
    title="Update Data Pool",
    description=(
        "Update the Data Pool of the open project: re-read its data folders (Refresh) "
        "and add `add` -- absolute paths of files and folders (with subfolders). "
        "`import_templates` names existing Import templates (built-in, the user's "
        "library or the project's) that read the table files they fit; a file that does not fit is "
        "listed in `misfits`, not added. Never removes a measurement. Answers how many "
        "were added and how many the Data Pool has; still running after 20 s, a "
        "`job_id` for job(action=\"wait\"). Spectra saves the project after it."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project": PROJECT_ARGUMENT,
            "add": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Absolute paths of the files and folders to add.",
            },
            "import_templates": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Names of the Import templates that read what `add` names.",
            },
        },
        "required": ["project"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    project_access=PROJECT_WRITES,
    combinations=(
        ArgumentCombination(COMBINATION_REQUIRES, ("import_templates", "add"),
                            why="Import templates read what `add` names."),
    ),
)
