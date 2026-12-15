"""
Input-schema fragments more than one Agent tool takes, so those tools read an
argument the same way (mcp-tools §1.352). A tool's own arguments live in its
own module; `ToolDefinition.build_wire` gives every tool its own copies.
"""

from typing import Any, Dict

PROJECT_ARGUMENT: Dict[str, Any] = {
    "type": "string",
    "description": "Path of the open project's .nvhproject file, as passed to open_project.",
}

# Which DSP parameters a Report, compute or evaluate(selection) runs with.
DSP_DEFAULTS = "defaults"
DSP_CURRENT = "current"
DSP_SOURCES = (DSP_DEFAULTS, DSP_CURRENT)

# What names a channel's Overall Level in `curves` -- selection.curve_pick's OVERALL_LEVEL_PICK,
# spelled here since this module imports no floor of Spectra.
CURVES_OVERALL_LEVEL = "overall_level"
# A `curves` value, for the description and for a refusal's next step.
CURVES_EXAMPLE = '{"B1:Z": [1, 4.7, "%s"]}' % CURVES_OVERALL_LEVEL
# Which curves of the sources evaluate and export take (selection.curve_pick): one rule for both.
CURVES_ARGUMENT: Dict[str, Any] = {
    "type": "object",
    "description": ("Picks channels: only those named, their spectra and spectrograms whole; "
                    "other channels are left out. Channel name -> its orders and \"%s\", e.g. %s: "
                    "only those order cuts and Overall Levels. What the sources lack is named in "
                    "warnings. A Channel name is sensor:direction without sign or file prefix ('Time "
                    "for B1:+Z' is B1:Z; no direction: bare name), as describe, evaluate and export "
                    "give it." % (CURVES_OVERALL_LEVEL, CURVES_EXAMPLE)),
}

# A rule over the Data Pool's columns: find_measurements searches by it and
# save_selection stores it, so both read it the same way.
WHERE_ARGUMENT: Dict[str, Any] = {
    "type": "object",
    "description": "Column key -> accepted values, e.g. {\"identity.data_pool_label\": [\"Gearbox\"]}.",
    "additionalProperties": {"type": "array", "items": {"type": "string"}},
}
RANGES_ARGUMENT: Dict[str, Any] = {
    "type": "object",
    "description": "Column key -> [low, high], e.g. {\"sampling_rate\": [1000, 5000]}.",
    "additionalProperties": {
        "type": "array", "minItems": 2, "maxItems": 2,
        "items": {"type": ["number", "string"]},
    },
}

# An Import template draft and the sample files it is checked on: describe dry-runs
# them and save_import_template saves them, so both read them the same way.
TEMPLATE_ARGUMENT: Dict[str, Any] = {
    "type": "object",
    "description": ("An Import template as JSON of format 2; its shape is in save_import_template's "
                    "description."),
}
SAMPLES_ARGUMENT: Dict[str, Any] = {
    "type": "array",
    "items": {"type": "string"},
    "description": "Absolute paths of the sample files (.xlsx, .csv, .txt) the template reads.",
}
