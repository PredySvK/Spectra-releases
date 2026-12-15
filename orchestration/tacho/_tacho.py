"""
Reading the tacho block a computation tracks against (behind `read_tacho`).
"""
from typing import Optional

from core.data_block import NVHDataBlock
from io_modules.data_accessor import DataAccessor
from selection.tacho import find_tacho_channel


def read_tacho(run_index, tacho_meta=None) -> Optional[NVHDataBlock]:
    """
    The tacho block a computation on `run_index` tracks against: `tacho_meta`,
    else the file's own (`find_tacho_channel`, ADR §1.108). None when
    the file has no tacho. A tacho that does not read raises -- the next tacho
    of the file is not taken instead.
    """
    tacho_meta = tacho_meta or find_tacho_channel(run_index)
    if tacho_meta is None:
        return None
    return DataAccessor.fetch_channel_data(run_index, tacho_meta)
