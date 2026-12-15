"""export: curves or Evaluations into files the user opens (mcp-tools §1.353 b.6)."""

from ._argument_schemas import CURVES_ARGUMENT, PROJECT_ARGUMENT
from ._evaluate_tool import AMPLITUDE_MODES, EVALUATION_NAMES, SPECTRUM_FORMATS
from ._tool_definition import (COMBINATION_AT_LEAST_ONE, COMBINATION_REQUIRES, PROJECT_READS,
                               ArgumentCombination, ToolActions, ToolDefinition)

EXPORT = "export"

# What export writes (mcp-tools §1.353 b.6): curve values, the Evaluation table, pictures.
EXPORT_VALUES = "values"
EXPORT_XLSX = "xlsx"
EXPORT_PNG = "png"
EXPORT_FORMATS = (EXPORT_VALUES, EXPORT_XLSX, EXPORT_PNG)
# A PNG's size in px: by default, and the most the Agent may ask for.
PNG_WIDTH = 1200
PNG_HEIGHT = 800
PNG_MIN_SIZE = 200
PNG_MAX_SIZE = 2000


EXPORT_TOOL = ToolDefinition(
    name=EXPORT,
    title="Export",
    description=(
        "Write curves or Evaluations of the open project to files the user opens: "
        "format=\"values\": one CSV (UTF-8, comma, decimal point), a row per curve point "
        "(source_id, channel, curve, x, y), the values as the user's graph shows them "
        "(Format, Amplitude, dB, units and Display prefix; change them with "
        "spectrum_format, amplitude, db); spectrograms are not in it. "
        "format=\"xlsx\": the Evaluation card's Export XLSX file, one per Evaluation, "
        "with evaluate's evaluation, parameters, spectrum_format and amplitude. "
        "format=\"png\": the graph as the user's graph tab draws it (Graph theme, "
        "legend, units), width x height px (default "
        f"{PNG_WIDTH} x {PNG_HEIGHT}); every curve "
        "goes onto one graph as Load Result Sets puts them, a spectrogram gets its own "
        "PNG per measurement and channel, named after both, its `files` entry "
        "giving their source_id and channel; per_channel=true does the same for the curves. "
        "`curves` (here and in evaluate) picks which curves of the sources to take. Sources: `result_sets` (Result set names) "
        "and `measurements` (Source IDs, for their Imported results), at least one. "
        "Files go to a new folder <folder>/<name> (folder by default the project's "
        "exports folder; an absolute folder elsewhere is created when missing); when "
        "that folder exists, <name>_2, and so on: nothing is ever overwritten. The "
        "answer gives the files, never their content. Do not read the files back: "
        "numbers come from evaluate; tell the user where the files are. Still running after 20 s, it "
        "answers with a `job_id` for job(action=\"wait\"); cancelled, it writes nothing."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project": PROJECT_ARGUMENT,
            "format": {
                "type": "string",
                "enum": list(EXPORT_FORMATS),
                "description": "What to write.",
            },
            "result_sets": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Names of the Result sets to export.",
            },
            "measurements": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Source IDs of measurements whose Imported results to export.",
            },
            "curves": CURVES_ARGUMENT,
            "name": {
                "type": "string",
                "description": "Name of the export folder (default: the first source's name).",
            },
            "folder": {
                "type": "string",
                "description": ("Where the export folder goes: an absolute path, or one "
                                "inside the Project folder (default: its exports folder)."),
            },
            "spectrum_format": {
                "type": "string",
                "enum": list(SPECTRUM_FORMATS),
                "description": "A spectrum's Format (default: the user's).",
            },
            "amplitude": {
                "type": "string",
                "enum": list(AMPLITUDE_MODES),
                "description": "RMS or Peak (default: the user's; xlsx: rms).",
            },
            "db": {
                "type": "boolean",
                "description": "values and png: a spectrum in dB (default: the user's).",
            },
            "evaluation": {
                "type": "string",
                "enum": list(EVALUATION_NAMES),
                "description": "xlsx: which Evaluation, as in evaluate.",
            },
            "parameters": {
                "type": "object",
                "description": "xlsx: the Evaluation's parameters, as in evaluate.",
            },
            "per_channel": {
                "type": "boolean",
                "description": "png: a graph per measurement and channel, not one of every curve.",
            },
            "width": {"type": "integer", "minimum": PNG_MIN_SIZE, "maximum": PNG_MAX_SIZE,
                      "description": f"png: width in px (default {PNG_WIDTH})."},
            "height": {"type": "integer", "minimum": PNG_MIN_SIZE, "maximum": PNG_MAX_SIZE,
                       "description": f"png: height in px (default {PNG_HEIGHT})."},
        },
        "required": ["project", "format"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False,
    },
    # Writes files, not the project (mcp-project §1.355 b.2).
    project_access=PROJECT_READS,
    actions=ToolActions(
        argument="format",
        takes={
            "db": (EXPORT_VALUES, EXPORT_PNG),
            "per_channel": (EXPORT_PNG,),
            "width": (EXPORT_PNG,),
            "height": (EXPORT_PNG,),
            "evaluation": (EXPORT_XLSX,),
            "parameters": (EXPORT_XLSX,),
        },
    ),
    combinations=(
        ArgumentCombination(COMBINATION_REQUIRES, ("parameters", "evaluation"),
                            why="`parameters` belong to one Evaluation."),
        ArgumentCombination(COMBINATION_AT_LEAST_ONE, ("result_sets", "measurements"),
                            why="They are what to export."),
    ),
)
