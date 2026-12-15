"""compute: a Result set over a saved Measurement selection, as Calculate & Save does."""

from ._argument_schemas import DSP_SOURCES, PROJECT_ARGUMENT
from ._confirmation import CONFIRM_ARGUMENT, CONFIRM_SCHEMA
from ._tool_definition import PROJECT_WRITES, ToolDefinition

COMPUTE = "compute"

# What compute computes: the Block kind keys a Result set carries (mcp-tools §1.352).
COMPUTE_SPECTRUM = "spectrum"
COMPUTE_ORDER_CUT = "order_cut"
COMPUTE_SPECTROGRAM = "spectrogram"
COMPUTE_OVERALL_LEVEL = "overall_level"
COMPUTE_KINDS = (COMPUTE_SPECTRUM, COMPUTE_ORDER_CUT, COMPUTE_SPECTROGRAM, COMPUTE_OVERALL_LEVEL)


COMPUTE_TOOL = ToolDefinition(
    name=COMPUTE,
    title="Compute Result set",
    description=(
        "Compute a Result set over a saved Measurement selection, as the user's "
        "Calculate & Save does: kind \"spectrum\", \"order_cut\", \"spectrogram\" or "
        "\"overall_level\", with the user's Current DSP parameters "
        "(describe(what=\"dsp_parameters\")), or with dsp=\"defaults\" the DSP Defaults, "
        "as a Report does, so the curves compare with a Report's. `overrides` maps that kind's parameter "
        "names to values for this computation only; they go into the Result set's recipe "
        "and the user's parameters stay as they are; one the computation would not use "
        "(order_cut's overall_level, a step of another tracking mode) is refused with the "
        "reason -- compute kind \"overall_level\" for the Overall Level curve. Give `name` "
        "from what the user asked "
        "for (e.g. \"Gearbox orders 2-4\"); an existing name is replaced only after the "
        "user says yes (outcome \"needs_confirmation\": ask them, then call again with "
        "`confirm`), before anything is computed. The answer gives the Result set's "
        "name, curve counts per channel type, axis ranges and units, and in `warnings` "
        "the measurements skipped and why -- never curve values. A computation still "
        "running after 20 s answers with a `job_id` instead: get its result with "
        "job(action=\"wait\"). Computations run one at a time; a later one is queued. "
        "Spectra saves the project after it. If a Report is wanted too, call "
        "report first: it computes these."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project": PROJECT_ARGUMENT,
            "kind": {
                "type": "string",
                "enum": list(COMPUTE_KINDS),
                "description": "What to compute.",
            },
            "selection": {
                "type": "string",
                "description": "Name of the saved Measurement selection to compute over.",
            },
            "name": {
                "type": "string",
                "description": "Name of the Result set.",
            },
            "overrides": {
                "type": "object",
                "description": ("Parameter name -> value for this computation only, "
                                "names and values as describe(what=\"dsp_parameters\") "
                                "shows them, e.g. {\"fft_size\": \"4096\"}."),
            },
            "dsp": {
                "type": "string",
                "enum": list(DSP_SOURCES),
                "description": "Current DSP parameters (default) or DSP Defaults.",
            },
            CONFIRM_ARGUMENT: CONFIRM_SCHEMA,
        },
        "required": ["project", "kind", "selection"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
    project_access=PROJECT_WRITES,
)
