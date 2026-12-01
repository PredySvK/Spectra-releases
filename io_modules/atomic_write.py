# =====================================================================
# FILE: io_modules/atomic_write.py
# =====================================================================
"""
Atomic file writes shared by filesystem-facing io_modules.

`project_store.save_project`, `_cache_index.write_cache_index` and
`_cache_writer.write_set_manifest` each grew their own copy of the same
tmp + flush + fsync + os.replace dance. Three copies is three places to fix
when the sequence is wrong, and they had already drifted -- the project writer
skipped deleting its `.tmp` after a failed write, so a failed Save Project left
a `<project>.nvhproject.tmp` lying beside the real file. The HDF5 writers (a
result set's shard, a Tab cache file) later drifted the same way: the shard
kept its `.tmp` when the swap itself failed. `write_file_atomic` is the single
copy of the sequence; every atomic write -- text, bytes or HDF5 -- goes through it.

Lives in `io_modules/` because it is pure filesystem I/O with no model or Qt
dependency -- the layer where, as `project_store` puts it, "everything that can
fail because of the filesystem lives".
"""
import json
import os
import uuid
from typing import Any, BinaryIO, Callable, Optional, TextIO


def write_file_atomic(path: str, build: Callable[[str], None]) -> str:
    """
    Has `build` write the whole file at a temporary path beside `path`, then
    swaps it in with `os.replace`, so a reader -- or a crash mid-write -- sees
    either the previous file or the complete new one, never half a file.

    The temporary name is unique per call (``<path>.<random>.tmp``), so two
    writes never share one, and it ends in ``.tmp``, so a folder listing that
    looks for finished files skips a write still in progress. Whatever stops
    the write -- `build` failing, the swap failing, an interrupt -- removes the
    temporary file and leaves the previous one untouched.
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    temp_path = f"{path}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        build(temp_path)
        os.replace(temp_path, path)
    except BaseException:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise
    return path


def write_text_atomic(path: str, write: Callable[[TextIO], None], *,
                      encoding: Optional[str] = None) -> str:
    """
    Write text through `write` and replace `path` only after it is complete.

    The temporary file is flushed and fsynced before the swap
    (`write_file_atomic`). `encoding=None` uses the platform default, matching
    `open(path, "w")`.
    """
    return write_file_atomic(path, lambda temp_path: _write_synced(temp_path, write, "w", encoding))


def write_bytes_atomic(path: str, write: Callable[[BinaryIO], None]) -> str:
    """`write_text_atomic` for a binary format, such as an xlsx workbook."""
    return write_file_atomic(path, lambda temp_path: _write_synced(temp_path, write, "wb", None))


def _write_synced(temp_path: str, write: Callable[[Any], None], mode: str,
                  encoding: Optional[str]) -> None:
    with open(temp_path, mode, encoding=encoding) as handle:
        write(handle)
        handle.flush()
        os.fsync(handle.fileno())


def write_json_atomic(path: str, payload: Any, *, indent: int = 2) -> str:
    """
    Serialise `payload` to JSON at `path` so a reader sees either the whole old
    file or the whole new one, never a truncated middle.

    `default=str` so a stray non-serialisable value (a Path, a datetime) is
    coerced instead of raising mid-write; this matches what the cache writers
    already did and is a no-op for the plain dict/list/str/number payloads the
    project and manifests actually carry.
    """
    return write_text_atomic(
        path,
        lambda handle: json.dump(
            payload, handle, indent=indent, ensure_ascii=False, default=str
        ),
        encoding="utf-8",
    )
