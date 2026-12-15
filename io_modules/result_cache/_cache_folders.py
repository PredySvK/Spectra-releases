# =====================================================================
# FILE: io_modules/result_cache/_cache_folders.py
# =====================================================================
"""
Filesystem side of a result-set commit: create, swap and retire the folder
that backs a `ResultSetRef` -- and copy it into another project folder when
Save As moves the project.

Split out of `io_modules/project_result_sets.py` (#172): that mixin mixed
disk operations into the same method bodies as the project-state bookkeeping
(`begin_result_set`, `_commit_overwrite`, `_label_is_taken`). The state half
moved to `session/result_sets.py`; this module is the disk half, so it stays
in `io_modules` regardless of which layer calls it.
"""

import os
import shutil
import time
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

from core.jobs import CancelToken

# Read/write chunk for copy_result_sets: large enough that a multi-gigabyte
# spectrogram set is not dominated by call overhead, small enough that Cancel
# and the progress bar react within a fraction of a second.
_COPY_CHUNK_BYTES = 8 * 1024 * 1024

# An overwrite writes its shards next to the set it replaces and swaps the two
# folders at the very end, so the existing result set survives intact until the
# replacement is complete. The retired folder keeps the previous content
# reachable until the swap that follows it has actually succeeded.
_RETIRED_SUFFIX = ".retired"


def remove_tree(path: str) -> None:
    """
    Deletes a result-set folder, best-effort.

    Never raises: on Windows a shard a background lookup still has open cannot
    be deleted, and a leftover folder is inert -- nothing reads a result-set
    folder without a manifest, and the project does not name it.
    """
    if path and os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def rename_with_retry(source: str, destination: str,
                      attempts: int = 5, delay_s: float = 0.08) -> None:
    """
    Swaps a freshly written result cache in, retrying while a reader holds it.

    Overwriting a result set is not the only thing that touches its files: a
    cache lookup for a dropped channel or a bulk drop opens the same
    shard on a background worker (io_modules.result_cache._cache_lookup). On
    Windows a rename over something another handle has open fails outright,
    so a lookup that happens to overlap would throw away a batch that took
    minutes to compute. The readers hold a file only for the length of one
    read, so waiting a moment is enough; after the last attempt the error is
    raised and handled by the caller.
    """
    for remaining in range(attempts - 1, -1, -1):
        try:
            os.replace(source, destination)
            return
        except (PermissionError, OSError):
            if remaining == 0:
                raise
            time.sleep(delay_s)


def label_folder_exists(base: str) -> bool:
    """
    Whether a result-set folder already exists on disk at `base`, as either a
    format-2 directory or a format-1 single `.h5` file.
    """
    return os.path.exists(base) or os.path.exists(f"{base}.h5")


def find_missing_result_set_files(paths: Iterable[str]) -> frozenset:
    """
    The result-set paths in `paths` with nothing on disk -- neither a format-2
    folder nor a format-1 `.h5` file at the path as given.
    """
    return frozenset(path for path in paths if not os.path.exists(path))


def swap_in_overwrite(final_folder: str, draft_folder: str) -> None:
    """
    Swaps a staged draft folder over the result set it replaces.

    The set being overwritten is retired (renamed aside) rather than deleted
    up front, so a failure partway through the swap leaves it recoverable
    instead of gone. `final_folder` may be a format-2 directory or, for a
    format-1 single file, `final_folder + ".h5"` -- either is retired the
    same way, so the swap stays reversible until the very last step and no
    reader loses its file mid-read.
    """
    retire_result_set(final_folder)
    rename_with_retry(draft_folder, final_folder)


def _without_h5(final_folder: str) -> str:
    """A set's path as its `ResultSetRef.file` names it, without the `.h5` of a format-1 file."""
    return final_folder[:-len(".h5")] if final_folder.lower().endswith(".h5") else final_folder


def retire_result_set(final_folder: str) -> None:
    """
    Renames the result set at `final_folder` aside (`<label>.retired`), the
    first step of both an overwrite and a deletion: the set leaves its name
    but stays recoverable until the project save that follows has succeeded.

    `final_folder` is a format-2 folder or a format-1 single `.h5` file, with
    or without the extension. A retired set an earlier crash left behind is
    cleared first, so a restore can never bring it back in this one's place.
    Nothing on disk is nothing to retire. Raises OSError when the rename
    fails -- on Windows, a shard another reader still holds -- with nothing
    moved.
    """
    final_folder = _without_h5(final_folder)
    retired = final_folder + _RETIRED_SUFFIX
    discard_retired(final_folder)
    if os.path.exists(final_folder):
        rename_with_retry(final_folder, retired)
    elif os.path.exists(final_folder + ".h5"):
        rename_with_retry(final_folder + ".h5", retired + ".h5")


def restore_retired_result_set(final_folder: str) -> None:
    """
    Renames a set `retire_result_set` moved aside back to `final_folder`,
    after the save that was to follow failed. Only when nothing occupies
    `final_folder`, so an unrelated leftover `.retired` never replaces a set
    that was never moved. Never raises: it runs while the caller is already
    handling a failure, and a rename that still fails leaves the retired set
    on disk, not gone.
    """
    final_folder = _without_h5(final_folder)
    retired = final_folder + _RETIRED_SUFFIX
    try:
        if label_folder_exists(final_folder):
            return
        if os.path.exists(retired):
            rename_with_retry(retired, final_folder)
        elif os.path.exists(retired + ".h5"):
            rename_with_retry(retired + ".h5", final_folder + ".h5")
    except OSError:
        pass


