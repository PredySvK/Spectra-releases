"""save_import_template: a new Import template into the user's library (mcp-tools §1.362)."""

from ._argument_schemas import SAMPLES_ARGUMENT, TEMPLATE_ARGUMENT
from ._tool_definition import PROJECT_NONE, ToolDefinition

SAVE_IMPORT_TEMPLATE = "save_import_template"

# The template's shape goes here, not into the schema: the schema stays within
# its budget, with no exception for this tool (mcp-tools §1.362 b.4,
# mcp-server §1.364 b.6); describe gives a whole template as the pattern.
_SAVE_IMPORT_TEMPLATE_DESCRIPTION = (
    "Save a new Import template -- how Spectra reads one kind of table file (.xlsx, .csv, "
    ".txt) -- into the user's library, as the Import wizard's Save does. Read the sample files "
    "yourself, write the whole template as JSON of format 2 in `template` and give the files in "
    "`samples`. Dry-run it first with describe(what=\"import_template\", template, samples): "
    "the same answer, nothing saved. A name the library or a built-in template has is refused "
    "with a free `suggested_name`; nothing is ever replaced. While a sample or a channel does "
    "not fit, it is refused with `problems` and the Channel preview. "
    "Fields: name; file_pattern (e.g. \"*.xlsx\"); anchor_text (first cell of the heading row) "
    "or heading_row (from 1); layout xy_pairs | shared_x | single_curve; data_kind order_cut | "
    "spectrum | overall_level | order_residual | time_signal; sheet_rule all | first_n | "
    "without_last_n | listed, with sheets or sheet_count; x_unit, amplitude_unit; simulated "
    "(true: simulated, false: measured); amplitude rms | peak | peak_to_peak | from_header; "
    "source_format (spectrum) linear | power | psd; skipped_columns [[sheet, column from 0]]; "
    "texts; roles. Chips: each of `texts` is a source -- header (row_above 0 = the heading "
    "row, 1 = the row above it), sheet, file_name or folder -- split at each character of its "
    "`delimiters` into chips; a role names one chip as {source, row_above, chip}, chip counted "
    "from 0, or from the end when negative. roles: name (list of chips, joined), axis (chip), "
    "order (chip or number), fields [{field, chip, value: chip | number}]. Example: heading "
    "cells \"ACC1:1:+X (m/s2)\" with texts [{\"source\": \"header\", \"row_above\": 0, "
    "\"delimiters\": \":\"}] and roles {\"name\": [{\"source\": \"header\", \"chip\": 0}, "
    "{\"source\": \"header\", \"chip\": 1}], \"axis\": {\"source\": \"header\", \"chip\": 2}} "
    "give channel ACC1:1 with axis +X. A whole template to start from: "
    "describe(what=\"import_template\", name). Leave out what you do not know: Spectra fills it "
    "from the samples and `filled` says what. Measured or simulated, the amplitude and a unit "
    "the headings do not state or that differs have no default: take them only from the files' "
    "text, else ask the user, and tell the user what you chose. Duplicate curves are only "
    "reported (`duplicates`); write them into skipped_columns only when the user says so. Read "
    "files with it afterwards through update_data_pool(import_templates). Needs no project. "
    "Still reading the samples after 20 s, it answers with a `job_id` for job(action=\"wait\")."
)


SAVE_IMPORT_TEMPLATE_TOOL = ToolDefinition(
    name=SAVE_IMPORT_TEMPLATE,
    title="Save Import template",
    description=_SAVE_IMPORT_TEMPLATE_DESCRIPTION,
    input_schema={
        "type": "object",
        "properties": {
            "samples": SAMPLES_ARGUMENT,
            "template": TEMPLATE_ARGUMENT,
        },
        "required": ["samples", "template"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
    # The user's library, not a project (mcp-tools §1.362).
    project_access=PROJECT_NONE,
)
