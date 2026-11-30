"""
A graph's title from the curves it holds (#1072).

No curve has a role of its own, so the title names every curve held, in the
words the Tab label names them by (``resolve_tab_subject``): one channel, a
common channel or file "×N", or "Compare ×N" -- whichever curve came first.
"""

from __future__ import annotations

from view_models.analysis_kinds import (
    ANALYSIS_ORDERS,
    ANALYSIS_OVERALL_LEVEL,
    ANALYSIS_SPECTRUM,
    ANALYSIS_TIME,
)
from view_models.tab_label import TabSource, resolve_tab_subject

from ._plot_model import PlotModel, Trace

# The word a graph's title opens with, by its analysis kind.
_TITLE_WORDS = {
    ANALYSIS_TIME: "Sensor Record",
    ANALYSIS_SPECTRUM: "Spectrum",
    ANALYSIS_ORDERS: "Order Tracking",
    ANALYSIS_OVERALL_LEVEL: "Overall Level",
}


def build_curve_tab_source(trace: Trace) -> TabSource:
    """One curve as the source the Tab label and the graph's title count:
    its file and channel, and the result set it was read from."""
    meta = trace.meta_ref or {}
    file_name = meta.get("file_name", "") or trace.file_name
    channel_name = meta.get("channel_name", "") or trace.channel_name
    return TabSource(file_name=file_name, channel_name=channel_name, result_set_id=trace.result_set_id)


def resolve_graph_title(model: PlotModel) -> str:
    """The title of the graph ``model`` holds: its analysis kind's word and what
    its curves are, every curve held counted, hidden ones too."""
    word = _TITLE_WORDS.get(model.analysis_kind, "")
    subject = resolve_tab_subject([build_curve_tab_source(trace) for trace in model.traces])
    return f"{word}: {subject}" if word and subject else word or subject
