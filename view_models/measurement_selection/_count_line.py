"""The count line a Selection is shown with."""
from typing import Optional

from selection.measurement_selection import SelectionResolution


# What the Selections tab shows of a count the user cancelled.
NOT_COUNTED = "not counted"
# What the Selection editor shows of a count the user cancelled; the next
# change of a check counts again.
COUNT_CANCELLED = "Count cancelled"


def describe_counts(resolution: Optional[SelectionResolution]) -> str:
    """The "N measurements / M channels" line the editor and the tab share."""
    if resolution is None:
        return "Counting…"
    return (f"{resolution.measurement_count} measurement(s) / "
            f"{resolution.channel_count} channel(s)")
