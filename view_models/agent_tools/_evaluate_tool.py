"""evaluate: numbers out of curves, as the Evaluation card reads them (mcp-tools §1.353 b.4, b.5, b.7)."""

from ._argument_schemas import CURVES_ARGUMENT, DSP_SOURCES, PROJECT_ARGUMENT
from ._page import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, PAGE_ARGUMENTS
from ._save_selection_tool import SAVE_SELECTION
from ._tool_definition import (COMBINATION_AT_LEAST_ONE, COMBINATION_EXCLUDES, COMBINATION_REQUIRES,
                               PROJECT_READS, ArgumentCombination, ToolDefinition)

EVALUATE = "evaluate"

# What evaluate runs: the Evaluations' keys (signal_processing.evaluation.EVALUATIONS).
EVALUATION_MAX = "max"
EVALUATION_TOPN_MAXIMA = "topn_maxima"
EVALUATION_TYPED_ORDERS = "typed_orders"
EVALUATION_DOMINANT_ORDERS = "dominant_orders"
EVALUATION_NAMES = (EVALUATION_MAX, EVALUATION_TOPN_MAXIMA, EVALUATION_TYPED_ORDERS, EVALUATION_DOMINANT_ORDERS)
# The Evaluation card's Format and Amplitude switches (core.dsp_configs).
SPECTRUM_FORMATS = ("linear", "power", "psd")
AMPLITUDE_MODES = ("rms", "peak")


EVALUATE_TOOL = ToolDefinition(
    name=EVALUATE,
    title="Evaluate",
    description=(
        "Read numbers out of curves as the user's Evaluation card does: "
        "the only tool that gives curve values. Sources: `result_sets` (Result set names) "
        "and `measurements` (Source IDs, for their Imported results), at least one. "
        "evaluation=\"max\": the largest value of each curve; \"topn_maxima\": its N "
        "largest local maxima; \"typed_orders\": the level of the orders you name along a "
        "spectrogram over rpm; \"dominant_orders\": the strongest orders of a "
        "spectrogram. `selection` instead (a saved Measurement selection): "
        "dominant_orders of each channel over all its measurements -- each order's highest "
        "level in any of them, with the level, rpm and measurement holding it; Spectra "
        "computes rpm-tracked spectrograms only to search and writes nothing, and the "
        "answer stays channels x n rows however many measurements; `curves` picks its channels, "
        "each []. Rows per measurement (to compare runs): compute kind \"spectrogram\" with "
        "dsp=\"defaults\" once and evaluate its Result set. Max and Top-N maxima read curves (spectrum, order_cut, "
        "overall_level), the order Evaluations read spectrograms. Without `evaluation` "
        "every Evaluation that fits the curves runs with default parameters, except "
        "typed_orders, which needs `orders`. `parameters` (one Evaluation only): "
        "topn_maxima n, min_distance (x units, 0 = auto), min_prominence_db; typed_orders orders "
        "(list), order_width; dominant_orders n, order_min, order_max, "
        "min_order_distance, min_prominence_db, order_width, order_resolution. Values "
        "in the user's units and Display prefix, rounded as the card shows them, "
        "`amplitude` rms or peak, a spectrum's `format` linear, power or psd (default "
        "linear, rms); never dB. Rows keep the card's order, one Evaluation "
        "after another, named by `columns`; a column with one value on the page is in `same`. Pages: "
        f"page_size up to {MAX_PAGE_SIZE} (default {DEFAULT_PAGE_SIZE}); send back the `total` "
        "you got. Still reading "
        "after 20 s, it answers with a `job_id`: get its result with job(action=\"wait\")."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project": PROJECT_ARGUMENT,
            "result_sets": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Names of the Result sets to evaluate.",
            },
            "measurements": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Source IDs of measurements whose Imported results to evaluate.",
            },
            "selection": {
                "type": "string",
                "description": ("Name of a saved Measurement selection: dominant_orders per channel "
                                "over its measurements, without other sources."),
            },
            "dsp": {
                "type": "string",
                "enum": list(DSP_SOURCES),
                "description": "With `selection`: DSP Defaults (default) or Current DSP parameters.",
            },
            "curves": CURVES_ARGUMENT,
            "evaluation": {
                "type": "string",
                "enum": list(EVALUATION_NAMES),
                "description": "Which Evaluation; without it every one that fits runs.",
            },
            "parameters": {
                "type": "object",
                "description": ("Parameter name -> value for `evaluation`, e.g. "
                                "{\"n\": 5} or {\"orders\": [2, 4]}; the rest keep their defaults."),
            },
            "format": {
                "type": "string",
                "enum": list(SPECTRUM_FORMATS),
                "description": "How a spectrum's values are shown (default linear).",
            },
            "amplitude": {
                "type": "string",
                "enum": list(AMPLITUDE_MODES),
                "description": "RMS or Peak values (default rms).",
            },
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
    combinations=(
        ArgumentCombination(COMBINATION_EXCLUDES, ("selection", "result_sets", "measurements"),
                            why="A Measurement selection is evaluated without other sources; pick its "
                                "channels with `curves`, its measurements with "
                                f"{SAVE_SELECTION}."),
        ArgumentCombination(COMBINATION_REQUIRES, ("dsp", "selection"),
                            why="`dsp` chooses how a Measurement selection's spectrograms are computed; "
                                "Result sets and Imported results are computed already."),
        ArgumentCombination(COMBINATION_REQUIRES, ("parameters", "evaluation"),
                            why="`parameters` belong to one Evaluation."),
        ArgumentCombination(COMBINATION_AT_LEAST_ONE, ("result_sets", "measurements", "selection"),
                            why="They are what to evaluate."),
    ),
)
