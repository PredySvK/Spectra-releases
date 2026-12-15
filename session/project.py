# =====================================================================
# FILE: session/project.py
# =====================================================================
"""
The open project, as the running application sees it.

The application always has a project. On startup it is an unsaved "Untitled"
one, exactly like a spreadsheet opening on Book1: real enough to browse data,
plot it and tune an FFT against, but with no file behind it yet. A path is
only demanded when the user does something that cannot be reconstructed by
re-scanning a folder -- editing metadata, correcting a unit, or computing a
result set.

Lives in session/ because it answers "what is open and how does it change over
time", not "how is it read from or written to disk" -- that part is delegated
to io_modules/project_store. It stays free of Qt so the lifecycle rules below
can be tested without starting a GUI; the file dialog is injected as a
callback instead.

Where things are, in file order:

- `view_state` keys and the callback types the GUI plugs in (`PathProvider`,
  `CacheAdopter`, `OpenTabsCapture`, `SavedListener`, ...).
- `ProjectSession` -- the class docstring holds the View/Work change rule.
  Its sections (marked `# ---- <name>`):
  - state -- `project`, `path`, the source-location snapshot and moves,
    `set_*` plug-ins for the GUI callbacks, dirty flag (`mark_work_changed`,
    `mark_view_changed`), X axis unit, Filter panel state and cards,
    acknowledged schema conflicts.
  - lifecycle -- `new_project`, `read_project_file` / `install_project_file`
    (open), `save`, `save_edit`, `save_as`, `ensure_saved`, and the write
    itself (`_write`, `_finish_write`, Tab cache clean-up).
  - data folders, metadata (schema, channel pairs), Import templates (the
    project's copies), measurement selections, block-diagram workflows (with
    in-memory undo/redo).
  - `cache_finder`, `entry_cache_finder` -- the result-set lookup handed to a
    worker thread.
- Mixed in from sibling modules: `session.project_folder` (Save As copy of the
  project folder), `session.result_sets`, `session.source_entries`.
"""

import logging
import os
from dataclasses import dataclass, field, replace
from typing import Callable, Container, Dict, List, Mapping, Optional, Sequence, Tuple

from core.axis_projections import X_AXIS_NATIVE, X_AXIS_UNITS
from core.measurement_selection import MeasurementSelection
from core.models import ChannelIdentity
from core.project_model import DataRoot, NVHProject
from core.workflow_graph import Workflow
from selection.measurement_selection import WHOLE_POOL_SELECTION_NAME
from io_modules.project_store import (
    DirectoryIndex,
    IndexReport,
    index_root_listing,
    load_project,
    reanchor_roots,
    reconcile_root,
    resolve_root,
    save_project,
    tab_cache_folder,
)
from core.import_template import ImportTemplate
from io_modules.import_template import (
    install_project_templates, resolve_installed_template, resolve_installed_templates,
)
from io_modules.tab_cache import remove_unreferenced_tab_cache_files
from .tab_cache import build_referenced_tab_cache_names
from session.project_folder import ProjectFolderMixin, ProjectFolderCopy
from session.result_sets import ResultSetsMixin, prune_unknown_result_sets
from session.source_entries import SourceEntriesMixin
from session.source_location import SourceLocation, build_source_location, resolve_moved_entries
from session.trace_filter import BUILTIN_GLOBAL_ID, BUILTIN_LOCAL_ID

UNTITLED_NAME = "Untitled"

# view_state keys (core.project_model.NVHProject.view_state). The global X axis
# unit (issue #459); the Filter panel's switches, Global values and active card
# (ticket #178); which schema conflicts the user has already been shown.
X_AXIS_UNIT_KEY = "x_axis_unit"
FILTER_STATE_KEY = "compare_filters"
# Kept in view_state rather than beside the field's own settings in
# metadata_schema: the metadata editor rewrites that dict wholesale from what it
# was given, which would drop an extra key it knows nothing about and make the
# conflict dialog reappear after every visit to the editor.
ACKNOWLEDGED_KEY = "acknowledged_schema_conflicts"

# Supplied by the GUI when a path is needed; returns a chosen path or None if
# the user cancelled. Injected so this module never imports a file dialog.
PathProvider = Callable[[], Optional[str]]

