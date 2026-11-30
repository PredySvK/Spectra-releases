"""
Open-tabs orchestration: a graph's channels between a live dock and a saved tab.

`build_channel_trace_specs` turns the channels a `GraphCurves` holds into the
`TraceSpec`s a saved `TabSpec` carries, in legend order, each with its recipe,
Tab cache file and its curves' pens (#1062); `build_channel_drop_descriptor`
turns a saved channel back into the drop descriptor that reopens it.

`build_tab_spec` turns a dock's captured data into the `TabSpec` a Save writes
(a reopened tab still landing included).

What does not belong here: parsing and resolving saved tabs (`session.open_tabs`),
landing a reopened channel at its place (`view_models.plot.GraphCurves.placing`),
and building docks or dispatching the drop (`gui/`).
"""

from orchestration.open_tabs._channel_identity import build_channel_drop_descriptor, build_channel_trace_specs
from orchestration.open_tabs._tab_snapshot import build_tab_spec

__all__ = [
    "build_channel_drop_descriptor",
    "build_channel_trace_specs",
    "build_tab_spec",
]
