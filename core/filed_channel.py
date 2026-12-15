"""
The Filed name rule and the shape of a channel a reader goes looking for in a
result set's shard (#320, #1085, #1159).

One measurement file can hold Same-named channels (an ASC export with two
"Mic" columns). A shard keys its channel groups by name, so a batch files each
of them as the name plus its channel index ("Mic #0", "Mic #1") and neither
claims the bare name. A batch over just one of them has nothing to clash with
and files it bare ("Mic").

Pure data, no I/O: how a shard is searched for the channel is
io_modules.result_cache (_filed_channel.py).
"""
from dataclasses import dataclass
from typing import AbstractSet, Optional, Tuple


def filed_name(name: str, index: int, clashing: AbstractSet[str]) -> str:
    """
    The name a shard files one channel under: its own name, or the name plus
    its channel index when another channel written with it shares the name
    (`clashing`). Neither twin claims the bare name, so a lookup by that name
    misses rather than guessing which one it meant (#320).
    """
    return f"{name} #{index}" if name in clashing else name


@dataclass(frozen=True)
class FiledChannel:
    """
    One channel of a measurement, as a reader goes looking for it in a shard:
    its name, its index within the file (None when unknown) and whether the
    file holds another channel of the same name.
    """
    name: str
    index: Optional[int] = None
    same_named: bool = False

    @property
    def filed_names(self) -> Tuple[str, ...]:
        """The Filed names this channel may be stored under, best first."""
        if self.same_named and self.index is not None:
            return filed_name(self.name, self.index, {self.name}), self.name
        return (self.name,)
