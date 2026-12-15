"""report: a Report (.pptx) from a built-in Report template (spec #1206, #1228)."""

from ._argument_schemas import DSP_SOURCES, PROJECT_ARGUMENT
from ._tool_definition import (COMBINATION_EXACTLY_ONE, PROJECT_WRITES, ArgumentCombination, ToolActions,
                               ToolDefinition)

REPORT = "report"

# The built-in Report templates (spec #1206).
REPORT_ORDER_ANALYSIS = "order_analysis"
REPORT_MEASUREMENT_COMPARISON = "measurement_comparison"
REPORT_TEMPLATES = (REPORT_ORDER_ANALYSIS, REPORT_MEASUREMENT_COMPARISON)
# The Report parameters of measurement_comparison (spec #1228): exactly one of orders and dominant_count,
# and whether each measurement's Order analysis slides follow the comparison.
REPORT_ORDERS = "orders"
REPORT_DOMINANT_COUNT = "dominant_count"
REPORT_PER_MEASUREMENT = "per_measurement"


REPORT_TOOL = ToolDefinition(
    name=REPORT,
    title="Report",
    description=(
        "Write a Report (PowerPoint .pptx) the user asks for. "
        "template=\"order_analysis\": a Report of one run -- over a Measurement selection of "
        "exactly one measurement Spectra computes an rpm-tracked spectrogram and Overall Level, "
        "finds each channel's 3 Dominant orders and computes their order cuts. "
        "template=\"measurement_comparison\": compares a Measurement selection's "
        "measurements -- order cuts of the named `orders` and the Overall Level, a slide per "
        "channel comparing the Overall Level and per channel and order, one curve per "
        "measurement named by the metadata fields that differ, and a Max table per channel "
        "(a row per measurement, sorted by those fields). The selection "
        "decides measurements and channels. "
        "Slides use the Slide master picked in Settings (else a "
        "built-in one). The Result sets stay in the project, named after the Report; a repeat "
        "gets <name>_2 names and a new folder, nothing is overwritten. dsp=\"defaults\" "
        "(default) computes with the DSP Defaults, so Reports of two runs compare. The file "
        "goes to a new folder <folder>/<name>. Still running "
        "after 20 s, it answers with a `job_id` for job(action=\"wait\"); cancelled, "
        "it writes nothing. Spectra saves the project after it. If the user also wants "
        "values, write the Report first, then evaluate its Result sets, not compute."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project": PROJECT_ARGUMENT,
            "template": {
                "type": "string",
                "enum": list(REPORT_TEMPLATES),
                "description": "Which Report template.",
            },
            "selection": {
                "type": "string",
                "description": ("Name of the saved Measurement selection (order_analysis: one "
                                "measurement)."),
            },
            REPORT_ORDERS: {
                "type": "array",
                "items": {"type": "number"},
                "description": ("measurement_comparison: the orders to compare, numbers above 0 "
                                "(e.g. [1, 2, 23.5]). Give either orders or dominant_count."),
            },
            REPORT_DOMINANT_COUNT: {
                "type": "integer",
                "description": "measurement_comparison: instead of orders, each channel's N Dominant orders.",
            },
            REPORT_PER_MEASUREMENT: {
                "type": "boolean",
                "description": ("measurement_comparison: add each measurement's Order analysis "
                                "slides (default false)."),
            },
            "name": {
                "type": "string",
                "description": "Name of the Report (default: the Report template's).",
            },
            "dsp": {
                "type": "string",
                "enum": list(DSP_SOURCES),
                "description": "DSP Defaults (default) or Current DSP parameters.",
            },
            "folder": {
                "type": "string",
                "description": ("Where the Report's folder goes: an absolute path, or one "
                                "inside the Project folder (default: its reports folder)."),
            },
        },
        "required": ["project", "template", "selection"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
    # Writes Result sets into the project, then the Report's file (spec #1206).
    project_access=PROJECT_WRITES,
    # A Report template's parameters live here only (§1.352 b.9).
    actions=ToolActions(
        argument="template",
        takes={key: (REPORT_MEASUREMENT_COMPARISON,)
               for key in (REPORT_ORDERS, REPORT_DOMINANT_COUNT, REPORT_PER_MEASUREMENT)},
    ),
    combinations=(
        ArgumentCombination(COMBINATION_EXACTLY_ONE, (REPORT_ORDERS, REPORT_DOMINANT_COUNT),
                            why="Which orders to compare is the user's choice: ask them which orders, or "
                                "how many Dominant orders to find.",
                            actions=(REPORT_MEASUREMENT_COMPARISON,)),
    ),
)
