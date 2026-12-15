# =====================================================================
# FILE: session/data_pool.py
# =====================================================================
"""
The Data Pool: the working set of measurements, from every folder the user
has added to it (CONTEXT.md "Data Pool" -- not the panel that shows it, not
the last-viewed folder).

Owns loaded_runs, the pool's folders and the merged metadata schema, and
keeps all three reconciled with the ProjectSession on every change (add,
remove, remove-runs, restore). Lives in session/ because it
holds what is open and how it changes, orchestrating ProjectSession,
metadata_schema and canonical_path rather than being plain core data or
application shell.

Knows nothing of Qt, QSettings, the log hook or the session role. Methods
return counts and integrate_scanned_directory returns an IntegrateResult;
the application shell (AppContext) turns those into last-viewed-folder moves,
startup-pointer writes and log lines.

How the per-folder schemas merge into one is session/metadata_schema; the
pool only caches the result. Turning TraceSpecs back into live pool entries
is session/trace_resolution; the pool keeps the lookup it resolves against.

Where things are, in file order:

- What a scan may let in -- `AdmissionKind`, `Admission` (`folder`, `files`,
  `refresh`, `in_pool`), `resolve_admitted_files`; `IntegrateResult`.
- The project's stored measurements -- `run_from_entry`, `runs_by_directory`.
- `DataPool`:
  - runs and their lookups -- `loaded_runs`, Missing measurements
    (`missing_paths`, `is_missing`, `set_missing_paths`, `drop_missing_paths`),
    `add_run`, read problems (`unreadable_in`, `partially_read_in`),
    `source_lookup`, `run_lookup`, `resolve_channel`.
  - adding a folder -- `primary_excel_metadata_path`, `prepare_scan_inputs`,
    `integrate_scanned_directory` (the long one).
  - removing -- `pool_keys`, `remove_pool_directory`, `remove_pool_runs`,
    `clear_pool`; `restore_pool_from_project` (open without reading files).
  - schema -- `schema` (cached merge), `update_project_schema`; `has_data`.
"""

import os
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import AbstractSet, Dict, FrozenSet, Iterable, List, Mapping, Optional, Tuple, Union

from core.models import (ChannelMetadata, MeasurementRunIndex, PartiallyReadMeasurement, ReadProblems,
                         UnreadableFile)
from core.project_model import NVHProject, SourceEntry
from io_modules.measurement_files import canonical_path
from io_modules.scan_cache import ScannedDirectory
from session.metadata_schema import (MergedSchema, collect_metadata_value_types, detect_schema_conflicts,
                                     merge_schema_baselines, merge_schema_master, resolve_relevant_schema)
from session.project import ProjectSession
from session.trace_resolution import DeadLink, ResolvedTrace, build_source_lookup, resolve_trace
from session.source_entries import apply_source_assignment
from io_modules.project_store import (
    PROJECT_METADATA_EXCEL_NAME,
    project_folder,
    read_root_directories,
    resolve_root,
    scan_cache_folder,
    untitled_scan_cache_folder,
)


class AdmissionKind(Enum):
    """What an `Admission` lets into the pool; see `resolve_admitted_files`."""

    FOLDER = "folder"
    FILES = "files"
    REFRESH = "refresh"
    IN_POOL = "in_pool"


