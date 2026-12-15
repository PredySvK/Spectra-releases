"""open_project: open or create the one project the other tools work on (mcp-project §1.355 b.3)."""

from ._tool_definition import COMBINATION_REQUIRES, PROJECT_NONE, ArgumentCombination, ToolDefinition
from ._update_data_pool_tool import UPDATE_DATA_POOL

OPEN_PROJECT = "open_project"


OPEN_PROJECT_TOOL = ToolDefinition(
    name=OPEN_PROJECT,
    title="Open project",
    description=(
        "Open a Spectra project (.nvhproject file) so the other tools can work on it, "
        "or create one. Spectra holds one open project at a time; opening another "
        "replaces it, opening the same one re-reads it from disk, and its data folders "
        "are re-read too. The project file is not changed. Pass the absolute path; call "
        "describe(what=\"project\") next. create=true makes a new, empty project there "
        "-- never over an existing file -- with `data_folders` in its Data Pool; still "
        "adding after 20 s, it answers with a `job_id` for job(action=\"wait\"). "
        "show_in_spectra=true, only when the user asks, opens it in a Spectra window and "
        "answers once the window holds it; the tools then only read it until the user "
        "closes it there."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project": {
                "type": "string",
                "description": "Absolute path of the .nvhproject file to open or create.",
            },
            "create": {
                "type": "boolean",
                "description": "Create a new project at `project` (default false).",
            },
            "data_folders": {
                "type": "array",
                "items": {"type": "string"},
                "description": "With create: absolute paths of the folders of measurements "
                               "to add.",
            },
            "show_in_spectra": {
                "type": "boolean",
                "description": "Open the project in a Spectra window for the user (default "
                               "false).",
            },
        },
        "required": ["project"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
    # It opens the project; the file is not written.
    project_access=PROJECT_NONE,
    combinations=(
        ArgumentCombination(COMBINATION_REQUIRES, ("data_folders", "create"),
                            why=f"Add folders to an existing project with {UPDATE_DATA_POOL}(add=[...])."),
    ),
)
