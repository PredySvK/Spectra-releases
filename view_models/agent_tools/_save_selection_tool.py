"""save_selection: a named rule over the Data Pool's columns, stored in the open project."""

from ._argument_schemas import PROJECT_ARGUMENT, RANGES_ARGUMENT, WHERE_ARGUMENT
from ._confirmation import CONFIRM_ARGUMENT, CONFIRM_SCHEMA
from ._tool_definition import PROJECT_WRITES, ToolDefinition

SAVE_SELECTION = "save_selection"


SAVE_SELECTION_TOOL = ToolDefinition(
    name=SAVE_SELECTION,
    title="Save Measurement selection",
    description=(
        "Save a Measurement selection in the open project: a named rule over the Data "
        "Pool's columns that a computation runs over. `where` and `ranges` take the same "
        "column keys and values as find_measurements; with neither, the selection is the "
        "whole Data Pool. The answer tells how many measurements and channels a "
        "computation over it runs on. Saving the same rule under an existing name returns "
        "that selection; another rule under an existing name replaces it only after the "
        "user says yes (outcome \"needs_confirmation\": ask them, then call again with "
        "`confirm`). A rule that matches no measurement is refused with the values the "
        "Data Pool has. Spectra saves the project after it."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project": PROJECT_ARGUMENT,
            "name": {
                "type": "string",
                "description": "Name of the Measurement selection.",
            },
            "where": WHERE_ARGUMENT,
            "ranges": RANGES_ARGUMENT,
            CONFIRM_ARGUMENT: CONFIRM_SCHEMA,
        },
        "required": ["project", "name"],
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
