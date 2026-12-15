# =====================================================================
# FILE: gui/handlers/data_pool.py
# =====================================================================
"""
The window's one owner of what the Data Pool holds: adding, re-reading and
removing measurements.

Adding is the one explorer action that can take minutes. A folder of hundred-
megabyte UNV files has to have every header read before the pool can list its
channels, so doing it inline would lock the window for exactly as long as the
user is most likely to think the application has died.

The run itself -- which folders are read, in what order, what each one does to
the pool, and what the whole thing adds up to -- is
`orchestration.data_pool.PoolIngestUseCase`, submitted through the QtJobRunner
as the work of the project's Job owner. What is left here is everything the use
case deliberately cannot do: the modal progress dialog, the Cancel button, the
application-shell effects of each folder, the redraw after every
change of the pool (`pool_changed`), the conflict dialog and the failure
popup. Editing an Import template -- from the misfit report or the project's copy -- is the same split: the wizard, the
consequence summary, the misfit report and the library question are dialogs
here, answering the use case's `IngestAskers`; their order, and the one run an
edit ends in, are the use case's.

One folder is one step, so a folder of large files would otherwise be a
single jump from 0 to 100 percent. The step is given a `progress_fn` (through
the job's `progress_keyword`) that the scan calls as it re-parses each stale
file; the QtJobRunner mirrors that onto `JobRecord.sub_done/sub_total` and the
dialog reads `record.percent`.

The two hazards of background work are the Job owner's
business rather than this module's: a second Add replaces the first, a New or
Open ends the project's owner and nothing of its runs lands, and Cancel stops
dispatching further folders and drops what the one in flight returns.

The modal progress dialog is deliberately still here rather than being left to
the status bar, and it stays. It is the one place in the application where the
user has just clicked something and cannot usefully do anything else until the
pool exists, so the window it blocks is not a window they wanted -- and a
folder of large files is exactly the case where a status-bar line is too quiet
to reassure someone who thinks the application has hung. A refresh nobody asked
for still gets no dialog (`quiet`); the modal one is only for the explicit
click.

All internal documentation strings and variable labels are standardly written
in English.
"""

import os

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QProgressDialog

from gui.job_owner import mark_stoppable_progress
from orchestration.data_pool import (
    EditedTemplate, IngestAskers, IngestRequest, MissingMeasurementCheck, PoolIngestUseCase,
)
from orchestration.job_owner import ProjectJobOwner


