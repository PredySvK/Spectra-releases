# =====================================================================
# FILE: io_modules/result_cache/_folder_change.py
# =====================================================================
"""
One change to a result set's folder -- a new set taking its name, an
overwrite swapping over the old one, a deletion moving it aside -- and the
tidy-up that settles one a killed process left half done (results §1.370).

Every change goes the same three steps around the project save that
ProjectSession runs between them: `apply` before it, `undo` when it failed,
`finish` once it succeeded. `apply` first writes a marker beside the set
(`<label>.change`) naming the change and its project, and `finish` removes
it, so a marker on disk means exactly "this change never finished". Opening
the project settles such a change against the project file, which is
written atomically and so is the truth about what a set's name should hold.
"""

import json
import os
import time
import uuid
from dataclasses import dataclass
from typing import Dict, Mapping, Optional

from io_modules.atomic_write import write_json_atomic
from io_modules.project_store import project_identity
from io_modules.result_cache._cache_draft import _STAGING_SUFFIX
from io_modules.result_cache._cache_folders import (
    _RETIRED_SUFFIX, _without_h5, discard_retired, label_folder_exists, move_into_place,
    move_out_of_place, remove_tree, rename_with_retry, restore_retired,
    restore_retired_result_set, retire_result_set, swap_in_overwrite,
)
from io_modules.result_cache._cache_reader import read_set_manifest
from io_modules.result_cache._cache_writer import ResultSetDraft

# The marker beside a set whose folder change has not finished. Like the
# staging suffix it contains a "." -- which sanitize_result_set_label strips
# from every user-chosen label -- so no label can ever take its name.
_CHANGE_SUFFIX = ".change"

_NEW = "new"
_OVERWRITE = "overwrite"
_DELETE = "delete"

# How old a staging folder must be before opening a project throws it away
# (#1146). A younger one may be another process -- the MCP server, a second
# window -- still writing; no batch runs for a day without adding a shard.
_STALE_DRAFT_AGE_S = 24 * 3600


@dataclass(frozen=True)
class ResultSetFolderChange:
    """
    One change to the folder behind a result set, applied before the project
    save and undone or finished after it (results §1.370).

    `final_folder` is the set's own path (`cache/<label>`, without the `.h5`
    of a format-1 file); `staging` the draft folder a new set or an overwrite
    takes the name from, empty for a deletion; `project` the identity of the
    project the change belongs to, so a project sharing the cache folder never
    settles it.
    """
    action: str
    final_folder: str
    project: str
    staging: str = ""

    @classmethod
    def for_draft(cls, draft: ResultSetDraft, project_path: str) -> "ResultSetFolderChange":
        """The change that gives a staged draft its name -- over the set it replaces, for an overwrite."""
        return cls(_OVERWRITE if draft.replaces else _NEW, _without_h5(draft.final_folder),
                   project_identity(project_path), draft.folder)

    @classmethod
    def for_deletion(cls, final_folder: str, project_path: str) -> "ResultSetFolderChange":
        """The change that moves a set aside, for the save that deletes it from the project."""
        return cls(_DELETE, _without_h5(final_folder), project_identity(project_path))

    @property
    def marker(self) -> str:
        return self.final_folder + _CHANGE_SUFFIX

    def apply(self) -> None:
        """
        Marks the change, then makes it: a new set takes its name, an overwrite
        retires the old set and takes its place, a deletion retires the set.

        Raises OSError when the marker cannot be written, before anything
        moved; FileExistsError when another writer took a new set's name
        first; OSError when a retire fails -- on Windows, a shard another
        reader still holds. The caller undoes the change on any of them.
        """
        write_json_atomic(self.marker, {
            "action": self.action, "project": self.project,
            "staging": os.path.basename(self.staging),
        })
        if self.action == _NEW:
            move_into_place(self.final_folder, self.staging)
        elif self.action == _OVERWRITE:
            swap_in_overwrite(self.final_folder, self.staging)
        else:
            retire_result_set(self.final_folder)

    def undo(self) -> None:
        """
        Puts everything back after the save that followed `apply` failed, or
        after `apply` itself failed partway: the retired set returns to its
        name, a new set's or an overwrite's data is discarded.

        Never raises -- it runs while the caller is already handling a
        failure. The marker goes only when nothing is left out of place; a
        rename that still fails keeps it, so the next open settles the rest.
        """
        if self.action == _NEW:
            move_out_of_place(self.final_folder, self.staging)
            settled = os.path.exists(self.staging) or not os.path.isdir(self.final_folder)
        elif self.action == _OVERWRITE:
            restore_retired(self.final_folder, self.staging)
            settled = not _retired_exists(self.final_folder)
        else:
            restore_retired_result_set(self.final_folder)
            settled = not _retired_exists(self.final_folder)
        if self.staging:
            remove_tree(self.staging)
        if settled:
            _remove_marker(self.marker)

    def finish(self) -> None:
        """Removes the set `apply` retired, once the save has succeeded, then the marker."""
        if self.action != _NEW:
            discard_retired(self.final_folder)
        _remove_marker(self.marker)


def _retired_exists(final_folder: str) -> bool:
    retired = final_folder + _RETIRED_SUFFIX
    return os.path.exists(retired) or os.path.exists(retired + ".h5")


def _remove_marker(marker: str) -> None:
    try:
        os.remove(marker)
    except OSError:
        pass