# Injected by the GUI window to run scan-cache adoption asynchronously (via
# QtJobRunner) rather than copying files synchronously on the GUI thread.
CacheAdopter = Callable[[str, Sequence[DataRoot]], None]

# Supplied by the GUI: the recipe of every open graph, as TabSpec dicts. Called
# right before every write, so each way of saving keeps the current tabs.
OpenTabsCapture = Callable[[], List[Dict]]

# Supplied by the GUI: called after every successful write, whichever path
# triggered it, so the window title, recent list and file claim catch up.
SavedListener = Callable[[], None]

# Supplied by the GUI: called when the project steps from saved to unsaved, so
# the window title gains its "*" right away (#887). The step back is a write
# and reaches the window through SavedListener.
DirtyListener = Callable[[], None]

# Supplied by the GUI: where a step after a successful write reports that it
# failed (the log). The save itself still succeeded.
SaveWarningLog = Callable[[str], None]


@dataclass
class _WorkflowHistory:
    snapshots: List[Workflow] = field(default_factory=list)
    cursor: int = -1


class ProjectSession(ProjectFolderMixin, ResultSetsMixin, SourceEntriesMixin):
    """
    Holds the open project, where it is stored, and whether it needs saving.

    The unsaved-changes rule is the subtle part, because getting it wrong makes
    the application either nag or lose work:

      - Browsing, plotting and changing FFT settings never touch the project,
        so they can never mark it unsaved.
      - A View change (mark_view_changed) marks only a project that has a
        file: indexing a folder, the X axis unit, a checked filter value. On an
        Untitled project there is no stored state to be behind and the folder
        is recovered from the last-directory setting on the next start. This is
        what lets the user open the app, look at a folder and leave without
        being asked to save anything.
      - A Work change (mark_work_changed) always marks the project, Untitled or
        not: metadata edits, unit corrections, result sets, Filter cards, an
        open graph's recipe. These exist nowhere else, so losing them silently
        is not acceptable.

    Callers say which kind of change they made and never decide on their own
   .
    """

    def __init__(self, cache_adopter: Optional[CacheAdopter] = None):
        self._project = NVHProject(name=UNTITLED_NAME)
        self._path: Optional[str] = None
        self._dirty = False
        self._channel_pairs: List[Tuple[ChannelIdentity, ChannelIdentity]] = []
        self._cache_adopter = cache_adopter
        self._open_tabs_capture: Optional[OpenTabsCapture] = None
        self._saved_listener: Optional[SavedListener] = None
        self._dirty_listener: Optional[DirtyListener] = None
        self._save_warning_log: Optional[SaveWarningLog] = None
        self._workflow_history: Dict[str, _WorkflowHistory] = {}
        self._source_location = SourceLocation()
        # The canonical path a file left -> its entry's id, until the pool
        # holds the run of where it went (take_source_moves).
        self._source_moves: Dict[str, str] = {}

    # ---- state --------------------------------------------------------

    @property
    def project(self) -> NVHProject:
        return self._project

    @property
    def path(self) -> Optional[str]:
        return self._path

    @property
    def source_location(self) -> SourceLocation:
        """Memory-only path <-> entry lookup; current as of the last refresh_source_location()."""
        return self._source_location

    def refresh_source_location(self, root_directories: Mapping[str, Optional[str]]) -> SourceLocation:
        """
        Rebuilds the snapshot from `root_directories` (read_root_directories(),
        taken off the GUI thread) and the project's current sources. Reads no disk.

        Every way a file of the project gets a new path ends here -- Locate
        (`relocate_source`) and a rename the index pass followed
        (`add_data_directory`) -- so this is where the move is noted, for
        `take_source_moves`.
        """
        before = self._source_location
        self._source_location = build_source_location(
            self._project.data_roots, self._project.sources, root_directories)
        self._source_moves.update(resolve_moved_entries(before, self._source_location))
        return self._source_location

    def take_source_moves(self, landed: Container[str]) -> Dict[str, str]:
        """
        The files of the project that moved, old canonical path -> new
        canonical path, of those whose new path is in `landed` (the pool's
        canonical paths): the open graphs' curves of the old path are the
        curves of the run at the new one (S63-1). Taken once; a move whose run
        has not landed yet waits for the next call. A file moved twice goes
        to where it is now, one that moved back is no move.
        """
        taken = {}
        for old_path, entry_id in list(self._source_moves.items()):
            new_path = self._source_location.path_for_entry(entry_id)
            if new_path == old_path:
                del self._source_moves[old_path]
            elif new_path is not None and new_path in landed:
                taken[old_path] = new_path
                del self._source_moves[old_path]
        return taken

    @property
    def has_file(self) -> bool:
        """Whether the project has ever been saved."""
        return self._path is not None

    @property
    def _saved_path(self) -> str:
        """The project file's path, where only a saved project can get (a caller error otherwise)."""
        if self._path is None:
            raise ValueError("Project has never been saved; a path is required.")
        return self._path

    @property
    def is_dirty(self) -> bool:
        return self._dirty

    def set_cache_adopter(self, adopter: Optional[CacheAdopter]) -> None:
        """
        Plugs in a background or custom strategy for adopting untitled scan caches.
        The GUI uses this to offload adoption onto QtJobRunner instead of copying
        files synchronously on the GUI thread during save_as (audit 02, S6/6.3).
        """
        self._cache_adopter = adopter

    def set_open_tabs_capture(self, capture: Optional[OpenTabsCapture]) -> None:
        """
        Plugs in the GUI's read of the open graphs. Every write calls it first,
        so Save, a committed result set and a save_edit all store the tabs as
        they are now -- not as they were at the last explicit Save (#654).
        """
        self._open_tabs_capture = capture

    def set_saved_listener(self, listener: Optional[SavedListener]) -> None:
        """Plugs in what the window does after every successful write."""
        self._saved_listener = listener

    def set_dirty_listener(self, listener: Optional[DirtyListener]) -> None:
        """Plugs in what the window does when the project goes unsaved."""
        self._dirty_listener = listener

    def set_save_warning_log(self, log: Optional[SaveWarningLog]) -> None:
        """Plugs in where a failed step after a successful write is reported."""
        self._save_warning_log = log

    @property
    def display_name(self) -> str:
        """Window-title form: the project name, marked when unsaved."""
        base = self._project.name or UNTITLED_NAME
        return f"{base}*" if self._dirty else base

    def mark_work_changed(self) -> None:
        """
        Records a Work change: one that exists nowhere but in the project.

        Applies to an Untitled project too, so that work is not lost on close.
        """
        self._mark_dirty()

    def mark_view_changed(self) -> None:
        """
        Records a View change: how the data is being looked at.

        Only meaningful once the project has a file: on an Untitled one there
        is nothing stored to be behind, so it never prompts.
        """
        if self.has_file:
            self._mark_dirty()

    def _mark_dirty(self) -> None:
        """
        Sets the flag and tells the dirty listener -- only on the step into
        unsaved, not on every further edit.

        The listener only redraws the title, so whatever it raises is logged
        and the change that called it stands.
        """
        if self._dirty:
            return
        self._dirty = True
        if self._dirty_listener is None:
            return
        try:
            self._dirty_listener()
        except Exception as error:      # noqa: BLE001 -- the edit must not fail on the title
            logging.getLogger(__name__).warning(
                "The project has unsaved changes, but the window "
                "could not show it: %s", error)

    @property
    def x_axis_unit(self) -> str:
        """The project's global X axis unit (issue #459), one of
        core.axis_projections.X_AXIS_UNITS; native when unset or unknown."""
        value = self._project.view_state.get(X_AXIS_UNIT_KEY, X_AXIS_NATIVE)
        return value if value in X_AXIS_UNITS else X_AXIS_NATIVE

    def set_x_axis_unit(self, x_axis_unit: str) -> None:
        """Records the global X axis unit with the project. A View change."""
        if x_axis_unit not in X_AXIS_UNITS:
            raise ValueError(f"Unknown X axis unit: {x_axis_unit!r}")
        if x_axis_unit == self.x_axis_unit:
            return
        self._project.view_state[X_AXIS_UNIT_KEY] = x_axis_unit
        self.mark_view_changed()

    @property
    def filter_state(self) -> Optional[Dict]:
        """The Filter panel's saved switches, Global values and active card."""
        return self._project.view_state.get(FILTER_STATE_KEY)

    def set_filter_state(self, snapshot: Dict, *, is_change: bool = True) -> None:
        """
        Records the Filter panel's state (session.trace_filter.
        build_filter_state_snapshot). A View change; `is_change=False` stores
        it without one -- picking another card's tab is a view choice the next
        Save keeps, not an edit. An unchanged snapshot is no change at all.
        """
        if self._project.view_state.get(FILTER_STATE_KEY) == snapshot:
            return
        self._project.view_state[FILTER_STATE_KEY] = snapshot
        if is_change:
            self.mark_view_changed()

    @property
    def filter_profiles(self) -> List[Dict]:
        """The user-added Filter cards' identities, as saved."""
        return [dict(profile) for profile in self._project.filter_profiles]

    def set_filter_profiles(self, profiles: Sequence[Dict], *, is_change: bool = True) -> None:
        """
        Records the user-added Filter cards, and forgets the configuration of
        every card no longer among them or the two builtins -- deleted, gone
        with its graph, or orphaned on open (#1153, ADR filter-card §1.369).
        A Work change when either differs, unless `is_change` is False: the
        tidy-up right after a project opens is no edit of the user's.
        """
        profiles = [dict(profile) for profile in profiles]
        existing = {BUILTIN_GLOBAL_ID, BUILTIN_LOCAL_ID}
        existing.update(profile["id"] for profile in profiles)
        configs_dropped = self._project.retain_filter_cards(existing)
        if profiles == self._project.filter_profiles and not configs_dropped:
            return
        self._project.filter_profiles = profiles
        if is_change:
            self.mark_work_changed()

    def filter_card_by_id(self, card_id: str):
        """One Filter card's stored configuration, or None while the card has
        never been configured."""
        return self._project.filter_card_by_id(card_id)

    def put_filter_card(self, card) -> None:
        """Stores one Filter card's configuration. A Work change."""
        self._project.put_filter_card(card)
        self.mark_work_changed()

    @property
    def acknowledged_schema_conflicts(self) -> List[str]:
        """Keys of the schema conflicts the user has already been shown."""
        return list(self._project.view_state.get(ACKNOWLEDGED_KEY) or [])

    def acknowledge_schema_conflicts(self, keys) -> None:
        """Remembers which schema conflicts the user has seen. A View change."""
        seen = set(self.acknowledged_schema_conflicts)
        seen.update(keys)
        if seen == set(self.acknowledged_schema_conflicts):
            return
        self._project.view_state[ACKNOWLEDGED_KEY] = sorted(seen)
        self.mark_view_changed()

    # ---- lifecycle ----------------------------------------------------

    def new_project(self, name: str = UNTITLED_NAME) -> NVHProject:
        """Replaces the open project by an empty, clean one without a file and returns it."""
        self._project = NVHProject(name=name)
        self._workflow_history.clear()
        self._channel_pairs = []
        self._path = None
        self._dirty = False
        self._source_location = SourceLocation()
        self._source_moves = {}
        self._install_import_templates()
        return self._project

    @staticmethod
    def read_project_file(project_path: str) -> NVHProject:
        """
        Reads a stored project without installing it: a file that cannot be
        read raises (OSError, ValueError, ProjectFormatError) and leaves the
        open project as it was -- the first step of a project swap (#771).
        """
        return load_project(project_path)

    def install_project_file(self, project_path: str, project: NVHProject, *,
                             may_write: bool) -> None:
        """
        Makes a project read by read_project_file the open one, clean.

        `may_write` says whether this process is the project's writer
        (mcp-gui-host §1.360 b.6): a window that is opening it is, a headless
        reader beside a window that holds it is not. Only the writer tidies
        the project's cache on open -- that tidy-up renames and deletes on
        disk, and a reader's would undo a change the writer is in the middle
        of (results §1.370).
        """
        self._project = project
        self._workflow_history.clear()
        self._channel_pairs = []
        self._path = os.path.abspath(project_path)
        self._dirty = False
        self._source_location = SourceLocation()
        self._source_moves = {}
        self._install_import_templates()
        if may_write:
            self._remove_unreferenced_tab_cache()
            self._recover_cache_leftovers()

    def save(self) -> str:
        """
        Saves to the existing path. Use save_as() when there is none yet.

        Raises only when the project file was not written; a step after the
        write that fails is a warning.
        """
        self._write()
        self._finish_write(self._remove_unreferenced_tab_cache)
        return self._saved_path

    def _write(self) -> None:
        """
        Writes the project to its path, current tabs included -- the point a
        save is committed at. Runs nothing after the write: the
        caller rolls back its own unit if this raises and calls
        `_finish_write` once it has succeeded.
        """
        if self._path is None:
            raise ValueError("Project has never been saved; a path is required.")
        self._capture_open_tabs()
        # A tab never names a result set the project no longer has (#1149):
        # a reopened tab still landing keeps its saved ids, and headless has
        # no window to unload a deleted set from.
        self._project.open_tabs = prune_unknown_result_sets(
            self._project.open_tabs, {rs.id for rs in self._project.result_sets})
        save_project(self._project, self._path)
        self._dirty = False

    def _finish_write(self, *steps: Callable[[], None]) -> None:
        """
        Runs what follows a committed write -- `steps`, then the saved listener
        -- each on its own.

        The project file is on disk by now, so nothing here may undo it or
        turn the save into a failure: whatever a step raises goes to the save
        warning log and the next step still runs. Every step is something the
        program can rebuild (an index, a cache, the window), never the only
        copy of anything.
        """
        for step in (*steps, self._saved_listener):
            if step is None:
                continue
            try:
                step()
            except Exception as error:      # noqa: BLE001 -- the boundary itself
                self._report_save_warning(error)

    def _report_save_warning(self, error: Exception) -> None:
        message = f"WARNING: The project was saved, but a step after the save failed: {error}"
        if self._save_warning_log is not None:
            self._save_warning_log(message)
        else:
            logging.getLogger(__name__).warning(message)

    def _remove_unreferenced_tab_cache(self) -> None:
        """
        Deletes the Tab cache files the saved project no longer names:
        a closed tab, a removed curve, a result a newer Save replaced, or a file a
        crash or a "Don't save" left behind. Runs right after open and after
        every write, on the GUI thread: it only unlinks a handful of small
        files in one folder the project owns, and the deletion never raises,
        so a clean-up problem cannot fail a Save. Never touches anything
        outside `cache/tabs/`.
        """
        remove_unreferenced_tab_cache_files(
            tab_cache_folder(self._saved_path),
            build_referenced_tab_cache_names(self._project.open_tabs))

    def current_open_tabs(self) -> List[Dict]:
        """The open graphs as they are now (`TabSpec.to_dict()` each), without writing them anywhere."""
        if self._open_tabs_capture is not None:
            return [dict(spec) for spec in self._open_tabs_capture()]
        return [dict(spec) for spec in self._project.open_tabs]

    def _capture_open_tabs(self) -> None:
        if self._open_tabs_capture is not None:
            self._project.open_tabs = list(self._open_tabs_capture())

    def save_edit(self, edit: Callable[[], None]) -> bool:
        """
        Applies an edit worth keeping and saves it -- but only when it is the
        sole unsaved change.

        A save writes the whole project, so saving over other unsaved edits
        would commit ones the user may still mean to discard at close, and
        clear the flag that would have asked (#337, #424). In that case the
        edit just joins them and goes to disk with the user's next save.

        Returns True when the project was written. A failed save raises
        OSError or ValueError with the edit still applied and marked unsaved.
        """
        had_other_unsaved_edits = self._dirty
        edit()
        self.mark_work_changed()
        if had_other_unsaved_edits:
            return False
        self.save()
        return True

    def save_as(self, project_path: str,
                folder_copy: Optional[ProjectFolderCopy] = None) -> str:
        """
        Saves to a new location, re-expressing the data roots against it.

        The re-anchoring is not cosmetic. Roots added before the project had a
        file carry no relative path at all, and a Save As into a different
        folder invalidates the ones that do -- in both cases the project would
        reopen unable to find any of its measurements.

        Result sets are the same problem one level down: they live in the
        folder's `cache/`. A move into another folder with result sets needs
        `folder_copy` -- a plan from `build_project_folder_copy` whose copies
        have already been made -- or it is refused, and so is a folder that
        already holds another project.

        All or nothing up to the write: anything that fails before the project
        file is on disk puts the session back and raises. Nothing after it
        raises or is undone.
        """
        was_untitled = self._path is None
        new_path = os.path.abspath(project_path)
        self._refuse_shared_folder(new_path)
        old_path = self._path
        old_name = self._project.name
        root_snapshot = [
            (root, root.relpath, root.absolute_fallback)
            for root in self._project.data_roots
        ]
        result_set_snapshot = self._apply_project_folder_copy(new_path, folder_copy)

        try:
            reanchor_roots(self._project, self._path, new_path)
            self._path = new_path
            if self._project.name == UNTITLED_NAME:
                self._project.name = os.path.splitext(os.path.basename(new_path))[0]
            self._write()
        except Exception:
            self._path = old_path
            self._project.name = old_name
            for root, relpath, absolute_fallback in root_snapshot:
                root.relpath = relpath
                root.absolute_fallback = absolute_fallback
            self._restore_result_sets(result_set_snapshot)
            raise

        after_write = []
        if folder_copy is not None and folder_copy.copies:
            after_write.append(self._write_cache_index)
        if was_untitled:
            after_write.append(self._carry_untitled_scan_caches)
        self._finish_write(*after_write)
        return new_path

    def ensure_saved(self, path_provider: PathProvider) -> bool:
        """
        Guarantees the project has a file, asking for one if it does not.

        The gate in front of anything that needs somewhere to put results or
        that records a decision worth keeping -- the metadata editor and the
        batch processor both call this first. Returns False when the user
        declines to choose a path, in which case the caller must not proceed.

        The dialog arrives as a callback so this module stays free of Qt.
        """
        if self.has_file:
            return True

        chosen = path_provider()
        if not chosen:
            return False

        self.save_as(chosen)
        return True

    # ---- data folders -------------------------------------------------

    def add_data_directory(self, directory: str, label: str = "",
                           *, index: DirectoryIndex) -> IndexReport:
        """
        Registers a folder with the project and indexes what is in it.

        Works on an Untitled project, which is the ordinary path: open the
        application, point it at a folder, start looking. Nothing is written
        to disk here.

        `index` is the folder as a worker read it, so nothing here touches
        the disk.
        """
        root, reconciled = reconcile_root(
            self._project, self._path, directory, label,
            root_directories=index.root_directories)
        report = index_root_listing(self._project, root, directory, index.file_listing)
        self.refresh_source_location(index.root_directories)
        if reconciled or report.changed:
            self.mark_view_changed()
        return report

    def resolved_directories(self) -> List[str]:
        """Every data folder that currently exists, in project order."""
        found = (resolve_root(self._path, root) for root in self._project.data_roots)
        return [directory for directory in found if directory]

    # ---- metadata -----------------------------------------------------

    def set_metadata_schema(self, schema: Dict) -> None:
        """
        Stores which metadata fields are shown and what they are called.

        Kept in the project rather than the folder cache: the cache is derived
        from the measurement files and may be deleted to force a re-scan, which
        would take the user's labels and visibility choices with it.
        """
        self._project.metadata_schema = dict(schema)
        self.mark_work_changed()

    @property
    def channel_pairs(self) -> List[Tuple[ChannelIdentity, ChannelIdentity]]:
        """Channel identity pairs read from channel_pairing.xlsx (#511); not part of the project file."""
        return list(self._channel_pairs)

    def set_channel_pairs(self, channel_pairs) -> None:
        self._channel_pairs = [tuple(pair) for pair in channel_pairs]

    # ---- Import templates (the project's copies) ----------------------

    def resolve_import_templates(self) -> Mapping[str, ImportTemplate]:
        """The project's copies of Import templates by name, as its readers use them (a snapshot; do not edit)."""
        return resolve_installed_templates()

    def resolve_import_template(self, name: str) -> Optional[ImportTemplate]:
        """The project's copy of the Import template of this name, None when it holds none (or cannot read it)."""
        return resolve_installed_template(name)

    def _install_import_templates(self) -> None:
        """Hands the project's copies to the readers (import-template §1.233): after every change of the copies."""
        install_project_templates(self._project.import_templates)

    def adopt_import_template(self, template) -> bool:
        """
        Gives the project its own copy of an Import template, so its sources
        read from the copy and never from the built-in or the library.

        A copy the project already holds under the name stays: a library change
        reaches a project only when the user confirms replacing the copy
        (`replace_import_template`). Returns whether a copy was added (a Work
        change).
        """
        if template.name in self._project.import_templates:
            return False
        self._project.import_templates[template.name] = template.to_dict()
        self._install_import_templates()
        self.mark_work_changed()
        return True

    def replace_import_template(self, template) -> bool:
        """
        Replaces the project's copy of the Import template of this name by an
        edited one -- the user's confirmed edit of the copy, never a library
        change on its own. Returns whether the copy changed (a Work change);
        the files it reads are re-read by the caller.
        """
        copy = template.to_dict()
        if self._project.import_templates.get(template.name) == copy:
            return False
        self._project.import_templates[template.name] = copy
        self._install_import_templates()
        self.mark_work_changed()
        return True

    # ---- measurement selections -----------------------------

    def selections(self) -> List[MeasurementSelection]:
        """Every named selection stored in this project, in stored order."""
        return list(self._project.selections)

    def find_selection(self, name: str) -> Optional[MeasurementSelection]:
        """The stored selection of this name, or None."""
        return self._project.selection_by_name(name)

    def save_selection(self, selection: MeasurementSelection) -> MeasurementSelection:
        """
        Stores a named selection, replacing one of the same name.

        A Work change -- unlike the checked filter values, a View change kept
        in view_state so that merely looking around does not make an Untitled
        project unsaved.
        """
        if not selection.name:
            raise ValueError("A stored selection needs a name -- it is how a recipe refers to it.")
        if selection.name == WHOLE_POOL_SELECTION_NAME:
            raise ValueError(
                f"'{WHOLE_POOL_SELECTION_NAME}' is reserved for the whole Data Pool -- "
                "pick another name for a stored selection."
            )
        stored = self._project.put_selection(selection)
        self.mark_work_changed()
        return stored

    def remove_selection(self, name: str) -> bool:
        """Removes the stored selection of this name; True (and a Work change) when there was one."""
        removed = self._project.remove_selection(name)
        if removed:
            self.mark_work_changed()
        return removed

    def workflows_using_selection(self, name: str) -> List[str]:
        """Names of the workflows whose Input block refers to selection `name`."""
        return [workflow.name for workflow in self._project.workflows
                if any(block.is_input and block.input and block.input.selection_name == name
                       for block in workflow.blocks)]

    def rename_selection(self, old_name: str, new_name: str) -> None:
        """
        Renames a selection in place and, in the same step, the `selection_name`
        of every Input block that refers to it -- a workflow names its selection
        by string, so renaming only the selection would orphan them (#463).
        """
        selection = self._project.selection_by_name(old_name)
        if selection is None:
            raise KeyError(old_name)
        if not new_name:
            raise ValueError("A stored selection needs a name -- it is how a recipe refers to it.")
        if new_name == WHOLE_POOL_SELECTION_NAME:
            raise ValueError(f"'{WHOLE_POOL_SELECTION_NAME}' is reserved for the whole Data Pool.")
        if new_name != old_name and self._project.selection_by_name(new_name) is not None:
            raise ValueError(f"A selection named '{new_name}' already exists.")
        index = self._project.selections.index(selection)
        self._project.selections[index] = replace(selection, name=new_name)
        def rename_input(workflow: Workflow) -> Workflow:
            blocks = tuple(
                replace(block, input=replace(block.input, selection_name=new_name))
                if block.is_input and block.input and block.input.selection_name == old_name else block
                for block in workflow.blocks)
            return replace(workflow, blocks=blocks) if blocks != workflow.blocks else workflow

        for workflow in list(self._project.workflows):
            self._project.put_workflow(rename_input(workflow))
        # Selection renames are project edits, not canvas undo steps. Rebase
        # snapshots so undo cannot resurrect the selection's obsolete name.
        for history in self._workflow_history.values():
            history.snapshots = [rename_input(snapshot) for snapshot in history.snapshots]
        self.mark_work_changed()

    # ---- block-diagram workflows ----------------------------

    def workflows(self) -> List[Workflow]:
        """Every workflow stored in this project, in stored order."""
        return list(self._project.workflows)

    def find_workflow(self, name: str) -> Optional[Workflow]:
        """The stored workflow of this name, or None."""
        return self._project.workflow_by_name(name)

    def save_workflow(self, workflow: Workflow, *, record_history: bool = True) -> Workflow:
        """
        Stores a named workflow, replacing one of the same name.

        A project decision -- it marks the project dirty -- exactly like
        save_selection, and for the same reason: it is analysis intent the user
        authored, not a view they merely scrolled to.

        Each distinct edit records an in-memory snapshot for this workflow.
        Undo/redo uses the same save path with recording disabled; history is
        discarded when opening another project, never serialized to disk.
        """
        if not workflow.name:
            raise ValueError("A stored workflow needs a name -- it is how a run refers to it.")
        previous = self.find_workflow(workflow.name)
        if record_history:
            history = self._workflow_history.setdefault(workflow.name, _WorkflowHistory())
            snapshots = history.snapshots
            if not snapshots and previous is not None:
                snapshots.append(previous)
                history.cursor = 0
            cursor = history.cursor
            if cursor < 0 or snapshots[cursor] != workflow:
                del snapshots[cursor + 1:]
                snapshots.append(workflow)
                history.cursor = len(snapshots) - 1
        stored = self._project.put_workflow(workflow)
        self.mark_work_changed()
        return stored

    def can_undo_workflow(self, name: str) -> bool:
        """Whether this workflow has an earlier in-memory snapshot."""
        history = self._workflow_history.get(name)
        return history is not None and history.cursor > 0

    def can_redo_workflow(self, name: str) -> bool:
        """Whether this workflow has a later in-memory snapshot."""
        history = self._workflow_history.get(name)
        return history is not None and history.cursor + 1 < len(history.snapshots)

    def undo_workflow(self, name: str) -> Optional[Workflow]:
        """Restore the preceding snapshot through the normal dirty save path."""
        return self._restore_workflow(name, -1) if self.can_undo_workflow(name) else None

    def redo_workflow(self, name: str) -> Optional[Workflow]:
        """Restore the next snapshot without recording another edit."""
        return self._restore_workflow(name, 1) if self.can_redo_workflow(name) else None

    def _restore_workflow(self, name: str, step: int) -> Workflow:
        history = self._workflow_history[name]
        cursor = history.cursor + step
        workflow = history.snapshots[cursor]
        stored = self.save_workflow(workflow, record_history=False)
        history.cursor = cursor
        return stored

    def remove_workflow(self, name: str) -> bool:
        """Removes the stored workflow and its undo history; True (and a Work change) when there was one."""
        removed = self._project.remove_workflow(name)
        if removed:
            self._workflow_history.pop(name, None)
            self.mark_work_changed()
        return removed

    def cache_finder(self) -> Callable:
        """
        The result-set lookup for a worker thread: "is this
        result already on disk?" for any block kind. The returned callable owns
        the project, its path and the path <-> entry snapshot as they are now,
        so the worker neither reads the disk to find the entry nor touches the
        live session. It returns a cache_lookup.CachedResult (where the channel lies, its
        block headers and the set they came from) or None on a miss (unknown source, no saved
        result set with matching settings, or a requested block not present),
        and never persists `cache/index.json`.

        See io_modules.result_cache.find_cached_result for what "matching" means.
        `channel_index` (the channel's ChannelMetadata.index) tells two
        same-named channels of one file apart; every caller that has the
        channel's metadata in hand should pass it.
        """
        by_entry, location = self.entry_cache_finder(), self._source_location

        def finder(absolute_path: str, channel_name: str, kind: str, live_params: Dict,
                   wanted_block_params: Optional[List[Dict]] = None,
                   channel_index: Optional[int] = None):
            entry = location.entry_for_path(absolute_path)
            if entry is None:
                return None
            return by_entry(entry, channel_name, kind, live_params, wanted_block_params, channel_index)

        return finder

    def entry_cache_finder(self) -> Callable:
        """
        `cache_finder` for a caller that holds the measurement's SourceEntry
        already rather than its path: a batch step, which runs on the copy of
        the entry its plan took (results §1.406). The same lookup, the same
        answers, and never persists `cache/index.json` either.
        """
        from io_modules.result_cache import find_cached_result

        project, project_path = self._project, self._path

        def finder(entry, channel_name: str, kind: str, live_params: Dict,
                   wanted_block_params: Optional[List[Dict]] = None,
                   channel_index: Optional[int] = None):
            return find_cached_result(project, project_path, entry, channel_name, kind,
                                      live_params, wanted_block_params,
                                      write_index=False, channel_index=channel_index)

        return finder
