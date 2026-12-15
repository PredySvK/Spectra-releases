"""
How a batch step reaches one measurement on disk: `read_measurement_from_disk`
opens it -- the run rebuilt from its project entry and the file's stamp, taken
once, before a sample is read -- and hands back an `OpenedMeasurement` whose
`read_channel` reads one channel's samples.

The worker (`_source_chain`) is handed the reader from outside and reaches the
disk through nothing else, so the stamp its shard is filed under and the one
its Cache-hit check compares are the same stamp, and they describe the bytes
the step read (results §1.406 point 5; S23-1). Tests hand it a fake reader.

No Qt, no window and no app_context.
"""
from dataclasses import dataclass
from typing import Callable, Optional

from core.data_block import NVHDataBlock
from core.models import ChannelMetadata, MeasurementRunIndex
from io_modules.data_accessor import DataAccessor
from io_modules.measurement_files import file_stamp
from session.data_pool import run_from_entry


@dataclass(frozen=True)
class OpenedMeasurement:
    """
    One measurement a batch step reads: its run (channels as the project
    stores them), the file's size/mtime stamp (None when the file cannot be
    stat'ed), and `read_channel(meta)`, which reads that channel's samples.

    The stamp is taken when the measurement is opened, before any sample is
    read: a file replaced after its samples were read then keeps the stamp of
    the file that was read, so its shard is never filed under the new file's
    size (S23-1). A file replaced between the stamp and the read files the new
    samples under the old size -- a stale miss for the new file, never a wrong
    hit.
    """
    run: MeasurementRunIndex
    stamp: Optional[dict]
    read_channel: Callable[[ChannelMetadata], NVHDataBlock]


#: What a batch step is handed to open a measurement: (Source entry, the
#: directory its relpath is under) -> the opened measurement, or None when
#: the entry is not scanned yet or not in the pool.
MeasurementReader = Callable[[object, str], Optional[OpenedMeasurement]]


def read_measurement_from_disk(entry, directory: str) -> Optional[OpenedMeasurement]:
    """
    The disk's `MeasurementReader`: the run `run_from_entry` rebuilds, the
    file's stamp right after it, and channel reads through `DataAccessor`.
    """
    run = run_from_entry(entry, directory)
    if run is None:
        return None
    return OpenedMeasurement(run, file_stamp(run.file_path),
                             lambda meta: DataAccessor.fetch_channel_data(run, meta))