@dataclass(frozen=True)
class Admission:
    """
    Which of the files a scan of one folder read may enter the Data Pool --
    the one rule of pool membership a scan applies.

    The scan always reads the whole folder; the admission is what the run
    asked for, set by the kind of run (and by an Add's selection), never by
    the caller combining flags. Built through `folder`, `files`, `refresh` or
    `in_pool`; `picked` holds the canonical paths of a `files` admission.
    """

    kind: AdmissionKind
    picked: FrozenSet[str] = frozenset()

    @classmethod
    def folder(cls) -> "Admission":
        """An Add of the folder: everything in it, files taken out of the pool before included."""
        return cls(AdmissionKind.FOLDER)

    @classmethod
    def files(cls, paths: Iterable[str]) -> "Admission":
        """An Add of files: the picked ones plus those already in the pool."""
        return cls(AdmissionKind.FILES, frozenset(canonical_path(path) for path in paths))

    @classmethod
    def refresh(cls) -> "Admission":
        """
        A Refresh: what is in the pool, files the project does not know, and
        files the project records as in the pool that the pool does not hold yet.
        """
        return cls(AdmissionKind.REFRESH)

    @classmethod
    def in_pool(cls) -> "Admission":
        """
        A Template edit's re-read: what is in the pool, and the pool's members
        the pool does not hold because their last scan could not read them --
        never a file the project does not know or one taken out of the pool.
        """
        return cls(AdmissionKind.IN_POOL)

    def named(self, admitted: Iterable[str]) -> Tuple[str, ...]:
        """
        The `admitted` paths this admission asked for by name -- what an Add
        may ask its Test setup about: all of a folder's, the picked files
        that got in, none for a Refresh or a Template edit.
        """
        if self.kind is AdmissionKind.FOLDER:
            return tuple(admitted)
        if self.kind is AdmissionKind.FILES:
            return tuple(path for path in admitted if canonical_path(path) in self.picked)
        return ()


def resolve_admitted_files(admission: Admission, in_pool: AbstractSet[str],
                           recorded: Mapping[str, bool], read: AbstractSet[str]) -> FrozenSet[str]:
    """
    The files of one folder that enter the pool, as canonical paths: the
    part of `read` (what the scan read -- an Unreadable file or a misfit is
    never among it, so it never enters) that `admission` lets in.

    `in_pool` is what the pool holds from the folder now; `recorded` is what
    the project recorded before this integration, path -> its `in_pool`. A
    file missing from `recorded` is one the project does not know yet.
    """
    if admission.kind is AdmissionKind.FOLDER:
        return frozenset(read)
    wanted = set(in_pool)
    if admission.kind is AdmissionKind.FILES:
        wanted |= admission.picked
    elif admission.kind is AdmissionKind.REFRESH:
        # Unknown files, and files recorded as pooled that the pool does not
        # hold yet: opening a project indexes the folder first, so a
        # measurement written into it while the project was closed is no
        # longer unknown by the time this runs -- without the second half it
        # was reported as new, silently excluded, and its in_pool flipped to
        # False for good. A file the user took out stays out.
        wanted |= {path for path in read if recorded.get(path, True)}
    elif admission.kind is AdmissionKind.IN_POOL:
        # A template edit lets in no file the project does not know, but a
        # member the last scan could not read (the edit before broke it) is
        # back once it reads: without this it was read, not admitted, and its
        # in_pool flipped to False for good -- a failed read became a removal.
        wanted |= {path for path in read if recorded.get(path, False)}
    return frozenset(path for path in read if path in wanted)


@dataclass(frozen=True)
class IntegrateResult:
    """
    What integrate_scanned_directory did, for the shell to act on.

    `is_new_folder` is decided by the pool (it holds pool_keys); the shell
    reads it to know whether to move the last-viewed folder and write the
    startup pointer. `metadata_synced` is a count the
    shell logs -- the pool itself never touches the log panel.
    """
    gained: int
    is_new_folder: bool
    stored_path: str
    metadata_synced: int
    # What this scan of the folder could not read, and whether that differs
    # from what its previous scan found; a quiet refresh logs it only then.
    read_problems: ReadProblems = ReadProblems()
    read_problems_changed: bool = True
    # The file paths this integration brought into the pool, as the scan
    # spelled them: in the pool now, not before. A run already in the pool
    # and merely re-scanned is not among them.
    entered: Tuple[str, ...] = ()
    # Every file path the admission let in from this scan, as the scan spelled
    # them: `entered` plus the runs re-scanned in place.
    admitted: Tuple[str, ...] = ()
    # The files of the project that moved (Locate, a rename the index pass
    # followed) and whose run the pool now holds: old canonical path -> that
    # run. The open graphs re-point their curves of the old path at it.
    moved_runs: Mapping[str, MeasurementRunIndex] = field(default_factory=dict)


