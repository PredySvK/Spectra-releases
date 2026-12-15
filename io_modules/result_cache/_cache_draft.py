# =====================================================================
# FILE: io_modules/result_cache/_cache_draft.py
# =====================================================================
"""
The draft a result set is written into (#800): create it in a staging folder,
finish it with a manifest, or throw it away. Giving a finished draft its name
-- over the set it replaces, for an overwrite -- is a `ResultSetFolderChange`
(_folder_change.py), the same three steps a deletion goes through.
"""

import os
import uuid
from typing import Any, Dict, List, Optional

from core.project_model import utc_now
from io_modules.result_cache._cache_folders import remove_tree
from io_modules.result_cache._cache_layout import params_hash
from io_modules.result_cache._cache_naming import sanitize_result_set_label
from io_modules.result_cache._cache_writer import (
    ResultSetDraft, build_manifest, write_set_manifest,
)

# The staging folder name carries a per-draft random token: resolve_overwrites
# can point two save nodes at the same existing set (audit 02, finding
# S1/1.1), and a shared "<label>.staging" folder meant the second commit
# swapped an empty folder over the first's committed data. Every step below
# works from the draft, so the unique name stays contained. The suffix
# contains a "." -- which sanitize_result_set_label strips from every
# user-chosen label -- so no user-chosen label can ever collide with it.
_STAGING_SUFFIX = ".staging"


def create_draft(cache_dir: str, kind: str, label: str, params: Dict[str, Any],
                 overwrite: bool = False,
                 compression: Optional[str] = None) -> ResultSetDraft:
    """
    Creates the folder a result set is written into and returns its draft.

    Both a new set and an overwrite of the set named `label` are written to a
    staging folder beside `cache_dir/<label>` and take the name only at
    `ResultSetFolderChange.apply`: an overwrite so the existing set stays
    intact until then, a new set so a process killed mid-batch leaves a
    leftover that never takes the name (#1146) -- `recover_cache_leftovers`
    clears it later. A new label must already be clean
    (sanitize_result_set_label): ProjectSession sanitises and de-duplicates
    the typed name, and this is the backstop where the folder name is born
    (audit 02 finding 5.1). An overwrite reuses the label of a set that is
    already on disk, so it is not checked again.
    """
    if not overwrite and (not label or sanitize_result_set_label(label) != label):
        raise ValueError(f"Result set name {label!r} is not a safe folder name.")
    final_folder = os.path.join(cache_dir, label)
    folder = f"{final_folder}.{uuid.uuid4().hex[:8]}{_STAGING_SUFFIX}"
    remove_tree(folder)
    os.makedirs(folder, exist_ok=True)
    return ResultSetDraft(
        folder=folder, kind=kind, label=label, params=dict(params),
        params_hash=params_hash(params), created_utc=utc_now(),
        compression=compression or None, final_folder=final_folder,
        replaces=overwrite,
    )


def write_draft_manifest(draft: ResultSetDraft, entries: List[Dict[str, Any]],
                         status: str = "complete", all_channels: bool = False) -> str:
    """
    Finishes a draft: writes its `_set.json` from the shards' manifest entries.

    Until this runs the folder is inert -- every reader treats a folder
    without a manifest as unreadable -- which is what makes a cancelled batch
    harmless. Returns the manifest path.
    """
    return write_set_manifest(draft.folder,
                              build_manifest(draft, entries, status, all_channels))


def discard_draft(draft: ResultSetDraft) -> None:
    """
    Throws a draft's folder away -- a cancelled batch, or one that produced
    nothing. Best-effort: a shard a reader still has open cannot be deleted on
    Windows, and a leftover folder with no manifest is inert.
    """
    remove_tree(draft.folder)
