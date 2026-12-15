"""describe: one part of the open project, or the user's DSP parameters and Import templates (mcp-tools §1.352)."""

from ._argument_schemas import PROJECT_ARGUMENT, SAMPLES_ARGUMENT, TEMPLATE_ARGUMENT
from ._page import PAGE_ARGUMENTS
from ._tool_definition import (COMBINATION_EXCLUDES, COMBINATION_REQUIRES, PROJECT_READS, ArgumentCombination,
                               ToolActions, ToolDefinition)

DESCRIBE = "describe"

# What describe can describe; each later kind joins this tuple.
DESCRIBE_PROJECT = "project"
DESCRIBE_MEASUREMENT = "measurement"
DESCRIBE_SELECTION = "selection"
DESCRIBE_RESULT_SET = "result_set"
DESCRIBE_FIELD = "field"
DESCRIBE_DSP_PARAMETERS = "dsp_parameters"
DESCRIBE_IMPORT_TEMPLATE = "import_template"
DESCRIBE_WHAT = (DESCRIBE_PROJECT, DESCRIBE_MEASUREMENT, DESCRIBE_SELECTION, DESCRIBE_RESULT_SET,
                 DESCRIBE_FIELD, DESCRIBE_DSP_PARAMETERS, DESCRIBE_IMPORT_TEMPLATE)
# What describe tells without a project: the user's, not a project's (mcp-project §1.356 b.1).
DESCRIBE_WITHOUT_PROJECT = (DESCRIBE_DSP_PARAMETERS, DESCRIBE_IMPORT_TEMPLATE)

_DESCRIBE_NAMED = (DESCRIBE_MEASUREMENT, DESCRIBE_SELECTION, DESCRIBE_RESULT_SET, DESCRIBE_FIELD)


DESCRIBE_TOOL = ToolDefinition(
    name=DESCRIBE,
    title="Describe",
    description=(
        "Describe part of the open Spectra project. what=\"project\": how many "
        "measurements it has, its Test setups, metadata fields, Measurement selections "
        "and Result sets, and its Missing measurements and Read problems. "
        "what=\"measurement\", name=<Source ID>: its channels, sampling rate, length, "
        "speed range and metadata. what=\"selection\", name=<Measurement selection>: "
        "its rule and how many measurements and channels a computation over it runs on. "
        "what=\"result_set\", name=<Result set>: its kind, measurements and parameters. "
        "what=\"field\", name=<column key>: every value of that column with how many "
        "measurements have it, page by page (page, page_size, total as in "
        "find_measurements); build find_measurements' `where` from these values. "
        "what=\"dsp_parameters\": the user's Current DSP parameters per kind -- what "
        "compute computes with -- and the Tacho cleaning; needs no project. "
        "what=\"import_template\" (needs no project; with `project` also its copies): "
        "without name the templates' names; name=<template>: its JSON, a pattern for a "
        "new one; `template` and `samples`: a dry run of save_import_template -- the "
        "same answer, nothing saved; name and `samples`: how that template reads them. "
        "Call open_project first; `project` must name the project you opened. "
        "what=\"measurement\" reads a file: still reading after 20 s, it answers with a "
        "`job_id` for job(action=\"wait\")."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "what": {
                "type": "string",
                "enum": list(DESCRIBE_WHAT),
                "description": "What to describe.",
            },
            "project": PROJECT_ARGUMENT,
            "name": {
                "type": "string",
                "description": ("Which one: a Source ID, a Measurement selection or "
                                "Result set name, a column key or an Import template. Not "
                                "for project."),
            },
            "template": TEMPLATE_ARGUMENT,
            "samples": SAMPLES_ARGUMENT,
            **PAGE_ARGUMENTS,
        },
        "required": ["what"],
        "additionalProperties": False,
    },
    annotations={
        "readOnlyHint": True,
        "openWorldHint": False,
    },
    # dsp_parameters and import_template need no project (mcp-project §1.356 b.1).
    project_access=PROJECT_READS,
    actions=ToolActions(
        argument="what",
        takes={
            "name": (*_DESCRIBE_NAMED, DESCRIBE_IMPORT_TEMPLATE),
            # Only an Import template reads a draft and its samples (§1.362 b.3).
            "template": (DESCRIBE_IMPORT_TEMPLATE,),
            "samples": (DESCRIBE_IMPORT_TEMPLATE,),
            **{key: (DESCRIBE_FIELD,) for key in PAGE_ARGUMENTS},
        },
        needs={"name": _DESCRIBE_NAMED},
    ),
    combinations=(
        ArgumentCombination(COMBINATION_EXCLUDES, ("name", "template"),
                            why="`name` reads a stored template, `template` a draft."),
        ArgumentCombination(COMBINATION_REQUIRES, ("template", "samples"),
                            why="A dry run reads the files the template reads."),
        ArgumentCombination(COMBINATION_REQUIRES, ("samples", "name", "template"),
                            why="`samples` are read by a template."),
    ),
)
