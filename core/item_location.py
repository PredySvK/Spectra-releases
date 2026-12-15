"""
Where a stored graph item is read from (results §1.379): an Item location.

Exactly three cases, each a small frozen value holding paths as strings and
no I/O:

  * `ResultSetShard` -- one channel of one measurement in a Result set's
    folder, found by its Filed name (core.filed_channel).
  * `TabCacheFile` -- one Tab cache file, the channel a tab computed.
  * `MeasurementChannel` -- an Imported result: a channel of the measurement
    file itself, whose blocks are already results.

Each carries the current source reference (`source`): the measurement where
the item's file sits now. The one read (io_modules.item_location.read_item)
rewrites the stored origin to it, so a moved measurement file reads the same
on every path. A location without one (`source` None) names no current
measurement, and the stored origin stays.

A live-computed block is not a fourth case: its item holds it with values
until its Tab cache file lands.
"""
from dataclasses import dataclass
from typing import Optional, Union

from core.data_block import SourceRef, build_source_ref
from core.filed_channel import FiledChannel
from core.models import ChannelMetadata, MeasurementRunIndex


@dataclass(frozen=True)
class ResultSetShard:
    """One channel of the measurement `source_id` in the Result set folder `folder`."""
    folder: str
    source_id: str
    channel: FiledChannel
    source: Optional[SourceRef] = None


@dataclass(frozen=True)
class TabCacheFile:
    """The Tab cache file at `path`."""
    path: str
    source: Optional[SourceRef] = None


@dataclass(frozen=True)
class MeasurementChannel:
    """The Imported result `channel` of the measurement `run`, read from its file."""
    run: MeasurementRunIndex
    channel: ChannelMetadata

    @property
    def source(self) -> SourceRef:
        """The channel where its file sits now -- what its read stamps."""
        return build_source_ref(self.run, self.channel)


ItemLocation = Union[ResultSetShard, TabCacheFile, MeasurementChannel]
