"""
Reads one Item location at a chosen depth and rewrites its origin (results §1.379).

The origin rewrite lives here and nowhere else: the stored SourceRef names
the measurement file where it was when the item was written, the location's
`source` where it sits now -- the Project folder may have moved since
(S14-1, S35-2). A location without a current source keeps the stored one.
"""
import dataclasses
from dataclasses import dataclass
from typing import Dict, Optional, Sequence, Tuple, Union

from core.block_kinds import is_map_kind
from core.data_block import BlockHeader, NVHDataBlock, SourceRef, build_block_header
from core.item_location import ItemLocation, MeasurementChannel, ResultSetShard, TabCacheFile
from io_modules.data_accessor import DataAccessor
from io_modules.result_cache import (
    ResultCacheReader, block_from_stored, header_from_stored, read_filed_blocks,
)
from io_modules.tab_cache import read_tab_cache_file

Block = Union[NVHDataBlock, BlockHeader]


@dataclass(frozen=True)
class StoredItem:
    """
    What one location holds: its blocks in stored order -- NVHDataBlocks with
    values, BlockHeaders without -- and, for a Result set shard, the Filed
    name the shard held the channel under.
    """
    blocks: Tuple[Block, ...]
    filed_name: str = ""


class ItemReader:
    """
    Reads Item locations for the lifetime of a `with` block, each Result set
    folder opened once however many of its channels are read.
    """

    def __init__(self) -> None:
        self._result_sets: Dict[str, ResultCacheReader] = {}
        self._channel_names: Dict[str, Dict[str, Tuple[str, ...]]] = {}

    def __enter__(self) -> "ItemReader":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        for reader in self._result_sets.values():
            reader.__exit__(None, None, None)
        self._result_sets.clear()
        self._channel_names.clear()

    def result_set(self, folder: str) -> ResultCacheReader:
        """The open Result set folder `folder`. Raises OSError when it is not one."""
        reader = self._result_sets.get(folder)
        if reader is None:
            reader = ResultCacheReader(folder).__enter__()
            self._result_sets[folder] = reader
        return reader

    def channel_names(self, folder: str, source_id: str) -> Tuple[str, ...]:
        """The channel names the Result set `folder` holds for the measurement `source_id`."""
        by_source = self._channel_names.get(folder)
        if by_source is None:
            by_source = {info.source_id: tuple(info.channel_names)
                         for info in self.result_set(folder).list_sources()}
            self._channel_names[folder] = by_source
        return by_source.get(source_id, ())

    def read(self, location: ItemLocation, with_values: bool = True) -> Optional[StoredItem]:
        """
        The item at `location`, with its values or only its headers, its
        origin the location's current source.

        A Result set shard gives None when the shard holds no channel of its
        Filed names, and raises OSError for a folder that is no Result set,
        KeyError for a shard or channel its manifest lists but the folder no
        longer holds, ValueError for a block that does not rebuild. A Tab
        cache file raises TabCacheMiss, a measurement channel the read's
        IOError.
        """
        if isinstance(location, ResultSetShard):
            item = self._read_shard(location, with_values)
            if item is None:
                return None
        elif isinstance(location, TabCacheFile):
            item = StoredItem(read_tab_cache_file(location.path, with_values).blocks)
        elif isinstance(location, MeasurementChannel):
            block = DataAccessor.fetch_channel_data(location.run, location.channel)
            item = StoredItem((block if with_values else build_block_header(block),))
        else:
            raise TypeError(f"not an Item location: {location!r}")
        return dataclasses.replace(item, blocks=_with_origin(item.blocks, location.source))

    def _read_shard(self, location: ResultSetShard, with_values: bool) -> Optional[StoredItem]:
        reader = self.result_set(location.folder)
        present = self.channel_names(location.folder, location.source_id)
        found = read_filed_blocks(reader, location.source_id, present, location.channel, with_values)
        if found is None:
            return None
        name, stored = found
        build = block_from_stored if with_values else header_from_stored
        return StoredItem(tuple(build(block, reader.kind) for block in stored), filed_name=name)


def read_item(location: ItemLocation, with_values: bool = True) -> Optional[StoredItem]:
    """The item at `location` -- `ItemReader.read` for one location."""
    with ItemReader() as reader:
        return reader.read(location, with_values)


def read_spectrogram(location: ItemLocation) -> NVHDataBlock:
    """
    The one spectrogram stored at `location`, with its values -- what a graph
    or the Agent reads for a spectrogram it holds as a reference (results
    §1.385). Raises ValueError when the location holds none or more than one:
    taking the first would silently read another result. Raises what
    `read_item` raises when the location cannot be read.
    """
    item = read_item(location)
    spectrograms = [block for block in item.blocks if is_map_kind(block.kind)] if item is not None else []
    if not spectrograms:
        raise ValueError("it holds no spectrogram")
    if len(spectrograms) > 1:
        raise ValueError(f"it holds {len(spectrograms)} spectrograms")
    return spectrograms[0]


def _with_origin(blocks: Sequence[Block], source: Optional[SourceRef]) -> Tuple[Block, ...]:
    if source is None:
        return tuple(blocks)
    return tuple(dataclasses.replace(block, source=source) for block in blocks)
