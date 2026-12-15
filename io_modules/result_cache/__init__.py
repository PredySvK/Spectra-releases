"""
io_modules.result_cache -- Result sets on disk (Floor 4, ADR §1.21).

A result set is a folder under `<project>/cache/`: one HDF5 shard per
measurement plus a `_set.json` manifest. Here is how one is written, found,
read back, moved and named.

- Writing: `create_draft` opens a `ResultSetDraft`, the frozen description a
  worker writes into; `write_result_shard` writes one measurement's
  `SourceResult` (its `ChannelBlocks`), `write_draft_manifest` finishes the
  set; `core.filed_channel` names the Filed name a channel is stored under,
  and `build_filed_channels` how a reader finds it again. Every
  draft is staged beside its set's folder, and `discard_draft` throws one away.
- Changing a set's folder: a `ResultSetFolderChange` -- a new set taking its
  name, an overwrite swapping over the old one, a deletion moving it aside --
  is applied before the project save, undone if it failed and finished once
  it succeeded; ProjectSession (session/result_sets.py) decides the order.
  The change marks itself on disk until it finishes, and
  `recover_cache_leftovers` settles what a killed process left when the
  project opens (results §1.370).
- Finding: `find_cached_result` answers "is this result already computed?"
  with a `CachedResult`; `find_duplicate_result_set` finds a set computed with
  exactly the same settings. `build_cache_index` / `write_cache_index` keep
  the derived index next to the project file.
- Reading: `ResultCacheReader` and `read_set_manifest` read a set back,
  `ReadPlanItem` (its `ReadPlanSource`s and `ReadPlanChannel`s) names what
  Load Result Sets reads (io_modules.item_location reads it), and
  `read_channel_blocks` / `write_channel_group` / `block_from_stored` are the
  one way between blocks and HDF5 (the Tab cache uses them too), read with
  values or at the header depth (`header_from_stored`, results §1.379);
  `ResultCacheReader.read_extent` (`read_channel_extent`) reads a channel's
  Channel type, axis ends and units without its values (`ChannelExtent`).
- Identity: `params_hash` and `result_params_from_block` are what a set's
  settings are matched by; `FORMAT_VERSION` is the on-disk format.
- Moving: `measure_result_sets`, `copy_result_sets`, `remove_result_sets` and
  `label_folder_exists` serve Save As and the project-folder copy;
  `find_missing_result_set_files` tells Load Result Sets which sets are gone.
- Naming: `sanitize_result_set_label` turns a typed name into a safe folder
  name; `build_result_set_label` and friends derive the default one.

What does NOT belong here: the project's list of result sets and when one is
committed (session/result_sets.py), when a batch writes (orchestration/batch),
and the Tab cache (io_modules.tab_cache) -- a Tab cache file is not a result
set.
"""

from ._block_io import (
    AxisExtent,
    BlockExtent,
    ChannelExtent,
    StoredAxis,
    StoredBlock,
    block_from_stored,
    channel_meta_for,
    header_from_stored,
    read_channel_blocks,
    read_channel_extent,
    write_channel_group,
)
from ._cache_draft import create_draft, discard_draft, write_draft_manifest
from ._cache_folders import (
    copy_result_sets,
    find_missing_result_set_files,
    label_folder_exists,
    measure_result_sets,
    remove_result_sets,
)
from ._cache_index import build_cache_index, write_cache_index
from ._cache_layout import FORMAT_VERSION, params_hash, result_params_from_block
from ._cache_lookup import CachedResult, find_cached_result, find_duplicate_result_set
from ._cache_naming import (
    build_channel_component,
    build_kind_result_set_label,
    build_result_set_label,
    sanitize_for_filename,
    sanitize_result_set_label,
)
from ._cache_reader import ResultCacheReader, read_set_manifest
from ._cache_writer import (
    ChannelBlocks,
    ResultSetDraft,
    SourceResult,
    manifest_entry_for,
    write_result_shard,
)
from ._filed_channel import build_filed_channels, read_filed_blocks
from ._read_plan import ReadPlanChannel, ReadPlanItem, ReadPlanSource
from ._folder_change import ResultSetFolderChange, recover_cache_leftovers

__all__ = [
    "FORMAT_VERSION",
    "AxisExtent",
    "BlockExtent",
    "ChannelExtent",
    "CachedResult",
    "ChannelBlocks",
    "ReadPlanChannel",
    "ReadPlanItem",
    "ReadPlanSource",
    "ResultCacheReader",
    "ResultSetDraft",
    "ResultSetFolderChange",
    "SourceResult",
    "StoredAxis",
    "StoredBlock",
    "block_from_stored",
    "build_cache_index",
    "build_channel_component",
    "build_filed_channels",
    "build_kind_result_set_label",
    "build_result_set_label",
    "channel_meta_for",
    "copy_result_sets",
    "create_draft",
    "discard_draft",
    "find_cached_result",
    "find_duplicate_result_set",
    "find_missing_result_set_files",
    "header_from_stored",
    "label_folder_exists",
    "manifest_entry_for",
    "measure_result_sets",
    "params_hash",
    "read_channel_blocks",
    "read_channel_extent",
    "read_filed_blocks",
    "read_set_manifest",
    "recover_cache_leftovers",
    "remove_result_sets",
    "result_params_from_block",
    "sanitize_for_filename",
    "sanitize_result_set_label",
    "write_cache_index",
    "write_channel_group",
    "write_draft_manifest",
    "write_result_shard",
]
