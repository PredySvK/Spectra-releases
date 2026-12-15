"""Pending drop record of one dock (Qt-free)."""

from collections import Counter
from typing import Any, Dict, Iterable, Set

from orchestration.channel_drop._drop_plan import is_recompute
from orchestration.channel_drop._routing import drop_key, drop_keys


class PendingDrops:
    """Channels a dock accepted from a drop but has not drawn yet.

    Claimed when a batch is accepted, released when its curves land or its job
    fails. Batches add to each other and release independently (#286); a
    channel two batches claim stays pending until both released it.

    A recompute (``is_recompute``) is a compute of a channel the graph held,
    so it holds back no new drop of the channel: once the graph no longer
    holds it, a drop of it is new (#1068). Its claim shows in
    ``recomputing()``, not in ``keys()``.
    """

    def __init__(self) -> None:
        self._claims: Counter = Counter()
        self._recomputes: Counter = Counter()

    def claim(self, descriptors: Iterable[Dict[str, Any]]) -> None:
        for desc in descriptors:
            counter, keys = self._claim_of(desc)
            counter.update(keys)

    def release(self, descriptors: Iterable[Dict[str, Any]]) -> None:
        for desc in descriptors:
            counter, keys = self._claim_of(desc)
            counter.subtract(keys)
        self._claims = +self._claims
        self._recomputes = +self._recomputes

    def _claim_of(self, desc: Dict[str, Any]) -> tuple[Counter, Set[tuple]]:
        """Where ``desc`` is claimed and under which keys."""
        if is_recompute(desc):
            return self._recomputes, {drop_key(desc)}
        return self._claims, drop_keys(desc)

    def keys(self) -> Set[tuple]:
        """Every pending key a new drop of the same channel is a duplicate of."""
        return set(self._claims)

    def recomputing(self) -> Set[tuple]:
        """The ``drop_key`` of every channel a recompute is in flight for."""
        return set(self._recomputes)

    def computing_channels(self) -> Set[tuple]:
        """The ``drop_key`` of every channel any claim -- a new drop, a
        companion's orders or a recompute -- still computes."""
        return {key[:2] for key in self._claims} | set(self._recomputes)
