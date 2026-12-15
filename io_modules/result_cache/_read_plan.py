"""
What Load Result Sets reads: one ReadPlanItem per result set, resolved from
the in-memory project on the GUI thread (orchestration.result_sets
plan_result_set_load) and read on a background worker (read_result_set_items).

Everything here is already decided -- the file exists, the channels are the
project's -- so the reader only opens the file and looks.
"""
from dataclasses import dataclass
from typing import Tuple

from core.filed_channel import FiledChannel


@dataclass(frozen=True)
class ReadPlanChannel:
    """One channel of a measurement to read: its project label, how to find
    it in the shard and its channel type (stamped onto every item it holds)."""
    label: str
    filed: FiledChannel
    channel_type: str


@dataclass(frozen=True)
class ReadPlanSource:
    """One measurement of a result set: its id in the shard, its path as the
    project records it (the curve's file name) and the channels to read."""
    source_id: str
    relpath: str
    channels: Tuple[ReadPlanChannel, ...] = ()


@dataclass(frozen=True)
class ReadPlanItem:
    """
    One result set to read. `label` only names it in warnings and the job
    step -- never the legend (see read_result_set_items). `result_set_id` passes
    through untouched onto every item, so the graph can stamp
    `result_set_id` on its curves and spectrograms and tell membership per set.
    """
    result_set_id: str
    label: str
    file_path: str
    sources: Tuple[ReadPlanSource, ...] = ()
