"""The order a tab is opened in: its channels first, then its result sets."""

from __future__ import annotations

from typing import Callable, Collection, Dict, Iterable, Sequence, Tuple


class TabOpening:
    """
    Tabs being opened -- a new tab filled, a reopened one restored: the
    channels are dropped first and its result sets are read once the drop
    has settled, so the channels stand first in the legend (dock §1.327 b.4,
    #1062). A tab is finished once nothing is left to read.

    ``load_result_sets(dock_id, ids)`` reads the sets onto the tab and says
    whether a read is still running (its settle comes back here);
    ``finish(dock_id)`` ends the opening -- the tab stays or closes. Both run
    synchronously on the caller's thread; the reads themselves run in the
    background as every result-set read does.
    """

    def __init__(self, load_result_sets: Callable[[str, Tuple[str, ...]], bool],
                 finish: Callable[[str], None]) -> None:
        self._load_result_sets = load_result_sets
        self._finish = finish
        # dock id -> the result sets waiting for its channels; () once read.
        self._waiting: Dict[str, Tuple[str, ...]] = {}

    def begin(self, dock_id: str, result_set_ids: Iterable[str]) -> None:
        """The tab ``dock_id`` is being opened: its channels are dropped now,
        ``result_set_ids`` wait for them."""
        self._waiting[dock_id] = tuple(result_set_ids)

    def waiting_result_sets(self, dock_id: str) -> Tuple[str, ...]:
        """The result sets of ``dock_id`` that wait for its channels to settle."""
        return self._waiting.get(dock_id, ())

    def apply_channels_settled(self, dock_id: str, held: Sequence[str], accounted: Collection[str]) -> None:
        """The tab ``dock_id`` has settled -- its drop, or a read of its sets.
        The waiting sets its Graph recipe still holds (``held``) and that are
        neither loaded nor being read (``accounted``) are read now; once
        nothing is left to read, the tab is finished. A tab not being opened
        is left alone."""
        if dock_id not in self._waiting:
            return
        ids = tuple(ref_id for ref_id in self._waiting.pop(dock_id)
                    if ref_id in held and ref_id not in accounted)
        if ids:
            self._waiting[dock_id] = ()    # read now: nothing left to read
            still_reading = self._load_result_sets(dock_id, ids)
            if dock_id not in self._waiting or still_reading:
                return    # settled inside already, or its read settles the tab again
            del self._waiting[dock_id]
        self._finish(dock_id)

    def forget(self, dock_id: str) -> None:
        """The tab ``dock_id`` closed: its opening ends with nothing read."""
        self._waiting.pop(dock_id, None)