class DataPoolHandler(QObject):
    """
    Everything the window does to the Data Pool, and the one object that knows
    whether a scan is in flight.

    Long-lived rather than created per click: the progress dialog has to
    survive until the job reports back, and a handler that went out of scope
    the moment the action returned would take its own callbacks with it. It
    used to be cached on the main window for exactly that reason; the
    composition root owns it now (#240).

    Per-run state is the use case's business, not this object's: a replaced
    ingest's late-arriving folder never reaches `_on_finished` here, so the
    dialog and job id below always belong to the run currently on screen
    (audit 02, S3/3.1). The ingest and the Missing measurement check serve the
    project as opened: `start_project` builds them anew for the next one.

    `explorer_panel` arrives after construction: this handler has to exist
    before `UnvChannelExplorer`, which hands it down to the three panels that
    call it, while the panel it refreshes is that same explorer.

    Every change of the pool -- Add, Refresh, Remove, Locate, the Missing
    measurement check, a project's restore or swap, a Test setup assignment --
    ends in `pool_changed`, which redraws everything that reads the pool
    (§1.414). No action chooses its own redraw, so none can forget one.
    """

    def __init__(self, app_context, job_runner, parent_widget, *, read_folder=None,
                 project_jobs: ProjectJobOwner):
        super().__init__(parent_widget)
        self.app_context = app_context
        self.parent_widget = parent_widget
        self.explorer_panel = None
        self._on_schema_changed = None
        self._on_pool_changed = None
        # The progress the dialog reads (`job_changed`, `record`) and the
        # wizard's own work; the ingest runs through the project's Job owner.
        self.job_runner = job_runner
        # The window's one: the project swap replaces it for every component.
        self.project_jobs = project_jobs
        self._read_folder = read_folder
        self._dialog = None
        self._build_project_work()
        job_runner.job_changed.connect(self._on_job_changed)

    def _build_project_work(self) -> None:
        """The ingest and the Missing measurement check of the project open now."""
        owner = self.project_jobs.current
        self._missing_check = MissingMeasurementCheck(
            self.app_context.pool, owner, on_checked=self._on_missing_checked
        )
        self._use_case = PoolIngestUseCase(
            self.app_context.pool, self.app_context.project_session, owner,
            missing_check=self._missing_check, read_folder=self._read_folder,
        )

    def set_explorer_panel(self, explorer_panel) -> None:
        """Hands over the Explorer dock once the composition root has built it."""
        self.explorer_panel = explorer_panel

    def set_schema_changed_listener(self, listener) -> None:
        """Plugs in what the window does once the schema conflict dialog changed
        the schema: the same Filter panel and mask rebuild the Metadata Editor
        runs (`MetadataSchemaHandler.refresh_filters_after_schema_change`)."""
        self._on_schema_changed = listener

    def set_pool_changed_listener(self, listener) -> None:
        """Plugs in what the window redraws from the pool beyond the explorer:
        the Filter panel's round, whose Global card offers the pool's values
        and narrows the tree by them (`FilterRoutingHandler.refresh_filter_panel`),
        and the curves' metadata in every open graph (`Workspace.forget_curve_metadata`)."""
        self._on_pool_changed = listener

    def pool_changed(self) -> None:
        """
        Redraws everything that reads the Data Pool, after any change of it
        (§1.414): the tree, the browser, the Filter panel and the curves'
        metadata in the open graphs. Always
        all of them -- the caller does not choose, so a new action cannot
        forget one (audit 05, S69-2: an Add hid the measurement it added).
        The tree first: the Filter panel's round narrows the tree it finds.
        """
        panel = self.explorer_panel
        if panel is not None:
            panel.rebuild_tree_view()
            panel.refresh_browser()
        if self._on_pool_changed is not None:
            self._on_pool_changed()

    @property
    def is_running(self) -> bool:
        """Whether a scan the user is waiting on is in flight."""
        return self._use_case.is_running

    # ---- what goes into the pool ---------------------------------------

    def add_paths(self, paths, ask_for_setup: bool = False, import_templates=()) -> None:
        """
        Adds folders and/or individual measurements to the pool, in the background.

        `import_templates` (ImportTemplates) read the files they fit instead of
        the suffix's reader; a file that fits none of the templates its name
        belongs to is listed in a report after the run. A template that
        differs from the project's copy of its name is offered as a
        replacement first (the use case asks, the summary dialog answers).
        """
        self._start(IngestRequest.add(list(paths), import_templates=import_templates,
                                      ask_for_setup=ask_for_setup))

    def refresh_directories(self, directories, quiet: bool = False,
                            on_finished=None, ask_source_amplitude: bool = True) -> None:
        """
        Re-reads folders already in the pool, without undoing what the user did to it.

        A Refresh admits the files the project does not know yet, and that is
        the whole rule: a measurement written into the folder since the last
        scan joins the pool -- which is the point of watching folders at all --
        while one the user took out of the pool stays out, and an edited file
        is simply re-read.

        A file the project does not know yet raises the Source amplitude
        question when it is an Imported result, so no file enters the pool on
        an assumed basis -- except when `ask_source_amplitude` is False, which
        opening a project passes: that is a routine action and stays silent.
        """
        self._start(IngestRequest.refresh(directories, quiet=quiet), on_finished=on_finished,
                    ask=ask_source_amplitude)

    def check_missing_after_project_open(self) -> None:
        """
        Finds the restored pool's Missing measurements on a worker; the tree
        marks them, and the log counts them, once the check lands.
        """
        self._missing_check.start(after_project_open=True)

    def _askers(self, ask: bool = True) -> IngestAskers:
        """The dialogs that answer the use case's questions; without `ask` a run asks nothing itself."""
        return IngestAskers(
            source_amplitude=self._ask_source_amplitude if ask else None,
            import_template=self._ask_import_template if ask else None,
            library_change=self._ask_library_change,
            edit_template=self._edit_template,
            confirm_edit=self._confirm_edit,
            choose_misfit=self._choose_misfit,
            save_to_library=self._save_to_library,
        )

    def _start(self, request, on_finished=None, ask: bool = True) -> None:
        # Which flags belong to which kind of run, the order of the questions
        # and what follows a finished run are the use case's to decide; what
        # is left here is the dialog and the shell's reports.
        if request is None or not (request.paths or request.replacements):
            return

        # A second Add supersedes the first rather than interleaving with it:
        # both would be writing into the same pool and the same project. The
        # dialog is closed here because the use case's submit cancels the old
        # job, and the old job's finish must not take the new run's dialog
        # down with it.
        self._close_dialog()

        # A refresh nobody asked for gets no dialog. The folder watcher fires
        # whenever a measurement lands on disk, and a progress window stealing
        # focus each time would make the feature something to switch off.
        if not request.quiet:
            # 0..100 rather than one tick per folder: a single big folder is
            # one step, and its own re-parse progress (reported through the
            # step's progress_fn) is what the user needs to see move.
            self._dialog = QProgressDialog(
                "Reading measurement folders…", "Cancel", 0, 100, self.parent_widget
            )
            self._dialog.setWindowTitle("Add to Data Pool")
            self._dialog.setWindowModality(Qt.WindowModality.WindowModal)
            # Shown immediately: a folder already in the OS cache finishes in
            # milliseconds, but the user has just clicked and needs to see that
            # something is happening either way.
            self._dialog.setMinimumDuration(0)
            # A planned run's planning job reaches 100 % before its folder job
            # starts; the default auto-close would take the dialog, and Cancel
            # with it, down in between. _on_finished closes it.
            self._dialog.setAutoClose(False)
            self._dialog.setAutoReset(False)
            self._dialog.canceled.connect(self._cancel_running)
            # Its own questions must not wait for it, and a project swap
            # simply stops the read (background-work §1.412 b.9).
            mark_stoppable_progress(self._dialog)
            self._dialog.show()

        askers = self._askers(ask)
        owner = self.project_jobs.current

        def _done(outcome):
            if on_finished is not None:
                on_finished(outcome)
            self._on_finished(outcome)
            # What the end asks or shows goes through the project's owner, not
            # from this callback: never under another dialog, and not at all
            # once the project is replaced (background-work §1.412 b.9).
            owner.when_no_dialog(lambda: self._ask_after_finish(outcome, askers))

        self._use_case.start(request, askers=askers, on_folder=self._on_folder, on_finished=_done)

    def _ask_after_finish(self, outcome, askers) -> None:
        if outcome.ask_for_setup:
            from gui.file_explorer.actions.assign_test_setup import execute_assign_test_setup
            execute_assign_test_setup(self.app_context, self.explorer_panel, self,
                                      list(outcome.added_paths))
        self._report_conflicts(outcome)
        self._report_failures(outcome)
        # After the run's own reports, so a run it starts does not have its
        # dialog closed by this one's finish.
        self._start(self._use_case.plan_follow_up(outcome, askers))

    # ---- the questions (GUI thread) -------------------------------------

    def _ask_unobstructed(self, ask, *questions):
        """Asks with the progress dialog out of the question's way."""
        progress = self._dialog
        if progress is not None:
            progress.hide()
        try:
            return ask(self.parent_widget, *questions)
        finally:
            if progress is not None and self._dialog is progress:
                progress.show()

    def _ask_source_amplitude(self, questions):
        from gui.dialogs.source_amplitude_dialog import ask_source_amplitudes
        return self._ask_unobstructed(ask_source_amplitudes, questions)

    def _ask_import_template(self, questions):
        from gui.dialogs.import_template_dialog import ask_import_templates
        return self._ask_unobstructed(ask_import_templates, questions)

    def _ask_library_change(self, summary):
        from gui.dialogs.import_template_dialog import ask_library_change
        return self._ask_unobstructed(ask_library_change, summary)

    def _confirm_edit(self, summary) -> bool:
        from gui.dialogs.import_template_dialog import confirm_template_edit
        return confirm_template_edit(self.parent_widget, summary)

    def _choose_misfit(self, misfits, fixable):
        from gui.dialogs.import_template_dialog import show_misfit_report
        return show_misfit_report(self.parent_widget, misfits, list(fixable))

    def _save_to_library(self, template, taken_names) -> None:
        from gui.dialogs.import_template_dialog import ask_save_to_library
        saved = ask_save_to_library(self.parent_widget, template, taken_names=taken_names)
        if saved:
            self.app_context.log(f"POOL: {saved}")

    def _edit_template(self, template, sample_path, from_misfits, taken_names):
        """The import wizard on `sample_path` with the project's copy loaded; what it ended with."""
        from gui.dialogs.import_template_wizard import (
            ENDING_MISFIT, ENDING_PROJECT, SAVED_NEW, TemplateWizardDialog,
        )
        dialog = TemplateWizardDialog(
            self.parent_widget, [sample_path], self.project_jobs.current, template=template,
            ending=ENDING_MISFIT if from_misfits else ENDING_PROJECT, taken_names=taken_names)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.saved_template is None:
            return None
        saved_as_new = dialog.saved_as == SAVED_NEW
        if saved_as_new:
            self.app_context.log(f"POOL: Saved the Import template '{dialog.saved_template.name}' into your library.")
        return EditedTemplate(dialog.saved_template, saved_as_new=saved_as_new)

    # ---- editing an Import template ------------------------------------

    def edit_project_template(self, name: str) -> None:
        """Edits the project's copy of an Import template on a sample the user picks, one of its files offered."""
        location = self.app_context.project_session.source_location
        files = sorted(run.file_path for run in self.app_context.pool.loaded_runs
                       if (entry := location.entry_for_run(run)) is not None and entry.import_template == name)
        sample, _ = QFileDialog.getOpenFileName(
            self.parent_widget, f"Sample workbook to edit '{name}' on", files[0] if files else "",
            "Table files (*.xlsx *.txt *.csv)")
        if sample:
            self.edit_import_template(name, sample)

    def edit_import_template(self, name: str, sample_path: str, misfit_paths=()) -> None:
        """
        Opens the import wizard on `sample_path` with the project's copy of the
        template `name` loaded, and starts the run the edit ends in
        (`PoolIngestUseCase.plan_template_edit` holds the order).
        """
        if self.app_context.project_session.resolve_import_template(name) is None:
            self.app_context.log(f"WARNING: The project holds no Import template '{name}' to edit.")
            return
        self._start(self._use_case.plan_template_edit(name, sample_path, self._askers(), misfit_paths))

    @property
    def _job_id(self):
        # The use case's, not a copy: a planned run changes jobs midway, and a
        # run over before submit returns already reports None.
        return self._use_case.job_id

    # ---- job callbacks (GUI thread) -----------------------------------

    def _on_job_changed(self, job_id: int):
        """Mirrors the step the manager is on into the modal dialog."""
        if job_id != self._job_id or self._dialog is None:
            return
        record = self.job_runner.record(job_id)
        if record is None:
            return
        self._dialog.setValue(record.percent)
        if record.step_label:
            counted = (f" ({record.sub_done}/{record.sub_total})"
                       if record.sub_total else "")
            self._dialog.setLabelText(f"Reading {record.step_label}…{counted}")

    def _on_folder(self, report):
        """Applies one folder's shell effects, as the use case reports it."""
        for message in report.log_messages:
            self.app_context.log(message)
        if report.integrated is None:
            return
        self.app_context.apply_integrate_effects(report.integrated)
        # Redrawn per folder so a long queue shows its progress in the tree
        # itself, not only in the dialog -- and the Filter panel with it, or
        # a narrowed card would hide the folder until the end.
        self.pool_changed()

    def _on_finished(self, outcome):
        self._close_dialog()

        # A cancelled ingest reports nothing: the folders it did read are
        # already in the pool and in the tree, and the outcome of a run the
        # user just abandoned carries neither a summary nor conflicts.
        self.pool_changed()
        for message in outcome.log_messages:
            self.app_context.log(message)

    def _on_missing_checked(self, outcome):
        """The pool's Missing measurements changed: redraw the tree, say what is
        owed, and what the open tabs miss of a file back on disk is computed
        again (dock §1.413 b.4)."""
        for message in outcome.log_messages:
            self.app_context.log(message)
        tabs = getattr(self.app_context, "open_tab_channels", None)
        if outcome.returned_paths and tabs is not None:
            tabs.files_returned(outcome.returned_paths)
        self.pool_changed()

    # ---- reporting ----------------------------------------------------

    def _report_conflicts(self, outcome):
        if not outcome.schema_conflicts:
            return
        from gui.dialogs.schema_conflict_dialog import show_schema_conflicts
        changed = show_schema_conflicts(self.app_context, self.parent_widget,
                                        list(outcome.schema_conflicts))
        if changed and self._on_schema_changed is not None:
            self._on_schema_changed()

    def _report_failures(self, outcome):
        if not outcome.report_failures:
            return
        failures = outcome.failures
        detail = "\n".join(f"• {os.path.basename(d) or d}: {m}" for d, m in failures)
        QMessageBox.warning(
            self.parent_widget, "Some folders could not be read",
            f"{len(failures)} folder(s) were skipped:\n\n{detail}",
        )

    # ---- cancellation --------------------------------------------------

    def start_project(self):
        """
        Serves the project the swap just replaced the Job owner for.

        Ending the outgoing project's owner already stopped its scan and its
        existence check, and nothing of them lands: the folders being read
        were queued for the project that is going away, and letting them land
        would register them as data roots of the one that replaced it. What is
        left here is the dialog of that scan, and an ingest and a check built
        for the incoming project's owner.
        """
        self._close_dialog()
        self._build_project_work()

    def _cancel_running(self):
        """
        The user's Cancel of the run in flight.

        The scan stops between files and no further folder is started; what
        it read is dropped rather than landing in the pool afterwards.
        """
        self._use_case.cancel()
        self._close_dialog()

    def _close_dialog(self):
        if self._dialog is not None:
            self._dialog.close()
            self._dialog = None

    # ---- what leaves the pool ------------------------------------------

    def remove_directories(self, directories) -> None:
        """
        Takes whole folders out of the pool from the disk browser.

        The folder stays registered with the project (its sources keep their
        metadata, unit corrections, test setup and result sets); what leaves is
        the in-memory working set and the folder's schema columns. Re-adding the
        folder brings it all back, so this needs no confirmation.
        """
        directories = [d for d in directories if d]
        if not directories:
            return

        removed = sum(self.app_context.pool.remove_pool_directory(d) for d in directories)

        self.app_context.log(
            f"POOL: Removed {len(directories)} folder(s) "
            f"({removed} measurement(s)) from the Data Pool."
        )
        self.pool_changed()

    def remove_measurements(self, file_paths) -> None:
        """
        Takes measurements out of the pool.

        The project keeps its entries -- their metadata, unit corrections and test
        setup, and every result set that refers to them, none of which the user
        asked to throw away. What is removed is the working set, which is what the
        pool is.
        """
        if not file_paths:
            return

        removed = self.app_context.pool.remove_pool_runs(file_paths)
        if not removed:
            return

        self.app_context.log(f"POOL: Removed {removed} measurement(s) from the Data Pool.")
        self.pool_changed()

    def relocate_measurement(self, old_path: str, new_path: str) -> None:
        """
        Swaps a Missing measurement for the file the user located, once the
        project's entry already points at `new_path`.

        The pool still holds a run built from the old path, so it goes, and
        the folder the file now lives in is read; that is also what pulls in a
        whole folder's worth of files if the data moved wholesale. The user
        just picked the file, so it exists: its marker goes now, not after a
        check on a worker.
        """
        pool = self.app_context.pool
        pool.remove_pool_runs([old_path])
        pool.drop_missing_paths([old_path])
        self.pool_changed()
        self.add_paths([new_path])

    # ---- the project's pool --------------------------------------------

    def restore_from_project(self) -> int:
        """Fills the pool from the project's stored snapshot; returns the
        measurements it holds (see AppContext.restore_pool_from_project)."""
        recovered = self.app_context.restore_pool_from_project()
        self.pool_changed()
        return recovered

    def empty(self) -> None:
        """Empties the pool with the project that is going away: it is the open
        project's working set, so it goes with the project. Left standing, it
        showed the previous project's measurements against a project that has
        no entry for any of them -- no test setup, no metadata, no unit
        corrections -- and a Save As would have written that empty project
        beside a full-looking tree."""
        self.app_context.pool.clear_pool()
        self.pool_changed()