def _read_marker(marker: str) -> Optional[Dict[str, str]]:
    """A marker's fields, or None when it cannot be read as one."""
    try:
        with open(marker, encoding="utf-8") as handle:
            fields = json.load(handle)
    except (OSError, ValueError):
        return None
    return fields if isinstance(fields, dict) else None


# --- settling what a killed process left, when the project opens ------------

def recover_cache_leftovers(cache_dir: str, named_sets: Mapping[str, str],
                            project_path: str) -> None:
    """
    Settles what a process killed mid-change left in `cache_dir`, when the
    project at `project_path` opens (results §1.370). Only the
    project's writer may call it: it renames and deletes on disk.

    `named_sets` maps the path of every set the project file names (its
    `ResultSetRef.file` resolved, a format-1 `.h5` included) to that set's
    params_hash. A marked change of this project is settled against them; a
    change another project marked in a shared cache folder is left alone,
    with everything it names. A retired set without a marker -- left by a
    build that wrote none -- is settled by its name alone, and staging
    folders older than a day go. Best-effort, never raises.
    """
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return
    named = {_folder_key(path): set_hash for path, set_hash in named_sets.items()}
    project = project_identity(project_path)
    foreign = set()
    for name in names:
        if name.endswith(_CHANGE_SUFFIX):
            label = name[:-len(_CHANGE_SUFFIX)]
            if not _settle_marked_change(cache_dir, label, named, project):
                foreign.add(label)
    for name in names:
        label = _retired_label(name)
        if label and label not in foreign:
            _settle_retired(os.path.join(cache_dir, label), named)
    _remove_stale_drafts(cache_dir, foreign)


def _settle_marked_change(cache_dir: str, label: str, named: Mapping[str, str],
                          project: str) -> bool:
    """
    Settles the change marked for `label`; False when it belongs to another
    project and was left as it is (results §1.370 b.3).

    A new set the project names saved before the process died: it stays. One
    it does not name never reached the project: it goes, with its staging
    folder. An overwrite or a deletion is settled as a retired set is
    (`_settle_retired`), and the draft an overwrite never swapped in goes.
    """
    final_folder = os.path.join(cache_dir, label)
    marker = final_folder + _CHANGE_SUFFIX
    fields = _read_marker(marker)
    if fields is not None and fields.get("project") not in (None, project):
        return False
    action = fields.get("action") if fields else None
    staging = os.path.basename(str(fields.get("staging") or "")) if fields else ""
    if action == _NEW:
        if _folder_key(final_folder) not in named:
            remove_tree(final_folder)
    elif action in (_OVERWRITE, _DELETE):
        _settle_retired(final_folder, named)
    if staging:
        remove_tree(os.path.join(cache_dir, staging))
    _remove_marker(marker)
    return True


def _folder_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(_without_h5(path)))


def _retired_label(name: str) -> Optional[str]:
    """The set's label for a retired folder or format-1 file name, else None."""
    for suffix in (_RETIRED_SUFFIX + ".h5", _RETIRED_SUFFIX):
        if name.endswith(suffix):
            return name[:-len(suffix)]
    return None


def _manifest_hash(folder: str) -> Optional[str]:
    manifest = read_set_manifest(folder)
    return manifest.get("params_hash") if manifest else None


def _settle_retired(final_folder: str, named: Mapping[str, str]) -> None:
    """
    Puts a retired set back under its name or removes it (results §1.370).

    A set the project no longer names was deleted and saved: removed. A named
    set whose name is free was retired and the save never came: renamed back.
    When both exist, an overwrite died between its swap and the save -- or
    after the save, before the tidy-up: whichever manifest carries the
    project's params_hash stays. Only a retired set that matches while the
    one under the name does not is swapped back; anything undecidable (a
    format-1 file has no manifest) keeps what holds the name.
    """
    expected = named.get(_folder_key(final_folder))
    if expected is None:
        discard_retired(final_folder)
        return
    if not label_folder_exists(final_folder):
        restore_retired_result_set(final_folder)
        return
    if (_manifest_hash(final_folder + _RETIRED_SUFFIX) == expected
            and _manifest_hash(final_folder) != expected):
        # The data the project never named goes aside first, so a delete that
        # fails halfway on Windows cannot leave the name half-held.
        unsaved = f"{final_folder}.{uuid.uuid4().hex[:8]}{_STAGING_SUFFIX}"
        try:
            rename_with_retry(final_folder, unsaved)
        except OSError:
            return      # both stay on disk; the next open tries again
        restore_retired_result_set(final_folder)
        remove_tree(unsaved)
        return
    discard_retired(final_folder)


def _remove_stale_drafts(cache_dir: str, foreign_labels=frozenset()) -> None:
    """
    Deletes the staging folders in `cache_dir` older than a day -- what a
    process killed mid-batch left behind (#1146). A younger one is left
    alone: another process may still be writing into it; so is one of a set
    another project's unfinished change names. Best-effort, never raises;
    the age is the folder's own mtime, which moves on each time a shard file
    lands in it.
    """
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return
    cutoff = time.time() - _STALE_DRAFT_AGE_S
    for name in names:
        if not name.endswith(_STAGING_SUFFIX):
            continue
        if _staging_label(name) in foreign_labels:
            continue
        path = os.path.join(cache_dir, name)
        try:
            stale = os.path.isdir(path) and os.path.getmtime(path) < cutoff
        except OSError:
            continue
        if stale:
            remove_tree(path)


def _staging_label(name: str) -> str:
    """The label of a staging folder `<label>.<token>.staging`."""
    return name[:-len(_STAGING_SUFFIX)].rsplit(".", 1)[0]
