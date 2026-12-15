"""
Open-tabs orchestration: a graph's channels between a live dock and a saved tab.

`build_channel_trace_specs` turns the channels a `GraphRecipe` holds into the
`TraceSpec`s a saved `TabSpec` carries, in legend order, each with its recipe,
Tab cache file and its curves' pens (#1062); `build_channel_drop_descriptor`
turns a saved channel back into the drop descriptor that reopens it;
`build_returned_channel_drops` gives the drops that compute a tab's missing
channels again once their file came back (dock §1.413 b.4).

`build_tab_spec` turns a tab's Graph recipe and settings into the `TabSpec` a
Save writes (dock §1.413).

`TabOpening` holds the order a tab is opened in: its channels first, then
its result sets once the drop has settled (dock §1.327 b.4).

`MissingResultSetCheck` brings back, by themselves, the result sets the open
tabs miss once their files are on disk again (dock §1.413 b.4).

What does not belong here: parsing and resolving saved tabs (`session.open_tabs`),
landing a reopened channel at its place (`view_models.plot.GraphContent.placing`),
and building docks or dispatching the drop (`gui/`).
"""

from orchestration.open_tabs._channel_identity import (
    build_channel_drop_descriptor, build_channel_trace_specs, build_returned_channel_drops,
)
from orchestration.open_tabs._missing_result_set_check import MissingResultSetCheck
from orchestration.open_tabs._tab_opening import TabOpening
from orchestration.open_tabs._tab_snapshot import build_tab_spec

__all__ = [
    "MissingResultSetCheck",
    "TabOpening",
    "build_channel_drop_descriptor",
    "build_channel_trace_specs",
    "build_returned_channel_drops",
    "build_tab_spec",
]