def run_from_entry(entry: SourceEntry, directory: str) -> Optional[MeasurementRunIndex]:
    """
    Rebuilds one measurement from its project entry, or None if it is not in
    the pool, or if the project never stored its channels -- an entry added
    but not yet scanned. Such a file is not
    shown as an empty node; it appears once the background scan reaches it.
    """
    if not entry.channels or not entry.in_pool:
        return None

    absolute = os.path.join(directory, entry.relpath)
    run = MeasurementRunIndex(os.path.basename(entry.relpath), absolute)
    run.metadata = dict(entry.excel_metadata)

    # file_level_facts() filtered these on the way out, but a project file is
    # editable text and a hand-written "file_path" here would quietly point the
    # run at another file.
    for key, value in entry.file_metadata.items():
        if key.startswith("_") or key in MeasurementRunIndex._STRUCTURAL_ATTRS:
            continue
        setattr(run, key, value)

    for label, facts in entry.channels.items():
        run.add_channel_metadata(label, ChannelMetadata.from_dict(facts))

    apply_source_assignment(entry, run)
    return run


def runs_by_directory(project: NVHProject,
                      project_path: Optional[str]) -> Dict[str, List[MeasurementRunIndex]]:
    """
    Every measurement the project remembers, grouped by the folder it lives in.

    Grouped by folder because that is the unit the pool adds, re-scans and
    removes. A root that cannot be resolved right now is skipped rather than
    reported: its files have not moved as far as the project is concerned, and
    saying so is the job of the index pass, not of drawing a tree.
    """
    by_directory: Dict[str, List[MeasurementRunIndex]] = {}

    for root in project.data_roots:
        directory = resolve_root(project_path, root)
        if directory is None:
            continue

        runs = []
        for entry in project.sources:
            if entry.root_id != root.id:
                continue
            run = run_from_entry(entry, directory)
            if run is not None:
                runs.append(run)

        if runs:
            by_directory.setdefault(directory, []).extend(runs)

    return by_directory


