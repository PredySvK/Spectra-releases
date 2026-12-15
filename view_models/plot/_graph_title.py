"""
A graph's title from the items it holds (#1072, #1200).

No curve has a role of its own, so the title names every item held, in the
words the Tab label names them by (``resolve_tab_subject``): one channel, a
common channel or file "×N", or "Compare ×N" -- whichever curve came first.
A graph showing a spectrogram is named after the one shown instead, by its
Curve name: it is the picture under everything else (dock §1.378 b.8).
"""

from __future__ import annotations

from typing import Any, Sequence

from view_models.analysis_kinds import (
    ANALYSIS_ORDERS,
    ANALYSIS_OVERALL_LEVEL,
    ANALYSIS_SPECTROGRAM,
    ANALYSIS_SPECTRUM,
    ANALYSIS_TIME,
)
from view_models.tab_label import TabSource, resolve_tab_subject

# The word a graph's title opens with, by its analysis kind.
_TITLE_WORDS = {
    ANALYSIS_TIME: "Sensor Record",
    ANALYSIS_SPECTRUM: "Spectrum",
    ANALYSIS_ORDERS: "Order Tracking",
    ANALYSIS_OVERALL_LEVEL: "Overall Level",
    ANALYSIS_SPECTROGRAM: "Spectrogram",
}


def build_item_tab_source(item: Any) -> TabSource:
    """One Graph item -- a curve or a spectrogram -- as the source the Tab
    label and the graph's title count: its file and channel, and the result
    set it was read from."""
    meta = item.meta_ref or {}
    file_name = meta.get("file_name", "") or item.file_name
    channel_name = meta.get("channel_name", "") or item.channel_name
    return TabSource(file_name=file_name, channel_name=channel_name, result_set_id=item.result_set_id)


def resolve_graph_title(analysis_kind: str, items: Sequence[Any], shown_name: str = "") -> str:
    """The title of a graph of ``analysis_kind`` holding ``items``: its
    analysis kind's word and what it shows -- ``shown_name``, the Curve name
    of its Shown spectrogram, when it has one, else what its items are, every
    item held counted, hidden ones too."""
    word = _TITLE_WORDS.get(analysis_kind, "")
    subject = shown_name or resolve_tab_subject([build_item_tab_source(item) for item in items])
    return f"{word}: {subject}" if word and subject else word or subject