def move_into_place(final_folder: str, draft_folder: str) -> None:
    """
    Renames a staged new set to its own name -- the moment it takes that name.

    Refuses, with FileExistsError, when something already holds the name in
    either format: another writer (a second Spectra process, the MCP server)
    may have committed a set of the same label in the meantime, and a new set
    must never replace one.
    """
    if label_folder_exists(final_folder):
        raise FileExistsError(f"'{final_folder}' already exists; refusing to replace it.")
    rename_with_retry(draft_folder, final_folder)


def move_out_of_place(final_folder: str, draft_folder: str) -> None:
    """
    Undoes `move_into_place` after the commit that followed it failed, so the
    name is free again. Touches `final_folder` only when the draft was moved
    there -- not when the move itself was refused over someone else's set.
    Never raises.
    """
    try:
        if not os.path.exists(draft_folder) and os.path.isdir(final_folder):
            rename_with_retry(final_folder, draft_folder)
    except OSError:
        pass


def restore_retired(final_folder: str, draft_folder: str) -> None:
    """
    Undoes `swap_in_overwrite` after the commit that followed it failed.

    Moves the swapped-in draft back to `draft_folder` (for the caller to
    discard) and renames the retired set back to `final_folder`, so the
    project -- which the failed commit left pointing at the old result set --
    names the old data again. Also covers a swap that failed partway: the
    retired set is put back only when nothing occupies `final_folder`, so an
    unrelated leftover `.retired` never replaces a set that was never moved.

    Never raises: it runs while the caller is already handling a failure, and
    a rename that still fails leaves the retired set on disk, not gone.
    """
    try:
        if not os.path.exists(draft_folder) and os.path.isdir(final_folder):
            rename_with_retry(final_folder, draft_folder)
    except OSError:
        return
    restore_retired_result_set(final_folder)


def discard_retired(final_folder: str) -> None:
    """Removes the set `retire_result_set` moved aside, once the save that followed has succeeded. Never raises."""
    retired = _without_h5(final_folder) + _RETIRED_SUFFIX
    remove_tree(retired)
    if os.path.exists(retired + ".h5"):
        try:
            os.remove(retired + ".h5")
        except OSError:
            pass


def _files_under(path: str) -> List[Tuple[str, str]]:
    """(absolute file, path relative to `path`) for a folder; the file itself for a file."""
    if os.path.isfile(path):
        return [(path, "")]
    found = []
    for folder, _dirs, files in os.walk(path):
        for name in files:
            full = os.path.join(folder, name)
            found.append((full, os.path.relpath(full, path)))
    return found


def measure_result_sets(paths: Iterable[str]) -> int:
    """Total size in bytes of the given result-set folders (or format-1 files)."""
    return sum(os.path.getsize(full) for path in paths for full, _ in _files_under(path))


def copy_result_sets(copies: Sequence[Tuple[str, str]],
                     cancel_token: Optional[CancelToken] = None,
                     progress_fn: Optional[Callable[[int, int], None]] = None) -> List[str]:
    """
    Copies result-set folders (or format-1 files), `(source, destination)` each,
    and returns the destinations it created.

    All or nothing: every destination must not exist yet -- the caller picked
    a free name, and refusing here guarantees nothing already on disk is
    overwritten -- and on any failure or cancellation (JobCancelled) whatever
    this call created is removed again before the exception propagates.
    Reports progress in bytes.
    """
    for source, destination in copies:
        if not os.path.exists(source):
            raise FileNotFoundError(f"'{source}' no longer exists; nothing to copy.")
        if os.path.exists(destination):
            raise FileExistsError(f"'{destination}' already exists; refusing to overwrite it.")

    plan = [(source, destination, _files_under(source)) for source, destination in copies]
    total = sum(os.path.getsize(full) for _s, _d, files in plan for full, _ in files)
    done = 0
    created: List[str] = []
    try:
        for source, destination, files in plan:
            if os.path.isfile(source):
                os.makedirs(os.path.dirname(destination), exist_ok=True)
            else:
                os.makedirs(os.path.dirname(destination), exist_ok=True)
                os.mkdir(destination)
            created.append(destination)
            for full, relative in files:
                target = os.path.join(destination, relative) if relative else destination
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(full, "rb") as reader, open(target, "wb") as writer:
                    while True:
                        if cancel_token is not None:
                            cancel_token.raise_if_cancelled()
                        chunk = reader.read(_COPY_CHUNK_BYTES)
                        if not chunk:
                            break
                        writer.write(chunk)
                        done += len(chunk)
                        if progress_fn is not None:
                            progress_fn(done, total)
                shutil.copystat(full, target)
    except BaseException:
        remove_result_sets(created)
        raise
    return created


def remove_result_sets(paths: Iterable[str]) -> None:
    """Deletes copied result-set folders or files, best-effort (never raises)."""
    for path in paths:
        if os.path.isdir(path):
            remove_tree(path)
        elif path and os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass
