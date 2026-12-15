# =====================================================================
# FILE: session/result_sets.py
# =====================================================================
"""
Result-set lifecycle for ProjectSession: begin / commit / abort a batch write,
delete a set (#1149), plus the label and duplicate bookkeeping around it.

Mixed into ProjectSession rather than built as a separate collaborator
(`session.result_sets.begin(...)`): the project rules name result sets, alongside
metadata, unit corrections and pool membership, as a project decision that
lives on ProjectSession. A collaborator would move that public surface off
the session and weaken the invariant; a mixin keeps every call site (and the
sentence in the project rules) unchanged while still splitting the file.

The disk side of a commit or a deletion (where a draft is staged, the
overwrite swap, the folder moved aside and what is renamed back on failure)
is one `ResultSetFolderChange` behind the io_modules.result_cache facade
(#172, #800, results §1.370): this module only decides the order -- folder
change, project model, project save -- once for all three, in
`_save_with_folder_change`, and rolls the model back when the save fails.
"""

import os
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Mapping, Optional, Set

from core.project_model import NVHProject, ResultSetRef
from io_modules.project_store import (
    CACHE_DIR_NAME, cache_folder, names_a_cache_subfolder, project_folder,
)
from io_modules.result_cache import (
    ResultSetFolderChange, create_draft, discard_draft, label_folder_exists,
    recover_cache_leftovers, write_draft_manifest,
)


def prune_unknown_result_sets(open_tabs: List[Dict[str, Any]],
                              known_ids: Set[str]) -> List[Dict[str, Any]]:
    """
    The saved tabs (``TabSpec.to_dict()`` each) with every result-set id the
    project no longer has taken out (#1149). A tab that showed nothing but
    deleted sets goes with them, the way a Save drops an empty graph (#1062);
    a tab that names no result set is kept exactly as it was.
    """
    pruned: List[Dict[str, Any]] = []
    for tab in open_tabs:
        ids = tab.get("loaded_result_set_ids") if isinstance(tab, Mapping) else None
        if not ids:
            pruned.append(tab)
            continue
        kept = [rid for rid in ids if rid in known_ids]
        if len(kept) == len(ids):
            pruned.append(tab)
        elif kept or tab.get("traces"):
            pruned.append({**tab, "loaded_result_set_ids": kept})
    return pruned


class ResultSetsMixin:
    """Result-set begin/commit/abort and label bookkeeping, mixed into ProjectSession."""

    # What this mixin reads from ProjectSession, declared for the type checker.
    _project: NVHProject
    _path: Optional[str]

    if TYPE_CHECKING:
        @property
        def has_file(self) -> bool: ...
        @property
        def _saved_path(self) -> str: ...
        def _write(self) -> None: ...
        def _finish_write(self, *steps: Callable[[], None]) -> None: ...
        def _remove_unreferenced_tab_cache(self) -> None: ...

    # Counts commits, so a Save As copy plan can tell it went stale (#674).
    _result_set_commits = 0
    # The folders open drafts will take at commit (normcased). A draft is
    # staged (#1146), so its name is not on disk until then; two save blocks
    # of one run may carry the same label. Replaced, never mutated, so the
    # class default is never shared.
    _drafted_folders: frozenset = frozenset()

    # ---- result sets ----------------------------------------------------

    def begin_result_set(self, kind: str, params: Dict, label: Optional[str] = None,
                         overwrite_result_set_id: Optional[str] = None,
                         compression: Optional[str] = None):
        """
        Opens a result set for writing and returns the draft to write into.

        Three calls rather than one (begin / write shards / commit) because a
        result set is written by many background steps, one measurement each
       : a spectrogram batch is gigabytes, so nothing may be held
        until the end. The draft is plain frozen data with no open handles, so
        it is safe to hand to workers; each of them calls
        write_result_shard with it.

        Requires an already-saved project: the cache lives in a folder next to
        the project file, so there is nowhere to put it before ensure_saved()
        has run.

        The shards go to a staging folder and the set takes its name only in
        commit_result_set: on overwrite, so a failure part-way through leaves
        the existing result set exactly as it was; for a new set, so a process
        killed mid-batch leaves nothing that takes the name (#1146).
        """
        if not self.has_file:
            raise ValueError("Project must be saved before a result set can be written.")

        from io_modules.result_cache import sanitize_result_set_label

        if overwrite_result_set_id:
            label = self._result_set_by_id(overwrite_result_set_id).label
        else:
            # The label is free user text (dialog QLineEdit) and becomes a
            # folder name a line below -- unsanitised it can escape the cache
            # dir or overwrite cache/scan/ (audit 02 finding 5.1). The dialogs
            # preview and block this, so a non-empty label that strips to
            # nothing here is a programming error, not a user typo.
            if label:
                clean = sanitize_result_set_label(label)
                if not clean:
                    raise ValueError(f"Result set name {label!r} has no usable characters.")
                label = clean
            label = self._unique_label(label) if label else self._next_result_set_label(kind)

        draft = create_draft(cache_folder(self._saved_path), kind, label, params,
                             overwrite=bool(overwrite_result_set_id),
                             compression=compression)
        if not draft.replaces:
            self._drafted_folders = self._drafted_folders | {os.path.normcase(draft.final_folder)}
        return draft

    def _release_draft(self, draft) -> None:
        """The draft's label is no longer held by an open draft: committed or thrown away."""
        self._drafted_folders = self._drafted_folders - {os.path.normcase(draft.final_folder)}

    def commit_result_set(self, draft, entries: List[Dict], status: str = "complete",
                          all_channels: bool = False,
                          overwrite_result_set_id: Optional[str] = None) -> ResultSetRef:
        """
        Finishes a draft: writes its manifest, records it in the project, and
        saves -- as one unit.

        `entries` are the manifest entries the shard writes returned, in any
        order. `status` should be "partial" when some channels or sources
        failed while others succeeded: cache lookup refuses to treat a partial
        set as a hit, so mislabelling one "complete" would hand back coverage
        that was never computed.

        If the project save fails, everything is rolled back -- the result set
        is removed from the model again and the folder change is undone, the
        staged data discarded -- so a failure never leaves cache files under a
        set's name that the project does not know about, or vice versa.
        """
        self._release_draft(draft)
        write_draft_manifest(draft, entries, status, all_channels)
        self._result_set_commits = self._result_set_commits + 1

        source_ids = [entry.get("source_id", "") for entry in entries]
        change = ResultSetFolderChange.for_draft(draft, self._saved_path)
        if overwrite_result_set_id:
            result_set = self._commit_overwrite(
                overwrite_result_set_id, draft, change, status, all_channels, source_ids
            )
        else:
            result_set = ResultSetRef(
                label=draft.label, kind=draft.kind,
                file=os.path.join(CACHE_DIR_NAME, draft.label),
                params=dict(draft.params), params_hash=draft.params_hash,
                created_utc=draft.created_utc,
                status=status, source_ids=source_ids, all_channels=all_channels,
            )

            def _forget() -> None:
                if result_set in self._project.result_sets:
                    self._project.result_sets.remove(result_set)

            self._save_with_folder_change(
                change, lambda: self._project.add_result_set(result_set), _forget)
        return result_set

    def _commit_overwrite(self, result_set_id: str, draft, change: ResultSetFolderChange,
                          status: str, all_channels: bool,
                          source_ids: List[str]) -> ResultSetRef:
        """
        Swaps a staged folder over the result set it replaces, then updates it.

        The label, id and file path are kept -- only the content, params_hash,
        source coverage and timestamp change -- so anything that already
        referenced this result set by id still finds it. The folder swap
        happens before the project save; if that save then fails, both are
        rolled back -- the model fields, and the folders (the retired set is
        renamed back and the staged data discarded) -- so the reverted ref
        names its own data again rather than the new numbers (#315). Should
        the folder restore itself fail, the swapped-in manifest still carries
        the new params_hash, and find_cached_result skips it as a mismatch.
        """
        existing = self._result_set_by_id(result_set_id)

        previous = (existing.params, existing.params_hash, existing.status,
                    existing.source_ids, existing.all_channels, existing.created_utc,
                    existing.file, existing.kind)

        def _update() -> None:
            existing.params = dict(draft.params)
            existing.params_hash = draft.params_hash
            existing.status = status
            existing.source_ids = source_ids
            existing.all_channels = all_channels
            existing.created_utc = draft.created_utc
            existing.kind = draft.kind
            existing.file = os.path.join(CACHE_DIR_NAME, existing.label)

        def _revert() -> None:
            (existing.params, existing.params_hash, existing.status,
             existing.source_ids, existing.all_channels, existing.created_utc,
             existing.file, existing.kind) = previous

        self._save_with_folder_change(change, _update, _revert)
        return existing

    def _save_with_folder_change(self, change: ResultSetFolderChange,
                                 change_model: Callable[[], object],
                                 revert_model: Callable[[], None]) -> None:
        """
        The one order every result-set folder change goes (results §1.370):
        the folder change, the model edit, the project save -- and, when any
        of them raised, the model reverted and the folder change undone before
        the error propagates. `revert_model` must hold also when
        `change_model` never ran.

        Past the save the change is committed: its finish and the
        rest of the tidy-up may fail without undoing it.
        """
        try:
            change.apply()
            change_model()
            self._write()
        except Exception:
            revert_model()
            change.undo()
            raise
        self._finish_write(change.finish, self._write_cache_index,
                           self._remove_unreferenced_tab_cache)

    def abort_result_set(self, draft) -> None:
        """
        Throws a draft away -- a cancelled batch, or one that produced nothing.

        Best-effort: a shard a reader still has open cannot be deleted on
        Windows, and a leftover folder with no manifest is inert (every reader
        treats a manifest-less folder as unreadable and the project never
        names it).
        """
        self._release_draft(draft)
        discard_draft(draft)

    def remove_result_set(self, result_set_id: str) -> ResultSetRef:
        """
        Deletes a result set: takes it off the project, deletes its folder in
        `cache/` and saves -- as one unit, like a commit (#1149). The save
        writes the whole project, other unsaved edits and the open tabs
        included; the saved tabs no longer name the set (`_write`).

        The folder is first renamed aside, then the project is saved, and only
        then is the folder deleted. A folder that cannot be moved -- on
        Windows, a shard another reader holds open -- refuses the deletion
        with OSError before anything changes; a failed save puts the set back
        in the project and its folder back under its name, and raises. A set
        whose files are already gone is just taken off the project.

        Returns the removed ref. Raises ValueError for an unknown id.
        """
        if not self.has_file:
            raise ValueError("Project must be saved before a result set can be deleted.")
        result_set = self._result_set_by_id(result_set_id)
        folder = os.path.join(project_folder(self._saved_path), result_set.file)
        position = self._project.result_sets.index(result_set)
        open_tabs = list(self._project.open_tabs)

        def _remove() -> None:
            self._project.result_sets.remove(result_set)
            # A Save As copy plan made before this names a set that is gone (#674).
            self._result_set_commits = self._result_set_commits + 1

        def _put_back() -> None:
            if result_set not in self._project.result_sets:
                self._project.result_sets.insert(position, result_set)
            self._project.open_tabs = open_tabs

        self._save_with_folder_change(
            ResultSetFolderChange.for_deletion(folder, self._saved_path), _remove, _put_back)
        return result_set

    def _recover_cache_leftovers(self) -> None:
        """
        Settles what a killed process left in this project's cache: old
        staging folders (#1146), and a folder change -- a new set, an
        overwrite, a deletion -- whose project save or tidy-up never came
        (results §1.370). Only the project's writer runs it: it
        renames and deletes on disk. Runs on open, on the calling thread:
        there is normally nothing to do -- a leftover exists only after a
        crash, and is settled once -- and its cost is a rename, or one shard
        file per measurement to unlink, not the gigabytes in them.
        """
        folder = project_folder(self._saved_path)
        recover_cache_leftovers(
            cache_folder(self._saved_path),
            {os.path.join(folder, rs.file): rs.params_hash for rs in self._project.result_sets},
            self._saved_path)

    def _write_cache_index(self) -> None:
        from io_modules.result_cache import build_cache_index, write_cache_index
        try:
            write_cache_index(self._saved_path, build_cache_index(self._project, self._saved_path))
        except OSError:
            pass    # the index is derived; a failure to write it costs a rebuild, not data

    def _result_set_by_id(self, result_set_id: str) -> ResultSetRef:
        existing = next((rs for rs in self._project.result_sets if rs.id == result_set_id), None)
        if existing is None:
            raise ValueError(f"No result set with id '{result_set_id}'.")
        return existing

    def find_duplicate_result_set(self, params: Dict, kind: Optional[str] = None) -> Optional[ResultSetRef]:
        """
        Looks for an existing result set of `kind` computed with exactly these
        settings, so the caller can offer to overwrite it instead of writing a
        near-duplicate. See
        io_modules.result_cache.find_duplicate_result_set for
        what "exactly" means.
        """
        from core.block_kinds import KIND_ORDER_CUT
        from io_modules.result_cache import find_duplicate_result_set as _find
        return _find(self._project, params, kind=kind or KIND_ORDER_CUT)

    def _label_is_taken(self, label: str) -> bool:
        """
        Whether a result set may not be written under this label.

        The cache folder is checked as well as the project's own list, because
        the label decides the folder name and the two can legitimately disagree:
        project_store creates the cache folder eagerly so a pre-computed cache
        can be copied in before anything has been calculated, and such a file
        is on disk without any ResultSetRef naming it. Going by the list alone,
        the first Calculate & Save Data would overwrite it.

        The cache's own subfolders are refused outright: scan caches live in
        `cache/scan/` (§1.22) and the Tab cache in `cache/tabs/` (§1.178), so
        a result set that happened to be labelled "scan" or "tabs" -- in any
        case, the folder names are case-insensitive on Windows -- would write
        its shards straight over them.
        """
        if names_a_cache_subfolder(label):
            return True
        if any(rs.label == label for rs in self._project.result_sets):
            return True
        if not self._path:
            return False
        folder = os.path.join(cache_folder(self._path), label)
        return os.path.normcase(folder) in self._drafted_folders or label_folder_exists(folder)

    def _next_result_set_label(self, prefix: str) -> str:
        """First unused "{prefix}_vNN" label, so repeated saves auto-version."""
        n = 1
        while self._label_is_taken(f"{prefix}_v{n:02d}"):
            n += 1
        return f"{prefix}_v{n:02d}"

    def _unique_label(self, candidate: str) -> str:
        """
        Disambiguates a caller-supplied label that already exists, so saving
        the same selection twice never silently overwrites the first result
        set -- it appends "_2", "_3", ... instead.
        """
        if not self._label_is_taken(candidate):
            return candidate
        n = 2
        while self._label_is_taken(f"{candidate}_{n}"):
            n += 1
        return f"{candidate}_{n}"
