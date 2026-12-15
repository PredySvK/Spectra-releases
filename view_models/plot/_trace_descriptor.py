"""
What a graph's curve is to the outside: the descriptor a drag and a saved tab
carry, the channel-drop payload that reads its channel again, and whether it
is the user's channel (dropped or opened on, Adopted too) or only a set's.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict

from core.channel_drop import build_drop_descriptor
from core.data_block import read_display_meta

from ._plot_model import Trace


def build_trace_descriptor(trace: Trace) -> Dict[str, Any]:
    """The drag/persistence descriptor of one curve: what the graph shows it
    as and where it came from -- the same for every curve, the first one too."""
    return {
        "label": f"[{trace.file_name}] {trace.channel_name}".strip(),
        "unit": trace.unit,
        "meta_ref": trace.meta_ref,
        "result_set_id": trace.result_set_id,
    }


def _build_channel_drop_descriptor(trace: Trace) -> Dict[str, Any]:
    """The channel-drop payload (a Data Pool drag's shape) that reads the
    channel behind ``trace`` again.

    The name is the channel's own, never the curve's display one: the drop
    finds the channel in the Data Pool by it, and the legend "[file] channel"
    would otherwise gain a second file prefix (#377).

    A curve only a result set holds names its measurement under ``source_path``
    (§1.98); the payload still needs it as the file to read.
    """
    meta = trace.meta_ref or {}
    if not meta.get("file_path"):
        meta = {**meta, "file_path": meta.get("source_path") or ""}
    block = trace.block
    source = getattr(block, "source", None)
    channel_name = getattr(source, "channel_name", "") or trace.channel_name
    return build_drop_descriptor(*read_display_meta(meta, channel_name))


def _is_user_channel(trace: Trace) -> bool:
    """Whether ``trace`` is the curve of a channel the user dropped or opened the
    graph on, an Adopted curve too: not only a set's, and it names a channel a
    drop can take again."""
    return not trace.is_set_only and bool((trace.meta_ref or {}).get("file_path"))


def _release_channel(trace: Trace) -> Trace:
    """The Adopted curve ``trace`` as a curve only its result set holds, its
    numbers and pen untouched. Its meta says ``source_path``, not ``file_path``,
    so the channel no longer counts as plotted and a re-drop is not refused."""
    meta = dict(trace.meta_ref or {})
    if "file_path" in meta:
        meta["source_path"] = meta.pop("file_path")
    return replace(trace, adopted=False, meta_ref=meta)
