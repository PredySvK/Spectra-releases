# =====================================================================
# FILE: io_modules/result_cache/_filed_channel.py
# =====================================================================
"""
The one rule for which Filed name a result set stores a channel under, and how
a reader finds that channel again (#320, #1085, #1159).

One measurement file can hold Same-named channels (an ASC export with two
"Mic" columns). A shard keys its channel groups by name, so a batch files each
of them as the name plus its channel index ("Mic #0", "Mic #1") and neither
claims the bare name. A batch over just one of them has nothing to clash with
and files it bare ("Mic"). A reader therefore tries the indexed Filed name
first and the bare name second; the stored blocks' channel index decides
whether what it found really is that channel.

The batch that writes, the live Cache lookup and Load Result Sets all go
through here, so the three cannot drift apart again.
"""
from collections import Counter
from typing import Any, Collection, Dict, List, Mapping, Optional, Tuple

from core.filed_channel import FiledChannel

from io_modules.result_cache._block_io import StoredBlock


def build_filed_channel(name: str, index: Optional[int],
                        file_channels: Mapping[str, Mapping[str, Any]]) -> FiledChannel:
    """
    The FiledChannel for one channel, given every channel of its file as the
    project records them (SourceEntry.channels: label -> facts with "name").
    """
    same_named = list(_names(file_channels).values()).count(name) > 1
    return FiledChannel(name=name, index=index, same_named=same_named)


def build_filed_channels(file_channels: Mapping[str, Mapping[str, Any]]) -> Dict[str, FiledChannel]:
    """A FiledChannel for every channel of a file, keyed by its project label."""
    names = _names(file_channels)
    counts = Counter(names.values())
    return {
        label: FiledChannel(name=names[label], index=(facts or {}).get("index"),
                            same_named=counts[names[label]] > 1)
        for label, facts in file_channels.items()
    }


def _names(file_channels: Mapping[str, Mapping[str, Any]]) -> Dict[str, str]:
    return {label: (facts or {}).get("name") or label for label, facts in file_channels.items()}


def read_filed_blocks(reader, source_id: str, present: Collection[str],
                      channel: FiledChannel,
                      with_values: bool = True) -> Optional[Tuple[str, List[StoredBlock]]]:
    """
    (Filed name, blocks) of the first of the channel's Filed names the shard
    holds (`present`) whose blocks belong to this channel, or None. The
    blocks are headers only with `with_values=False`.

    Raises KeyError when the manifest lists a name the shard no longer holds.
    """
    for name in channel.filed_names:
        if name not in present:
            continue
        blocks = reader.read_blocks(source_id, name, with_values)
        if _blocks_belong_to(blocks, channel, bare=name == channel.name):
            return name, blocks
    return None


def _blocks_belong_to(blocks: List[StoredBlock], channel: FiledChannel, bare: bool) -> bool:
    """
    Whether stored blocks came from this channel of the file.

    A known, different channel index is proof they came from another channel.
    An unknown one (-1, or a set written before blocks recorded it) is not held
    against them -- except under the bare name of a channel with a same-named
    sibling, where nothing else could tell the two apart.
    """
    if channel.index is None:
        return True
    for block in blocks:
        stored = (block.meta.get("source") or {}).get("channel_index", -1)
        if stored is None or stored < 0:
            if bare and channel.same_named:
                return False
            continue
        if stored != channel.index:
            return False
    return True
