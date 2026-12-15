"""delete: a Measurement selection or Result set, only after the user's yes (mcp-tools §1.352 b.8)."""

from ._argument_schemas import PROJECT_ARGUMENT
from ._confirmation import CONFIRM_ARGUMENT, CONFIRM_SCHEMA
from ._tool_definition import PROJECT_WRITES, ToolDefinition

DELETE = "delete"

# What delete deletes (mcp-tools §1.352 b.8).
DELETE_SELECTION = "selection"
DELETE_RESULT_SET = "result_set"
DELETE_WHAT = (DELETE_SELECTION, DELETE_RESULT_SET)


DELETE_TOOL = ToolDefinition(
    name=DELETE,
    title="Delete",
    description=(
        "Delete a Measurement selection (what=\"selection\") or a Result set "
        "(what=\"result_set\", its curves on disk too) from the open project, by name. "
        "Only when the user asks for it: Spectra asks the user first. Where the Client "
        "cannot ask, the answer is outcome \"needs_confirmation\" with a question and a "
        "`confirm` token: ask the user that question and, only if they say yes, call "
        "again with the same arguments and `confirm`. Spectra saves the project after it."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "what": {
                "type": "string",
                "enum": list(DELETE_WHAT),
                "description": "What to delete.",
            },
            "project": PROJECT_ARGUMENT,
            "name": {
                "type": "string",
                "description": "Name of the Measurement selection or Result set.",
            },
            CONFIRM_ARGUMENT: CONFIRM_SCHEMA,
        },
        "required": ["what", "project", "name"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": False,
        "openWorldHint": False,
    },
    project_access=PROJECT_WRITES,
)