class DataPool:
    """The Data Pool of one ProjectSession: its runs, folders, read problems and merged schema."""

    def __init__(self, project_session: ProjectSession):
        # A stable reference: AppContext.__init__ makes it once and never
        # reassigns it (opening a project installs into it in place).
        self.project_session = project_session

        # Every measurement currently in the Data Pool, from every folder that
        # has been added to it. Deliberately one flat list of runs: what a run
        # belongs to is a question for the project (its SourceEntry), and
        # keeping the shape means everything that iterates over the workspace --
        # unit fixes, the comparator, the order batch -- kept working unchanged
        # when the pool grew from one folder to many.
        # Read through ``loaded_runs`` (a tuple: callers iterate, they do not
        # edit), changed only through the pool's own methods so the path
        # lookup below cannot go stale.
        self._runs: Tuple[MeasurementRunIndex, ...] = ()

        # ``canonical_path(run.file_path) -> run``, built on first lookup and
        # dropped whenever the runs change.
        self._runs_by_path: Optional[Dict[str, MeasurementRunIndex]] = None

        # Folders in the pool, in the order the user added them.
        self.pool_directories: List[str] = []

        # Per-folder baseline schema, kept apart so a folder can be removed
        # from the pool without its columns lingering in the merged schema.
        self._schema_baselines: dict = {}

        # What the latest scan of each folder could not read, by canonical
        # folder path. Its Unreadable files are not measurements: they never
        # enter ``loaded_runs`` or the project. Each scan of a folder replaces
        # its entry wholesale.
        self._read_problems: Dict[str, ReadProblems] = {}

        # Canonical paths of the pool's Missing measurements, as the latest
        # background check found them. Remembered here so a redraw,
        # a drag or a double click never asks the disk; a subset of the runs'
        # paths at all times, so a removed measurement leaves it with its run.
        self._missing: frozenset = frozenset()

        # Lazily derived on first access and cached until the pool's membership,
        # baselines, or project schema change.
        self._merged_schema: Optional[MergedSchema] = None

    @property
    def loaded_runs(self) -> Tuple[MeasurementRunIndex, ...]:
        """Every measurement in the pool, read-only; change it via the pool's methods."""
        return self._runs

    def _set_runs(self, runs) -> None:
        self._runs = tuple(runs)
        self._runs_by_path = None
        self._merged_schema = None
        if self._missing:
            self._missing = self._missing & self.source_lookup().keys()

    @property
    def missing_paths(self) -> frozenset:
        """Canonical paths of the pool's Missing measurements."""
        return self._missing

    def is_missing(self, path: str) -> bool:
        """Whether the measurement at `path` (any spelling) is a Missing measurement."""
        return canonical_path(path) in self._missing

    def set_missing_paths(self, paths) -> None:
        """
        Replaces the Missing measurements with what a finished check found.

        A path the pool does not hold is left out: the check reads a snapshot
        of the runs, and one removed meanwhile must not come back as a marker.
        """
        self._missing = frozenset(canonical_path(path) for path in paths) & self.source_lookup().keys()

    def drop_missing_paths(self, paths) -> None:
        """Clears the marker of measurements known to be on disk again (Locate missing file)."""
        self._missing = self._missing - {canonical_path(path) for path in paths}

    def add_run(self, run: MeasurementRunIndex) -> None:
        """Adds one run that is not in the pool yet (no folder bookkeeping)."""
        if run not in self._runs:
            self._set_runs(self._runs + (run,))

    def unreadable_in(self, directory_path: str) -> Tuple[UnreadableFile, ...]:
        """The files in a pool folder that its latest scan could not read."""
        return self._read_problems.get(canonical_path(directory_path), ReadProblems()).unreadable

    def partially_read_in(self, directory_path: str) -> Tuple[PartiallyReadMeasurement, ...]:
        """The measurements of a pool folder that its latest scan read only in part."""
        return self._read_problems.get(canonical_path(directory_path), ReadProblems()).partially_read

    def source_lookup(self) -> Dict[str, MeasurementRunIndex]:
        """
        ``canonical_path(run.file_path) -> run`` for the runs in the pool now.

        The one path-keyed index of the pool: built once and shared until the
        runs change, so callers hand it to ``resolve_trace`` instead of each
        building their own map. Do not mutate the result.
        """
        if self._runs_by_path is None:
            self._runs_by_path = build_source_lookup(self._runs)
        return self._runs_by_path

    def run_lookup(self, path: str) -> Union[MeasurementRunIndex, DeadLink]:
        """The pooled run for ``path`` in any spelling, or a ``DeadLink`` saying it is not loaded."""
        run = self.source_lookup().get(canonical_path(path))
        if run is None:
            return DeadLink(canonical_path(path), "", reason="file_not_loaded")
        return run

    def resolve_channel(self, path: str, channel_name: str) -> Union[ResolvedTrace, DeadLink]:
        """``resolve_trace`` for a file given in any spelling, against the pool's own index."""
        return resolve_trace(canonical_path(path), channel_name, self.source_lookup())

    @property
    def primary_excel_metadata_path(self) -> Optional[str]:
        """
        Path of the project's own metadata.xlsx, the primary Level 2 source.

        None until the project has been saved -- there is nowhere beside an
        Untitled project to put it, so every data root falls back to whatever
        Metadata.xlsx sits next to its own files.
        """
        project_path = self.project_session.path
        if project_path is None:
            return None
        return os.path.join(project_folder(project_path), PROJECT_METADATA_EXCEL_NAME)

    def prepare_scan_inputs(self) -> dict:
        """
        What read_pool_folder needs from the project, taken while the caller is
        on the GUI thread so the worker receives plain data.
        """
        session = self.project_session
        return {
            "cache_dir": (scan_cache_folder(session.path) if session.path is not None
                          else untitled_scan_cache_folder()),
            "primary_excel_path": self.primary_excel_metadata_path,
            "project_path": session.path,
            "roots": tuple(replace(root) for root in session.project.data_roots),
            "sources": tuple(replace(entry) for entry in session.project.sources),
        }

    # ---- the data pool -------------------------------------------------

    def integrate_scanned_directory(self, directory_path: str, scanned: ScannedDirectory, *,
                                    admission: Admission = Admission.folder(),
                                    source_amplitudes: Optional[Mapping[str, str]] = None,
                                    import_templates: Optional[Mapping[str, str]] = None,
                                    ) -> IntegrateResult:
        """
        Folds a scanned folder into the pool. Must run on the GUI thread.

        `scanned` is the whole result of the worker's read_pool_folder, its
        DirectoryIndex included, so nothing here touches the disk. The keyword
        arguments are what this integration asks of it -- the scan itself
        always covers the whole folder.

        Everything here mutates the project, so it is kept apart from the scan
        (io_modules.scan_cache.read_pool_folder) rather than being done in the
        worker. Returns an IntegrateResult:
        how many runs the pool actually gained (a folder already in the pool
        adds nothing and is re-scanned in place instead of duplicated), whether
        this was a folder new to the pool, and the counts the shell logs.

        `admission` is which of the scanned files enter the pool
        (`resolve_admitted_files`). The scan itself always covers the folder,
        because the folder cache is written per folder and reading one file out
        of it costs the same as reading all of them; what changes is which of
        the results enter the pool. The default is the whole folder, which is
        what an explicit "Add folder" asks for and what therefore overrides an
        earlier removal.

        `source_amplitudes` maps a file path to the Source amplitude the user
        just answered for it; it is written onto the file's source entry, over
        any earlier answer, before the project's answers are laid over the runs.
        `import_templates` maps a file path to the Import template (a name the
        project holds a copy of) the Add assigned to it; written the same way.

        The scan's Unreadable files replace what the folder's previous scan
        left, are never admitted to the pool and never reach the project.

        What the project records is judged as it was before this call, because
        registering the folder below gives every file an entry and would
        otherwise make every file of a Refresh look new.
        """
        if not directory_path:
            return IntegrateResult(0, False, directory_path, 0)
        runs_list, schema_master, index = scanned.runs, scanned.schema, scanned.index

        # A folder already in the pool keeps the spelling it was first added
        # under, so the settings, the project root and the tree all name it
        # the same way however it arrived this time.
        directory_path = self.pool_keys().get(canonical_path(directory_path), directory_path)

        # Only an explicit "Add folder" moves the last-viewed folder and the
        # startup pointer (the shell does that off is_new_folder). A background
        # re-scan of folders already in the pool (project open, folder watcher)
        # must not.
        is_new_folder = canonical_path(directory_path) not in self.pool_keys()
        session = self.project_session
        # Taken from the folders this scan resolved, not from whatever snapshot
        # the session last held: right after a project is opened that one is
        # empty, and every file would look unknown and be admitted.
        known_before = session.refresh_source_location(index.root_directories).entries_by_path

        # Register the folder with the project as well. On an Untitled project
        # this costs nothing and is not treated as unsaved work -- the folder is
        # recovered from the setting on the next start -- but it means the
        # sources, and any metadata the user goes on to type, are already in
        # place if they later save.
        session.add_data_directory(directory_path, index=index)

        # The folder cache reports what the files say; the project restates what
        # the user decided about them. Applying the corrections here, on every
        # load, is what lets the cache stay purely derived and deletable.
        location = session.source_location
        for path, source_amplitude in (source_amplitudes or {}).items():
            entry = location.entry_for_path(path)
            if entry is not None:
                session.set_source_amplitude(entry.id, source_amplitude)
        for path, import_template in (import_templates or {}).items():
            entry = location.entry_for_path(path)
            if entry is not None:
                session.set_import_template(entry.id, import_template)
        session.apply_source_assignments(runs_list)

        # The reverse direction: the scan just re-read each run's Level 1/2
        # metadata, and the project keeps its own copy so the Compare/Filter
        # tab can see it without this data root being mounted.
        synced = session.sync_source_metadata(runs_list)

        key = canonical_path(directory_path)

        # A re-scan of a folder already in the pool replaces its runs rather
        # than piling a second copy of every file on top of the first. Keyed by
        # folder rather than by file so a measurement deleted since the last
        # scan disappears from the pool instead of lingering as a phantom.
        incoming = {canonical_path(run.file_path): run for run in runs_list}
        kept = [run for run in self.loaded_runs
                if canonical_path(os.path.dirname(run.file_path)) != key]
        already_here = {canonical_path(run.file_path) for run in self.loaded_runs
                        if canonical_path(os.path.dirname(run.file_path)) == key}

        admitted = resolve_admitted_files(
            admission, already_here, {path: entry.in_pool for path, entry in known_before.items()},
            set(incoming))
        incoming = {path: run for path, run in incoming.items() if path in admitted}

        gained = len(incoming) - len(already_here)

        # A measurement the pool holds whose file is no longer on disk stays in
        # the pool, a Missing measurement once the check after this scan has
        # run. Dropping it here was the one path that made
        # "Locate missing file..." unreachable for exactly the files it exists
        # for: the row vanished without a word, and came back struck through
        # only after the project was reopened.
        present_paths = {canonical_path(path) for path in index.file_listing}
        vanished = [run for run in self.loaded_runs
                    if canonical_path(os.path.dirname(run.file_path)) == key
                    and canonical_path(run.file_path) not in incoming
                    and canonical_path(run.file_path) not in present_paths]

        folder_runs = vanished + list(incoming.values())
        self._set_runs(kept + folder_runs)

        # Only what this scan read and the pool admitted: a vanished run was
        # not read, a run outside `incoming` is not in the pool.
        read_problems = ReadProblems.from_scan(scanned.unreadable, incoming.values())
        read_problems_changed = read_problems != self._read_problems.get(key, ReadProblems())
        if read_problems:
            self._read_problems[key] = read_problems
        else:
            self._read_problems.pop(key, None)

        # Appending unconditionally meant a folder whose measurements the user
        # had all removed came back on the next refresh -- with no runs, but
        # with its metadata columns, and so with filter facets that can never
        # match anything. Kept in the spelling it arrived in, not the canonical
        # lower-case form used for comparisons: this list is handed on to
        # add_data_directory and shown to the user, and a folder registered
        # twice under two spellings is two data roots for one folder.
        if key in self._contributing_folders():
            if key not in self.pool_keys():
                self.pool_directories.append(directory_path)
            # An empty scan (folder unmounted, files deleted) must not wipe the
            # columns the runs still standing in the tree belong to.
            if schema_master or key not in self._schema_baselines:
                self._schema_baselines[key] = dict(schema_master or {})
        else:
            self._forget_pool_directory(key)

        # Pool membership is a decision, so it is recorded in the project and
        # survives a reload -- otherwise a file taken out of the pool, or one
        # never picked out of a folder in the first place, would be back the
        # next time the project was opened. Both directions are written: a
        # scan sees every file in the folder, and the ones it did not admit
        # are as much a statement as the ones it did.
        scanned_paths = {canonical_path(run.file_path) for run in runs_list}
        session.set_pool_membership(incoming.keys(), True)
        session.set_pool_membership(scanned_paths - set(incoming), False)
        self._merged_schema = None

        # Taken here, with the runs in the pool, so a curve is re-pointed at
        # the run's own spelling of its path -- the one a Refresh lands with.
        lookup = self.source_lookup()
        moved_runs = {old: lookup[new] for old, new in session.take_source_moves(lookup).items()}

        return IntegrateResult(
            gained=max(gained, 0),
            is_new_folder=is_new_folder,
            stored_path=directory_path,
            metadata_synced=synced,
            read_problems=read_problems,
            read_problems_changed=read_problems_changed,
            entered=tuple(run.file_path for path, run in incoming.items()
                          if path not in already_here),
            admitted=tuple(run.file_path for run in incoming.values()),
            moved_runs=moved_runs,
        )

    def _contributing_folders(self) -> set:
        """
        The canonical keys of the folders that contribute to the pool: those
        holding a run the pool has or an Unreadable file. A folder is in the
        pool exactly as long as it is one of these; a scan and the
        removal of measurements both ask here, so the two cannot drift apart.
        An Unreadable file counts because it keeps its Pool membership: drop
        its folder and the next open of the project brings the folder back.
        """
        folders = {canonical_path(os.path.dirname(run.file_path)) for run in self.loaded_runs}
        return folders | {key for key, problems in self._read_problems.items() if problems.unreadable}

    def _forget_pool_directory(self, key: str) -> None:
        """
        Drops a folder from the pool, columns and all.

        One method rather than the pair spelled out at each call site: a folder
        that leaves pool_directories but keeps its entry in _schema_baselines
        still contributes metadata columns, so the filter panel keeps offering
        facets from a folder that is no longer in the pool and can never match
        anything. Three call sites had to remember both halves; now none do.
        """
        stored = self.pool_keys().get(key)
        if stored is not None:
            self.pool_directories.remove(stored)
        self._schema_baselines.pop(key, None)
        self._read_problems.pop(key, None)

    def pool_keys(self) -> dict:
        """
        The pool's folders, canonical form to the spelling they are stored in.

        Windows takes both separators and ignores case, so the same folder
        arrives spelled several ways; comparisons go through the canonical
        form and everything handed onward uses the original.
        """
        return {canonical_path(directory): directory for directory in self.pool_directories}

    def remove_pool_directory(self, directory_path: str) -> int:
        """
        Drops a folder's measurements from the pool.

        The folder stays registered with the project: its sources carry the
        user's metadata and test-setup assignments, and every
        result set already computed refers to them by id. Removing the entries
        would orphan all of that to save a few kilobytes of JSON. What goes is
        the in-memory working set and the folder's columns from the merged
        schema. Returns how many runs were dropped.
        """
        key = canonical_path(directory_path)
        stored = self.pool_keys().get(key)
        if stored is None:
            return 0

        before = len(self.loaded_runs)
        # Cleared per source path rather than per loaded run: a folder can hold
        # files the user never admitted, and those carry in_pool too. Left True, the next
        # refresh of this folder would admit them back.
        leaving = [path for path in self.project_session.source_location.entries_by_path
                   if canonical_path(os.path.dirname(path)) == key]
        self._set_runs([run for run in self._runs
                        if canonical_path(os.path.dirname(run.file_path)) != key])
        self.project_session.set_pool_membership(leaving, False)
        self._forget_pool_directory(key)
        self._merged_schema = None
        return before - len(self.loaded_runs)

    def remove_pool_runs(self, file_paths) -> int:
        """
        Drops individual measurements from the pool.

        A folder left with nothing in it goes too, along with its columns: a
        schema still offering fields from a folder the user has emptied would
        put facets in the filter panel that can never match anything. A folder
        still holding an Unreadable file stays (_contributing_folders).
        """
        targets = {canonical_path(path) for path in file_paths}
        if not targets:
            return 0

        before = len(self.loaded_runs)
        self._set_runs([run for run in self._runs
                        if canonical_path(run.file_path) not in targets])
        self.project_session.set_pool_membership(targets, False)

        still_used = self._contributing_folders()
        for key in list(self.pool_keys()):
            if key in still_used:
                continue
            self._forget_pool_directory(key)

        self._merged_schema = None
        return before - len(self.loaded_runs)

    def clear_pool(self) -> None:
        """Empties the pool in memory -- runs, folders, read problems, schema -- leaving the project untouched."""
        self._set_runs(())
        self.pool_directories = []
        self._schema_baselines = {}
        self._read_problems = {}
        self._missing = frozenset()
        self._merged_schema = None

    def restore_pool_from_project(self) -> List[str]:
        """
        Fills the pool from what the project already stored, touching no file.

        What an opened project shows before the background scan has run. The
        entries are the same shape a scan produces, so the tree, the filters
        and the drag-and-drop router cannot tell which they are looking at --
        the scan simply replaces them folder by folder as it lands. Returns the
        folders recovered, so the shell can fall back active_directory onto one
        of them when the browser has nothing to point at.
        """
        from io_modules.metadata_schema import generate_baseline_schema_master

        self.clear_pool()
        session = self.project_session
        # install_project_file leaves the path <-> entry snapshot empty; until the
        # first scan lands, pool-membership edits need it.
        session.refresh_source_location(read_root_directories(session.path, session.project.data_roots))
        restored = []
        for directory, runs in runs_by_directory(session.project, session.path).items():
            self.pool_directories.append(directory)
            self._schema_baselines[canonical_path(directory)] = generate_baseline_schema_master(runs)
            restored.extend(runs)

        self._set_runs(restored)
        self._merged_schema = None
        return list(self.pool_directories)

    def schema(self) -> MergedSchema:
        """
        Return the merged metadata schema and detected conflicts.

        Lazily derived on first access and cached until the pool's membership,
        baselines, or project schema change.
        """
        if self._merged_schema is None:
            self._merged_schema = self._derive_merged_schema()
        return self._merged_schema

    def _derive_merged_schema(self) -> MergedSchema:
        """
        Re-derives the merged schema from every folder currently in the pool.

        Done wholesale rather than incrementally because removing a folder has
        to take its columns with it, which an accumulating merge cannot do.
        """
        # Relevance is judged against the runs in the pool, not per folder: a
        # folder baseline (and the folder cache it comes from) only ever gains
        # fields, so it may still list one no remaining run carries.
        relevant_baselines = {key: resolve_relevant_schema(base, self.loaded_runs)
                              for key, base in self._schema_baselines.items()}
        baseline = merge_schema_baselines(relevant_baselines)
        master = merge_schema_master(
            baseline, self.project_session.project.metadata_schema
        )

        value_types = {}
        for key in relevant_baselines:
            runs_here = [run for run in self.loaded_runs
                         if canonical_path(os.path.dirname(run.file_path)) == key]
            value_types[key] = collect_metadata_value_types(runs_here)

        # Conflicts are keyed by folder and the dialog shows that key's basename
        # to the user, so the canonical (lower-cased) form would name the folder
        # back at them in a spelling it does not have on disk.
        spellings = self.pool_keys()
        conflicts = detect_schema_conflicts(
            {spellings.get(key, key): base for key, base in relevant_baselines.items()},
            {spellings.get(key, key): types for key, types in value_types.items()},
        )

        # The merged schema is the first point where a field's kind is settled
        # (inference unioned across folders, then the user's overrides on top),
        # so typed metadata is parsed from here -- see
        # ProjectSession.sync_parsed_metadata.
        self.project_session.sync_parsed_metadata(master)
        return MergedSchema(master=master, conflicts=conflicts, baseline=baseline)

    def update_project_schema(self, finalized_schema: dict) -> None:
        """
        Update the project's metadata schema and invalidate the merged schema cache.
        """
        self.project_session.set_metadata_schema(finalized_schema)
        self._merged_schema = None

    def has_data(self) -> bool:
        return len(self.loaded_runs) > 0
