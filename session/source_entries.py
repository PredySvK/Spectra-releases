# =====================================================================
# FILE: session/source_entries.py
# =====================================================================
"""
What the project says about each measurement file -- its SourceEntry -- for
ProjectSession: Source amplitude and Import template assignments, the metadata a scan discovered, where the file lives now, whether
it is in the Data Pool and which test setup it is filed under.

Mixed into ProjectSession for the same reason as session.result_sets: these are
project decisions that live on the session, so every call site stays
`session.<method>(...)` while the file is split.

Also home to the file explorer's small entry point apply_setup_label.
"""

import os
from collections import Counter
from typing import TYPE_CHECKING, Dict, Mapping, Optional

from core.project_model import NVHProject, SourceEntry, is_channel_layer
from core.source_amplitude import VALID_SOURCE_AMPLITUDES
from io_modules.measurement_files import file_exists, file_stamp
from io_modules.project_store import read_root_directories, reconcile_root

if TYPE_CHECKING:
    from session.project import ProjectSession
    from session.source_location import SourceLocation


def apply_source_assignment(entry: SourceEntry, run) -> None:
    """
    Lays what the project says about a file -- its Source amplitude answer and
    its Import template -- over the channels of one run of it.

    An Import template decides the amplitude itself (from its fixed choice or
    each channel's header), so an answer left over from an earlier Add by the
    reader of the file's extension must not override it; without that, the
    old answer silently rescaled every channel the template read (D025).
    """
    for channel_meta in getattr(run, "available_channels", {}).values():
        if entry.import_template:
            channel_meta.import_template = entry.import_template
        elif entry.source_amplitude:
            channel_meta.source_amplitude = entry.source_amplitude


