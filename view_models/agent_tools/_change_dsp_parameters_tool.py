"""change_dsp_parameters: the user's Current DSP parameters, not a project's (mcp-project §1.358)."""

from ._compute_tool import COMPUTE_KINDS
from ._tool_definition import PROJECT_NONE, ToolDefinition

CHANGE_DSP_PARAMETERS = "change_dsp_parameters"

# change_dsp_parameters' kinds: each compute kind's ribbon values, and the
# Tacho cleaning of Settings -- what describe(what=dsp_parameters) shows.
DSP_TACHO_CLEANING = "tacho_cleaning"
DSP_PARAMETER_KINDS = (*COMPUTE_KINDS, DSP_TACHO_CLEANING)


CHANGE_DSP_PARAMETERS_TOOL = ToolDefinition(
    name=CHANGE_DSP_PARAMETERS,
    title="Change DSP parameters",
    description=(
        "Change the user's Current DSP parameters -- what compute and the user's own "
        "Calculate in Spectra compute with -- only when the user explicitly asks for it. "
        "kind \"spectrum\", \"order_cut\", \"spectrogram\" or \"overall_level\": that "
        "kind's ribbon parameters; kind \"tacho_cleaning\": the Tacho cleaning of "
        "Settings. `parameters` maps names to values as describe(what=\"dsp_parameters\") "
        "shows them, e.g. {\"fft_size\": \"4096\"}; every value is written or none. "
        "Nothing else -- DSP Defaults, units, display settings -- can be changed. Running "
        "Spectra windows show the new values at once; a computation already started "
        "keeps the parameters it started with. For one computation only, use compute's "
        "`overrides` instead. Needs no project."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": list(DSP_PARAMETER_KINDS),
                "description": "Whose parameters to change.",
            },
            "parameters": {
                "type": "object",
                "description": ("Parameter name -> new value, as "
                                "describe(what=\"dsp_parameters\") shows them."),
            },
        },
        "required": ["kind", "parameters"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
    # The user's, not a project's (mcp-project §1.358 b.2).
    project_access=PROJECT_NONE,
)
