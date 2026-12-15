"""
The one lifecycle of the result sets a single graph holds (dock §1.378 b.8).

``GraphResultSets`` keeps which result sets were loaded onto a graph and which
are still being read, and owns every step a result set takes there: requested
(a read was queued), landed (its items arrived), abandoned (the read failed or
was cancelled) and unloaded (the user unticked or deleted it). Load Result Sets,
the Result Pool, deleting a result set, saving and restoring a tab and filling
a new tab all go through it.

Its Graph content builds it and hands it out as ``content.result_sets``: the
ids are its own, what a landed or unloaded set does to the items is the
content's. It holds the content weakly, so it is good only while its graph is.
A landed set's curves are drawn by the caller, its spectrograms held by the
content (``hold_set_spectrograms``); both are adopted the same way. A Shown
spectrogram only a set holds is saved with the tab here (``shown_set_spectrogram``),
not with a channel, and shown again once its set lands after a reopen.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import weakref
from typing import (TYPE_CHECKING, Any, Callable, ContextManager, Dict, FrozenSet, Iterable, List, Mapping,
                    Optional, Sequence, Tuple)

from core.item_location import ResultSetShard

from ._spectrogram import Spectrogram

if TYPE_CHECKING:
    from ._graph_content import GraphContent

# (stored items, held items) -> ((held, the stored item it is the same as) pairs,
# the stored items still to hold): the one adoption match, for curves and
# spectrograms alike (view_models.trace_filter.resolve_stored_curves_already_held).
SplitHeld = Callable[[List[Any], List[Any]], Tuple[List[Tuple[Any, Any]], List[Any]]]


def build_set_spectrogram_record(spectrogram: Spectrogram) -> Optional[Dict[str, Any]]:
    """What a tab saves of ``spectrogram``, one only a result set holds, to
    find it again among its set's: the set, and the measurement and channel
    of its shard. None for any other spectrogram -- a channel the user
    dropped is saved as that channel."""
    location = spectrogram.location
    if not spectrogram.is_set_only or not isinstance(location, ResultSetShard):
        return None
    return {"result_set_id": spectrogram.result_set_id, "source_id": location.source_id,
            "channel_name": location.channel.name, "channel_index": location.channel.index}


@dataclass(frozen=True)
class ResultSetLanding:
    """What a landed result-set read leaves to draw: ``to_draw`` curves, and
    how many held live curves the set ``adopted`` instead (#116)."""

    to_draw: List[Any]
    adopted: int


class GraphResultSets:
    """Which result sets one graph holds or is reading, and every step of theirs."""

    def __init__(self, content: "GraphContent") -> None:
        # Held weakly: the content holds this lifecycle, so a strong reference
        # back would keep a closed graph's arrays alive until a gc pass (§1.91).
        self._content: "GraphContent" = weakref.proxy(content)
        self._loaded_ids: FrozenSet[str] = frozenset()
        # Result sets queued for a read -> the request reading them (opaque:
        # whatever the caller tells one read from another by), so a read
        # that lands after a newer request of the same set lands nothing (AS09).
        self._pending: Dict[str, Any] = {}
        # The set-only Shown spectrogram a reopened tab was saved with, until its
        # set lands or the user picks another.
        self._saved_shown: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------------ reads

    @property
    def loaded_ids(self) -> FrozenSet[str]:
        return self._loaded_ids

    @property
    def pending_ids(self) -> FrozenSet[str]:
        """Result sets whose read has been queued but has not landed yet."""
        return frozenset(self._pending)

    @property
    def loaded_or_pending_ids(self) -> FrozenSet[str]:
        """Loaded ids plus ones still queued -- what a second tick, or the
        Result Pool checkbox, must treat as already accounted for."""
        return self._loaded_ids | self.pending_ids

    @property
    def holds_any(self) -> bool:
        """Whether a result set is loaded onto this graph or queued for it.
        Ends with the last one unloaded or abandoned (#689)."""
        return bool(self._loaded_ids or self._pending)

    @property
    def shown_set_spectrogram(self) -> Optional[Dict[str, Any]]:
        """What the tab saves of its Shown spectrogram when only a result set
        holds it (``build_set_spectrogram_record``): the one shown, or -- while
        a reopened tab's set has not landed yet -- the one it was saved with."""
        if self._saved_shown is not None:
            return dict(self._saved_shown)
        shown = self._content.shown_spectrogram
        return build_set_spectrogram_record(shown) if shown is not None else None

    # -------------------------------------------------------------- the steps

    def show_when_landed(self, record: Mapping[str, Any]) -> None:
        """A reopened tab was saved showing the spectrogram ``record`` names
        (``shown_set_spectrogram``): once its set lands, that one is shown --
        unless the user picked another meanwhile (``forget_saved_shown``)."""
        self._saved_shown = dict(record)

    def forget_saved_shown(self) -> None:
        """The user picked a Shown spectrogram: the one the tab was saved with
        is no longer to be shown when its set lands."""
        self._saved_shown = None

    def request(self, ids: Iterable[str], by: Any = None) -> None:
        """A read of ``ids`` has been queued by the request ``by``: they count
        as accounted for (``loaded_or_pending_ids``) until ``land`` or
        ``abandon`` -- so a second tick while the first is still queued submits
        nothing new, and an untick before it lands can still cancel it (ADR
        §1.194). A newer request of a set takes it over from an older one."""
        for ref_id in ids:
            self._pending[ref_id] = by

    def land(self, ref_id: str, curves: List[Any], split_held: SplitHeld,
             spectrograms: Sequence[Spectrogram] = (), by: Any = None) -> Optional[ResultSetLanding]:
        """The read of ``ref_id`` by the request ``by`` delivered ``curves`` and
        ``spectrograms``. None when that request no longer holds it pending
        (unticked, or unloaded, before it landed, or requested anew since:
        the user's later decision wins, AS09). Otherwise the set is stamped loaded and
        no longer pending, a held live item it also carries joins it (#116,
        ``split_held``), the content holds its other spectrograms -- the Shown
        one stays (dock §1.378 b.5) -- and the caller draws ``to_draw``.

        Stamped *before* returning, hence before any curve is drawn: a draw
        repaints the Result Pool checkbox synchronously, and it must already
        read the set as loaded or the tick flips back off."""
        if ref_id not in self._pending or self._pending[ref_id] is not by:
            return None
        self._loaded_ids = self._loaded_ids | {ref_id}
        del self._pending[ref_id]
        model = self._content.model
        held = model.traces if model is not None else []
        already_shown, to_draw = [], list(curves)
        if any(not trace.result_set_id for trace in held):
            already_shown, to_draw = split_held(to_draw, held)
        to_hold = [spectrogram if spectrogram.result_set_id else replace(spectrogram, result_set_id=ref_id)
                   for spectrogram in spectrograms]
        live = [spectrogram for spectrogram in self._content.spectrograms if not spectrogram.result_set_id]
        if to_hold and live:
            adopted, to_hold = split_held(to_hold, live)
            already_shown = [*already_shown, *adopted]
        self._content.adopt_into_result_set(already_shown, ref_id)
        self._content.hold_set_spectrograms(to_hold)
        self._show_saved(ref_id, to_hold)
        return ResultSetLanding(to_draw=list(to_draw), adopted=len(already_shown))

    def abandon(self, ids: Iterable[str], by: Any = None) -> None:
        """The request ``by``'s queued reads of ``ids`` failed or were
        cancelled; a set a newer request holds stays pending."""
        ids = frozenset(ref_id for ref_id in ids
                        if ref_id in self._pending and self._pending[ref_id] is by)
        for ref_id in ids:
            del self._pending[ref_id]
        self._forget_saved_of(ids)

    def unload(self, ref_ids: Iterable[str]) -> bool:
        """Forget ``ref_ids``, loaded and queued -- a read still queued lands to
        nothing -- and drop every item only they hold
        (``GraphContent.drop_result_set_items``). True when that leaves the graph
        without a curve and without a spectrogram: the caller empties the canvas."""
        ids = frozenset(ref_ids)
        self._loaded_ids = self._loaded_ids - ids
        for ref_id in ids:
            self._pending.pop(ref_id, None)
        self._forget_saved_of(ids)
        return self._content.drop_result_set_items(ids)

    def coalesce_changes(self) -> ContextManager[None]:
        """One landed set, and the curves drawn for it, as one change (#440)."""
        return self._content.coalesce_changes()

    def _show_saved(self, ref_id: str, held: Sequence[Spectrogram]) -> None:
        """The set ``ref_id`` landed: the spectrogram the reopened tab was saved
        showing is shown, when the set still holds it."""
        saved = self._saved_shown
        if saved is None or saved.get("result_set_id") != ref_id:
            return
        match = next((spectrogram for spectrogram in held
                      if build_set_spectrogram_record(spectrogram) == saved), None)
        if match is not None:
            self._content.show_spectrogram(match)
        self._saved_shown = None

    def _forget_saved_of(self, ids: FrozenSet[str]) -> None:
        """The sets ``ids`` left or failed: a saved Shown spectrogram of theirs will never land."""
        if self._saved_shown is not None and self._saved_shown.get("result_set_id") in ids:
            self._saved_shown = None
