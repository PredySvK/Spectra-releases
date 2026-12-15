# =====================================================================
# FILE: io_modules/pool_ingest_plan.py
# =====================================================================
"""
Reading what a raw path selection holds on disk, once.

This is pure path work over the filesystem -- walking each selected folder and
listing its measurement files -- with no Qt and no AppContext. It answers
"what is there" and nothing else: which folders become jobs, which get an
auto-tag and which inherit a parent Metadata.xlsx is decided from this
snapshot by orchestration.data_pool (#667, T7). The tree is walked once per
selected folder; a network drive pays for every extra walk.
"""

import os
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional, Tuple

from io_modules.measurement_files import canonical_path, discover_measurement_files, folder_metadata_sheet
from io_modules.project_store import project_identity


@dataclass(frozen=True)
class SelectedFolder:
    """
    One folder the user picked and what lies at or below it.

    `folders` are the directories at or below `path` that directly hold a
    measurement, sorted, `path` itself included when it does. `parent_sheet` is
    the Metadata.xlsx sitting directly in `path`, if any.
    """

    path: str
    folders: Tuple[str, ...]
    parent_sheet: Optional[str] = None


@dataclass(frozen=True)
class SelectionTree:
    """
    The discovery snapshot of a path selection.

    `selected` lists the picked folders in selection order. `files` maps the
    canonical form of every walked folder that holds measurements to those files
    (sorted), so the later scan of the same folder does not list it again.
    `walked` is every walked folder once, as spelled on the way there: the keys
    of `files` only look folders up and are never a path to open.
    `selected_files` are the paths in the selection that are files, as spelled
    and in selection order, so the plan never asks the disk what a path is.
    `templates` are the Import templates that recognised measurements in the
    walk (None: the installed ones), so every later question about the same
    selection is answered by the same templates.
    """

    selected: Tuple[SelectedFolder, ...] = ()
    files: Dict[str, Tuple[str, ...]] = None
    walked: Tuple[str, ...] = ()
    selected_files: Tuple[str, ...] = ()
    templates: Optional[Tuple[Any, ...]] = None

    def __post_init__(self):
        if self.files is None:
            object.__setattr__(self, "files", {})

    def files_in(self, directory: str) -> Tuple[str, ...]:
        """The measurement files directly in `directory`, listing it only if the walk never saw it."""
        found = self.files.get(canonical_path(directory))
        if found is None:
            found = tuple(discover_measurement_files(directory, self.templates))
        return found


class FolderSpellings:
    """
    The spelling the project already uses for a folder, found by where the
    folder really is (#1145).

    One folder reached as `Z:\\data` and as `\\\\server\\share\\data` is one
    folder: a measurement in it must be one measurement in the Data Pool, not
    one per path. `canonical_path` keys a file by its spelling, so the
    selection is respelled before anything is keyed: a picked path that
    reaches a known folder, or something inside one, takes that folder's
    spelling, and everything downstream (roots, scan cache, Source IDs)
    meets the file under the one spelling it already has.

    Resolving asks the filesystem, maybe a network share, so it is done once
    per folder -- each known folder when this is built, each picked folder and
    each folder of picked files -- and a path below one is derived from it as a
    string. A symlink *inside* a picked folder is therefore not followed; the
    folder the user picked is. Every picked folder is adopted, so the same
    folder picked again by another path in one selection is respelled too.
    Runs on the planning worker, never on the GUI thread.
    """

    def __init__(self, folders: Iterable[Optional[str]] = ()):
        self._by_identity: Dict[str, str] = {}
        self._adopted: Dict[str, Tuple[str, str]] = {}   # canonical folder -> (spelling, identity)
        for folder in folders:
            if folder:
                self.adopt(folder)

    def adopt(self, folder: str) -> Tuple[str, str]:
        """
        `folder` as the project spells it, and its identity. Resolved once per
        folder; the spelling is remembered, so the same folder reached later
        by another path takes it.
        """
        found = self._adopted.get(canonical_path(folder))
        if found is None:
            identity = _identity_key(project_identity(folder))
            spelled = self.spell(folder, identity)
            self._by_identity.setdefault(identity, spelled)
            found = self._adopted[canonical_path(folder)] = (spelled, identity)
        return found

    def spell(self, path: str, identity: str) -> str:
        """
        `path` (whose identity is `identity`) as spelled through the nearest
        known folder at or above it, or unchanged when none is known. The part
        below that folder keeps the case `path` was given in.
        """
        probe = identity = _identity_key(identity)
        while probe not in self._by_identity:
            parent = _identity_key(os.path.dirname(probe))
            if parent == probe:
                return path
            probe = parent
        folder = self._by_identity[probe]
        rest = identity[len(probe):].lstrip(os.sep)
        if not rest:
            return folder
        tail = os.path.normpath(path)[-len(rest):]
        return os.path.join(folder, tail if os.path.normcase(tail) == rest else rest)


def _identity_key(identity: str) -> str:
    """
    An identity without a trailing separator, so a share or drive root
    (`\\\\server\\share\\`, `C:\\`) and the dirname walk up to it meet.
    """
    return identity.rstrip(os.sep) or identity


def _identity_below(identity: str, top: str, path: str) -> str:
    """The identity of `path`, a path at or below `top` whose identity is `identity` -- no disk."""
    relative = os.path.relpath(path, top)
    return identity if relative == os.curdir else os.path.join(identity, os.path.normcase(relative))


def discover_selection_tree(paths, templates: Optional[Tuple[Any, ...]] = None,
                            known: Optional[FolderSpellings] = None) -> SelectionTree:
    """
    Walks every selected directory once and returns what it found.

    Files in `paths` need no walk; they are only noted as files. `templates`
    recognise generic-suffix measurements (`is_measurement_file`). Every path
    in the tree is spelled through `known` (the project's folders), so a
    folder the project knows keeps its spelling however it was picked (#1145);
    the picked folders are adopted into `known`. Folders are taken before
    files, so the result does not depend on the order of the selection.
    """
    known = known if known is not None else FolderSpellings()
    files: Dict[str, Tuple[str, ...]] = {}
    walked = []
    selected = []
    paths = list(paths)
    picked_files = [path for path in paths if os.path.isfile(path)]
    for path in paths:
        if not os.path.isdir(path):
            continue
        spelled, identity = known.adopt(path)
        folders = []
        for dirpath, _dirnames, _filenames in os.walk(path):
            dirpath = known.spell(dirpath, _identity_below(identity, path, dirpath))
            key = canonical_path(dirpath)
            if key not in files:
                files[key] = tuple(discover_measurement_files(dirpath, templates))
                walked.append(dirpath)
            if files[key]:
                folders.append(dirpath)
        sheet = folder_metadata_sheet(spelled)
        selected.append(SelectedFolder(
            spelled, tuple(sorted(folders)), sheet if os.path.isfile(sheet) else None))
    selected_files = []
    for path in picked_files:
        folder, _identity = known.adopt(os.path.dirname(os.path.abspath(path)))
        selected_files.append(os.path.join(folder, os.path.basename(path)))
    return SelectionTree(tuple(selected), files, tuple(walked), tuple(selected_files), templates)
