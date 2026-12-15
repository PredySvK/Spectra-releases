"""
The Agent tools as the Agent reads them, in the shape MCP puts on the wire
(mcp-tools §1.352, mcp-server §1.364): each tool's facts live in its own
`_<tool>_tool.py`; this module only puts them in the order tools/list shows.

Plain dicts, built from the standard library alone: tools/list answers from
here before any floor of Spectra is imported (§1.361 b.3).
"""

from typing import Any, Dict, List, Tuple

from ._change_dsp_parameters_tool import CHANGE_DSP_PARAMETERS_TOOL
from ._compute_tool import COMPUTE_TOOL
from ._delete_tool import DELETE_TOOL
from ._describe_tool import DESCRIBE_TOOL
from ._evaluate_tool import EVALUATE_TOOL
from ._export_tool import EXPORT_TOOL
from ._find_measurements_tool import FIND_MEASUREMENTS_TOOL
from ._job_tool import JOB_TOOL
from ._open_project_tool import OPEN_PROJECT_TOOL
from ._report_tool import REPORT_TOOL
from ._save_import_template_tool import SAVE_IMPORT_TEMPLATE_TOOL
from ._save_project_tool import SAVE_PROJECT_TOOL
from ._save_selection_tool import SAVE_SELECTION_TOOL
from ._tool_definition import ArgumentCombination, ToolActions, ToolDefinition
from ._update_data_pool_tool import UPDATE_DATA_POOL_TOOL

SERVER_NAME = "spectra"

# Shown by every Client somewhere else (Claude Code: system prompt; Codex: tool
# description; Cursor: server description), so it only states the order of
# calls; what a tool needs is in its own description (§1.364 b.6: <= 512 chars).
SERVER_INSTRUCTIONS = (
    "Spectra analyses NVH measurements (spectra, orders, spectrograms) stored in "
    "Spectra projects. Order of calls: open_project with the absolute path of a "
    ".nvhproject file; for an existing project then describe(what=\"project\") "
    "with the same path to learn its measurements, Test setups, metadata fields, "
    "Measurement selections and Result sets (a new one has none). Pass that path "
    "as `project` to every project tool. Each result's `next` says what to call "
    "next. For a Report (.pptx) of one run, call report."
)

# Every Agent tool, in the order tools/list shows them.
TOOL_DEFINITIONS: Tuple[ToolDefinition, ...] = (
    OPEN_PROJECT_TOOL,
    DESCRIBE_TOOL,
    FIND_MEASUREMENTS_TOOL,
    UPDATE_DATA_POOL_TOOL,
    SAVE_SELECTION_TOOL,
    DELETE_TOOL,
    COMPUTE_TOOL,
    CHANGE_DSP_PARAMETERS_TOOL,
    EVALUATE_TOOL,
    EXPORT_TOOL,
    REPORT_TOOL,
    JOB_TOOL,
    SAVE_IMPORT_TEMPLATE_TOOL,
    SAVE_PROJECT_TOOL,
)

# Which argument belongs to which action and which an action needs: never sent
# to the Agent, the schema stays flat (§1.352 b.9, §1.352 b.1). An argument not
# named here belongs to every action of its tool.
TOOL_ACTIONS: Dict[str, ToolActions] = {
    tool.name: tool.actions for tool in TOOL_DEFINITIONS if tool.actions is not None}

# Which argument goes with which, each tool's in its own order; never sent to
# the Agent, its descriptions say the same in their own words (§1.411).
TOOL_COMBINATIONS: Dict[str, Tuple[ArgumentCombination, ...]] = {
    tool.name: tool.combinations for tool in TOOL_DEFINITIONS if tool.combinations}


def build_tool_list() -> List[Dict[str, Any]]:
    """Every Agent tool, in the order tools/list shows them."""
    return [tool.build_wire() for tool in TOOL_DEFINITIONS]
