"""
Measurement selection -- how a Selection's count is shown, without Qt.

``describe_counts(resolution)`` is the "N measurement(s) / M channel(s)" line
the Selection editor and the Explorer's Selections tab share; ``None`` (a count
still running) reads "Counting…". A count the user cancelled reads
``NOT_COUNTED`` in the tab and ``COUNT_CANCELLED`` in the editor (#1097).
"""

from ._count_line import COUNT_CANCELLED, NOT_COUNTED, describe_counts

__all__ = [
    "COUNT_CANCELLED",
    "NOT_COUNTED",
    "describe_counts",
]
