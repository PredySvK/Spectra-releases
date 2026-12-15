"""What a live view and a batch need around the result-set cache: its finder,
what to ask it, how a hit's blocks are read, and its log line.

Also the subject every "where did this curve come from" line starts with."""
import dataclasses
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.block_kinds import KIND_ORDER_CUT, PARAM_ORDER
from core.data_block import SourceRef
from core.item_location import ItemLocation
from io_modules.item_location import read_item


def build_curve_subject(analysis_name: str, channel_name: str) -> str:
    """The subject of a log line about one channel's curve, "Spectrum for
    B1 Out:+Z" -- what the cache, Tab cache and restore-recipe lines name."""
    return f"{analysis_name} for {channel_name}"


def resolve_cache_finder(session, enabled=True):
    """
    The worker-thread result-set lookup (`ProjectSession.cache_finder`) of
    `session`, or None when the cache is off (`enabled` False) or there is no
    session. `enabled` is the verdict the caller holds -- the applied
    `use_result_cache_lookup` setting, or the one a drop took for its batch.
    """
    if not enabled:
        return None
    finder = getattr(session, "cache_finder", None)
    return finder() if finder is not None else None


def build_wanted_block_params(kind: str, orders: Sequence[Any]) -> Optional[List[Dict[str, Any]]]:
    """
    The blocks a lookup of `kind` must find: an order cut asks for each of its
    `orders`, so a wider set covers a narrower request and a set missing one
    is a miss of the whole channel (results §1.21.6); any other kind, None.
    """
    if kind != KIND_ORDER_CUT:
        return None
    return [{PARAM_ORDER: float(order)} for order in orders]


def read_cached_blocks(cached, source: Optional[SourceRef], *, with_values: bool = True
                       ) -> Tuple[ItemLocation, list]:
    """
    A hit's location with its origin rewritten to `source` -- where the
    measurement sits now, as a fresh read stamps it (results §1.379) -- and
    its requested blocks, in the requested order, read through the one read
    of an item. Raises KeyError when the channel is gone from its shard.
    """
    location = dataclasses.replace(cached.location, source=source)
    item = read_item(location, with_values=with_values)
    if item is None:
        raise KeyError("the hit's channel is gone from its shard")
    return location, [item.blocks[position] for position in cached.positions]


def build_cache_hit_line(subject: str, result_set_label: str, *, what: str = "FFT settings") -> str:
    """The line for a result that came from a saved result set; `subject` is the whole phrase."""
    return (f"PROJECT: {subject} loaded from result set "
            f"'{result_set_label}' -- {what} unchanged, no recompute needed.")
