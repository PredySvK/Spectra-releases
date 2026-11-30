"""
view_models.tab_label -- short Tab labels and tooltips for graph tabs.

Architecture:
- View-model floor (Floor 3): Pure Python, Qt-free logic for resolving graph tab labels
  and tooltips from an analysis kind, sources and optional custom labels.
- Deduplication: file + channel pairs counted once, result-set curves counted once.
- Tab width: capped at ~25 characters with ellipsis (…).
- resolve_tab_subject: what the sources are, unshortened -- the words a graph's
  title names its curves by too (#1072).
"""

from ._tab_label import (
    MAX_TAB_LABEL_LENGTH,
    TabLabel,
    TabSource,
    build_tab_label,
    build_tab_source,
    resolve_tab_subject,
)
from ._tab_search import (
    TabSearchEntry,
    filter_tab_entries,
)

__all__ = [
    "MAX_TAB_LABEL_LENGTH",
    "TabLabel",
    "TabSource",
    "build_tab_label",
    "build_tab_source",
    "resolve_tab_subject",
    "TabSearchEntry",
    "filter_tab_entries",
]
