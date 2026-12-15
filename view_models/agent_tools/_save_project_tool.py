"""save_project: confirm the open project is on disk."""

from ._argument_schemas import PROJECT_ARGUMENT
from ._tool_definition import PROJECT_WRITES, ToolDefinition

SAVE_PROJECT = "save_project"


SAVE_PROJECT_TOOL = ToolDefinition(
    name=SAVE_PROJECT,
    title="Save project",
    description=(
        "Save the open project. Spectra already saves it after every change the tools "
        "make, so this confirms that everything is on disk."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project": PROJECT_ARGUMENT,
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
)
