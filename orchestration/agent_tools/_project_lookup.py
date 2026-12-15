"""
One lookup of the open project's thing by name (#1278): a Measurement
selection, a Result set, a measurement by its Source ID. Each answers the
thing, or raises the one not_found every tool gives for it -- the same
message, the likely names first in `valid` (`rank_likely_names`) -- whose
next step only names the tool to call again.
"""

import difflib
from typing import Any, List, Sequence

from core.measurement_selection import MeasurementSelection
from view_models.agent_tools import FIND_MEASUREMENTS, NOT_FOUND, build_tool_error

from ._agent_host import AgentHost
from ._tool_call import ToolError


def resolve_selection(host: AgentHost, written: str, name: str, tool: str) -> MeasurementSelection:
    """The open project's saved Measurement selection `name`, or the not_found naming the likely ones."""
    selection = host.session.find_selection(name)
    if selection is None:
        raise _not_found(written, f"The project has no Measurement selection '{name}'.", name,
                         [item.name for item in host.session.selections()],
                         f"Call {tool} again with one of the valid names.")
    return selection


def resolve_result_set(host: AgentHost, written: str, name: str, tool: str) -> Any:
    """The open project's Result set (its `ResultSetRef`) named `name`, or the not_found naming the likely ones."""
    result_sets = host.session.project.result_sets
    found = next((ref for ref in result_sets if ref.label == name), None)
    if found is None:
        raise _not_found(written, f"The project has no Result set '{name}'.", name,
                         [ref.label for ref in result_sets],
                         f"Call {tool} again with one of the valid names.")
    return found


def resolve_source(host: AgentHost, written: str, source_id: str, tool: str) -> Any:
    """The open project's measurement (its `SourceEntry`) with the Source ID `source_id`, or the not_found."""
    entry = host.session.project.source_by_id(source_id)
    if entry is None:
        raise _not_found(written, f"The project has no measurement with the Source ID '{source_id}'.",
                         source_id, [item.id for item in host.session.project.sources],
                         f"Call {tool} again with one of the valid Source IDs; "
                         f"{FIND_MEASUREMENTS} lists them all.")
    return entry


def rank_likely_names(wanted: str, names: Sequence[str]) -> List[str]:
    """
    `names` with those that share text with `wanted` first, then the closest
    spelt (a typo: "Motr" -> "Motor"): `valid` names only the first
    MAX_VALID_VALUES, so in a long list the likely ones must lead.
    """
    needle = wanted.casefold()

    def likeness(name: str):
        folded = name.casefold()
        shares = needle in folded or folded in needle
        return (not shares, -difflib.SequenceMatcher(None, needle, folded).ratio(), folded)

    return sorted(names, key=likeness)


def _not_found(written: str, message: str, wanted: str, names: Sequence[str], next_step: str) -> ToolError:
    return ToolError(build_tool_error(NOT_FOUND, message, project=written,
                                      valid=rank_likely_names(wanted, names), next_step=next_step))
