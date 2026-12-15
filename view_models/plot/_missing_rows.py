"""What a graph shows of the channels and result sets it holds but cannot show
now: one grey legend row each, saying why (dock §1.413 b.4)."""

from __future__ import annotations

import ntpath
import posixpath
from dataclasses import dataclass
from typing import Any, Hashable, Iterable, List, Optional, Tuple

# The title of a graph none of whose channels or sets could be shown.
NOTHING_SHOWN_TITLE = "⚠ Nothing of this graph could be loaded — see the missing rows in the legend"
# Why a channel is missing when nobody said why (its file was refused before it was read).
DEFAULT_MISSING_REASON = "could not be loaded"
# Why a result set is missing: its read failed.
RESULT_SET_MISSING_REASON = "could not be read"


@dataclass(frozen=True)
class MissingRow:
    """One grey legend row: its ``label`` and what it names -- a channel of the
    Graph recipe (``channel_key``) or a result set (``result_set_id``)."""

    label: str
    channel_key: Optional[Hashable] = None
    result_set_id: Optional[str] = None


def _file_name(path: str) -> str:
    return posixpath.basename(ntpath.basename(path or ""))


def build_missing_rows(channels: Iterable[Any], result_sets: Iterable[Tuple[str, str]]) -> List[MissingRow]:
    """The grey rows of the missing ``channels`` (Graph recipe channels: ``key``,
    ``channel_name``, ``file_path``, ``missing``), in legend order, then of the
    missing ``result_sets`` (``(id, label)``)."""
    rows = []
    for channel in channels:
        where = _file_name(channel.file_path)
        name = f"{channel.channel_name} ({where})" if where else channel.channel_name
        reason = channel.missing or DEFAULT_MISSING_REASON
        rows.append(MissingRow(f"⚠ {name} — missing: {reason}", channel_key=channel.key))
    for ref_id, label in result_sets:
        rows.append(MissingRow(f"⚠ Result set '{label or ref_id}' — missing: {RESULT_SET_MISSING_REASON}",
                               result_set_id=ref_id))
    return rows
