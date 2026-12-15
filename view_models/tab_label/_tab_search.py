"""Pure Python tab search filtering logic (#848)."""

from dataclasses import dataclass
from typing import Any, Iterable, List


@dataclass(frozen=True)
class TabSearchEntry:
    """One open graph tab as the tab-list search shows it; `tab` is its
    identity, never its position, which shifts when another tab closes (AS02)."""
    tab: Any
    title: str
    tooltip: str = ""
    is_active: bool = False


def filter_tab_entries(entries: Iterable[TabSearchEntry], query: str) -> List[TabSearchEntry]:
    """Filters tab entries matching `query` against title or tooltip (case-insensitive)."""
    q = query.strip().lower()
    if not q:
        return list(entries)
    return [
        entry for entry in entries
        if q in entry.title.lower() or q in entry.tooltip.lower()
    ]
