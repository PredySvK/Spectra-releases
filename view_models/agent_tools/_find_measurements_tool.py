"""find_measurements: a page of the Data Pool's measurements by their columns' values (mcp-tools §1.353 b.5)."""

from ._argument_schemas import PROJECT_ARGUMENT, RANGES_ARGUMENT, WHERE_ARGUMENT
from ._page import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, PAGE_ARGUMENTS
from ._tool_definition import PROJECT_READS, ToolDefinition

FIND_MEASUREMENTS = "find_measurements"


FIND_MEASUREMENTS_TOOL = ToolDefinition(
    name=FIND_MEASUREMENTS,
    title="Find measurements",
    description=(
        "Find measurements in the Data Pool of the open project by the values of their "
        "columns, page by page. `where` maps a text column's key to a list of accepted "
        "values; `ranges` maps a number or date column's key to [low, high], both "
        "included (dates as \"YYYY-MM-DD\"). A measurement is found when it fits every "
        "column named; with neither, every measurement is listed. Column keys are the "
        "metadata field keys describe(what=\"project\") lists, and the built-in text "
        "columns identity.data_pool_label (Test setup), identity.file_name, "
        "identity.channel (channel name without direction), identity.direction (X, Y or Z, no sign) and "
        "identity.channel_type; describe(what=\"field\", name=<key>) gives a column's "
        "kind and values. Rows come in the Data Pool's order (by Test setup, as the "
        "window shows them) and name each measurement by its Source ID, which the other "
        "tools take. Pages: page_size up to "
        f"{MAX_PAGE_SIZE} (default {DEFAULT_PAGE_SIZE}); send back the `total` you got so "
        "Spectra can say when it changed."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project": PROJECT_ARGUMENT,
            "where": WHERE_ARGUMENT,
            "ranges": RANGES_ARGUMENT,
            **PAGE_ARGUMENTS,
        },
        "required": ["project"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": True,
        "openWorldHint": False,
    },
    project_access=PROJECT_READS,
)