class SourceEntriesMixin:
    """Per-measurement project decisions (the SourceEntry side), mixed into ProjectSession."""

    # What this mixin reads from ProjectSession, declared for the type checker.
    _project: NVHProject
    _path: Optional[str]
    _source_location: "SourceLocation"

    if TYPE_CHECKING:
        def mark_work_changed(self) -> None: ...
        def mark_view_changed(self) -> None: ...
        def refresh_source_location(
                self, root_directories: Mapping[str, Optional[str]]) -> "SourceLocation": ...

    def set_source_amplitude(self, source_id: str, source_amplitude: str) -> bool:
        """
        Records what the amplitude in an Imported result file means ("rms" | "peak").

        A user decision about the file, so it lives here and never in the file
        itself. Returns True when the stored answer changed, so asking again
        with the same answer does not mark the project dirty.
        """
        if source_amplitude not in VALID_SOURCE_AMPLITUDES:
            raise ValueError(f"Unknown source amplitude {source_amplitude!r}.")
        entry = self._project.source_by_id(source_id)
        if entry is None or entry.source_amplitude == source_amplitude:
            return False
        entry.source_amplitude = source_amplitude
        self.mark_work_changed()
        return True

    def set_import_template(self, source_id: str, import_template: str) -> bool:
        """Assigns an Import template (by name) to a source. A Work change; False if nothing changed."""
        entry = self._project.source_by_id(source_id)
        if entry is None or entry.import_template == import_template:
            return False
        entry.import_template = import_template
        self.mark_work_changed()
        return True

    def apply_source_assignments(self, runs) -> int:
        """
        Lays the project's Source amplitude answers and assigned Import
        templates over freshly loaded runs: the scan reports the file, the
        project restates what the user said about it. Returns how many runs were touched.
        """
        touched = 0
        for run in runs:
            entry = self._source_location.entry_for_run(run)
            if entry is None or not (entry.source_amplitude or entry.import_template):
                continue
            apply_source_assignment(entry, run)
            touched += 1
        return touched

    def sync_source_metadata(self, runs) -> int:
        """
        Writes everything a scan just discovered about each run into its
        SourceEntry: the linked Level 2 Excel row, the file's own Level 1
        facts (id1..id5 today, whatever a future reader adds besides), and a
        snapshot of every channel's metadata (label, unit, sampling rate...).

        The scan is the source of truth here, and the project is what gets updated, so the
        comparator's filters can see a file's metadata without its data root
        being mounted. Only entries that actually changed are touched, so
        re-scanning an untouched folder never marks the project dirty on its
        own.
        """
        synced = 0
        for run in runs:
            entry = self._source_location.entry_for_run(run)
            if entry is None:
                continue

            excel_metadata = dict(getattr(run, "metadata", None) or {})
            file_metadata = run.file_level_facts() if hasattr(run, "file_level_facts") else {}

            # Keyed by the channel's name rather than the dict's own key, so
            # the snapshot matches what cache lookup and channel selection key
            # off of elsewhere. Two channels sharing a name (an ASC export with
            # two "Mic" columns) are each keyed by the run's own unique label
            # instead: keyed by name, the second silently replaced the first
            # (#320).
            snapshot = [
                (label, channel_meta.to_dict())
                for label, channel_meta in getattr(run, "available_channels", {}).items()
            ]
            name_counts = Counter(facts["name"] for _, facts in snapshot)
            channels = {
                (label if name_counts[facts["name"]] > 1 else facts["name"]): facts
                for label, facts in snapshot
            }

            changed = (
                excel_metadata != entry.excel_metadata
                or file_metadata != entry.file_metadata
                or channels != entry.channels
            )
            if changed:
                entry.excel_metadata = excel_metadata
                entry.file_metadata = file_metadata
                entry.channels = channels
                synced += 1

        if synced:
            # A folder re-scan syncing derived metadata is a structural change,
            # not a user decision -- on an Untitled project (no has_file guard
            # in mark_work_changed()) it must not manufacture unsaved-changes state
            # out of the very first browse.
            self.mark_view_changed()
        return synced

    def sync_parsed_metadata(self, schema: Dict) -> int:
        """
        Rebuilds every source's typed `parsed_metadata` from its raw Level 1/2
        dicts and the given (merged) schema.

        Kept apart from sync_source_metadata because it needs the schema after
        it has been merged across folders and reconciled with the user's kind
        overrides -- which happens later, in DataPool.schema(), than the
        per-folder scan that fills the raw dicts. Re-run whenever either the
        raw metadata or the schema's kinds change. Returns how many entries
        actually changed.

        Never marks the project dirty: parsed_metadata is purely derived from
        excel_metadata/file_metadata plus the schema (see its field comment in
        core.project_model.SourceEntry) and is rebuilt identically on every
        load, so a stale stored copy -- e.g. a schema field dropped in a later
        app version -- would otherwise flag the project unsaved forever with
        nothing the user could actually save away. The one caller that changes
        the schema on purpose (ProjectDocumentHandler.open_metadata_editor)
        already marks dirty itself via set_metadata_schema before calling this.
        """
        from io_modules.metadata_schema import parsed_metadata_for_row

        # Channel-layer fields are per channel: typed source metadata
        # carries only Excel- and file-layer fields.
        file_schema = {key: config for key, config in (schema or {}).items()
                       if not is_channel_layer(config)}
        changed = 0
        for entry in self._project.sources:
            raw_by_key = {**entry.file_metadata, **entry.excel_metadata}
            parsed = parsed_metadata_for_row(raw_by_key, file_schema)
            if parsed != entry.parsed_metadata:
                entry.parsed_metadata = parsed
                changed += 1

        return changed

    def relocate_source(self, source_id: str, new_absolute_path: str) -> bool:
        """
        Points an entry at a file that has moved, keeping everything attached to it.

        A project carries relative and absolute paths so it survives being
        copied between machines, but neither helps when the data itself was
        moved or renamed on the far side. Rebuilding the entry from scratch
        would be easy and wrong: its id is what every computed result set
        refers to, and its metadata, unit corrections and test setup exist
        nowhere else. So the entry stays and only its location changes.

        A file in a folder the project does not know yet brings a new data
        root with it. Relocating onto a file the project already has an entry
        for is refused -- two entries for one measurement would give it two
        sets of metadata and two histories.
        """
        entry = self._project.source_by_id(source_id)
        if entry is None or not new_absolute_path:
            return False

        absolute = os.path.abspath(new_absolute_path)
        if not file_exists(absolute):
            return False

        root_directories = read_root_directories(self._path, self._project.data_roots)
        existing = self._source_location.entry_for_path(absolute)
        if existing is not None and existing.id != entry.id:
            return False

        directory = os.path.dirname(absolute)
        root, _ = reconcile_root(
            self._project, self._path, directory,
            root_directories=root_directories)
        if self._project.source_by_id(source_id) is not entry:
            # Finding the root folded a duplicate of the target folder away,
            # and this entry went with it into the one kept for the file.
            self.mark_work_changed()
            return False

        stamp = file_stamp(absolute)
        entry.root_id = root.id
        entry.relpath = os.path.relpath(absolute, directory)
        if stamp is not None:
            entry.size_bytes = stamp["size"]
            entry.mtime_ns = stamp["mtime_ns"]
        entry.in_pool = True

        self.refresh_source_location(root_directories)
        self.mark_work_changed()
        return True

    def set_pool_membership(self, paths, in_pool: bool) -> int:
        """
        Records which measurements are in the Data Pool.

        Takes paths rather than ids because that is what the pool deals in --
        it holds runs read off disk, not project entries. Returns how many
        entries actually changed, so a re-scan that admits the same files it
        admitted last time does not mark the project dirty.
        """
        changed = 0
        for path in paths:
            entry = self._source_location.entry_for_path(path)
            if entry is None or entry.in_pool == in_pool:
                continue
            entry.in_pool = in_pool
            changed += 1

        if changed:
            self.mark_view_changed()
        return changed

    def set_setup_label(self, source_id: str, setup_label: str) -> bool:
        """
        Files a measurement under a test setup -- the top level of the Data Pool.

        A grouping the user invents, so it is recorded here rather than derived
        from the folder layout, and it marks the project dirty like any other
        decision that exists nowhere else.
        """
        entry = self._project.source_by_id(source_id)
        if entry is None:
            return False
        if entry.setup_label == setup_label:
            return True
        entry.setup_label = setup_label
        self.mark_work_changed()
        return True


# ---- test setup assignment (gui/file_explorer/actions/assign_test_setup.py) --

def apply_setup_label(session: "ProjectSession", file_paths, label: str):
    """Records a test setup label against each file's project entry."""
    location = session.source_location

    assigned = 0
    unknown = 0
    for path in file_paths:
        entry = location.entry_for_path(path)
        if entry is None:
            unknown += 1
            continue
        if session.set_setup_label(entry.id, label):
            assigned += 1

    return assigned, unknown
