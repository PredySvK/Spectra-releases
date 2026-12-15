# =====================================================================
# FILE: gui/handlers/metadata_schema.py
# =====================================================================
"""
The Project tab's schema commands: the Metadata Schema Editor, the Import
template library, and the Filter rebuild every schema change ends in
(ARCHITECTURE_DECISIONS §1.79, §1.410).

They left `ProjectDocumentHandler` because none of them changes which project
is open -- they change what the open project says about its measurements. What
they still share with the document commands is the window's tail after a
change (title, recent list, Result Pool, Workflow panel); that arrives here as
the `refresh_project_ui` callable, so this handler holds no reference back to
the document handler.

Lives in gui/: it drives Qt dialogs and ProjectSession, so it cannot sit any
lower. Built once by the composition root (`gui/main_window.py`).
"""

from gui.dialogs.metadata_editor_dialog import MetadataEditorDialog
from gui.handlers.project_document import ensure_project_saved
from orchestration.channel_pairing import run_channel_pairing_read
from orchestration.data_pool import save_metadata_schema


# ---------------------------------------------------------------------------
class MetadataSchemaHandler:
    """
    The Project tab's Metadata and Filter Settings and Import templates
    commands, and the Filter rebuild every schema change ends in. See the
    module docstring for why this is not part of `ProjectDocumentHandler`.
    """

    def __init__(self, app_context, explorer_panel, filter_routing, log_panel,
                 data_pool, parent_widget, *, project_jobs, refresh_project_ui):
        self.app_context = app_context
        # A caller that only drives part of this (a test frame, a spawned
        # view-only workspace) may carry no Filter routing handler.
        self.explorer_panel = explorer_panel
        self.filter_routing = filter_routing
        self.log_panel = log_panel
        self.data_pool = data_pool
        self.parent_widget = parent_widget
        # The Job owner of the project as opened: the editor's
        # channel_pairing.xlsx read is its work (background-work §1.412 b.3),
        # and the Import template library's wizards live below it.
        self.project_jobs = project_jobs
        # The window's tail after a project change (ProjectDocumentHandler).
        self.refresh_project_ui = refresh_project_ui

    # =========================================================================
    # METADATA SCHEMA
    # =========================================================================

    def open_import_template_library(self) -> None:
        """Opens the Import template library (built-ins, the user's library and the project's own copies)."""
        from gui.dialogs.import_template_library import ImportTemplateLibraryDialog
        ImportTemplateLibraryDialog(
            self.parent_widget, self.project_jobs.current,
            resolve_project_templates=self.app_context.project_session.resolve_import_templates,
            edit_project_template=self.data_pool.edit_project_template).exec()

    def open_metadata_editor(self) -> None:
        """
        Opens the dynamic Metadata Schema Editor dashboard.

        The schema -- which metadata fields are shown and what they are called --
        is a user decision, so it is stored in the project rather than in the
        folder cache, which is derived from the measurement files and may be
        deleted to force a re-scan. Editing therefore requires a project with
        somewhere to live, which is what ensure_saved asks for.
        """
        context = self.app_context
        if not context.pool.has_data():
            self.log_panel.log_message(
                "WARNING: Metadata and Filter Settings skipped. Workspace empty.")
            return

        # A schema edit is worth keeping, so it needs a project file to be kept in.
        # Asking before the dialog rather than after means the user is not offered a
        # save prompt for work they have not done yet.
        if not ensure_project_saved(context, self.parent_widget):
            self.log_panel.log_message(
                "SYSTEM: Metadata and Filter Settings cancelled -- the schema needs a saved project to live in."
            )
            return

        # Read again on every opening, so a hand edit made meanwhile shows (#511).
        # The editor opens through the project's owner, not from the read's
        # callback: never under another dialog, and not at all once the
        # project was replaced meanwhile (background-work §1.412 b.9).
        owner = self.project_jobs.current
        run_channel_pairing_read(
            context.project_session, owner, "editor",
            lambda pairs, warnings: owner.when_no_dialog(
                lambda: self._show_metadata_editor(pairs, warnings)))

    def _show_metadata_editor(self, channel_pairs, pairing_warnings) -> None:
        context = self.app_context
        session = context.project_session
        # The workbook is the truth; a hand edit counts even if the dialog is cancelled.
        session.set_channel_pairs(channel_pairs)
        schema = context.pool.schema()
        dialog = MetadataEditorDialog(
            schema.master,
            self.parent_widget,
            settings=context.settings,
            baseline_schema=getattr(schema, "baseline", None),
            project=session.project,
            project_path=session.path,
            channel_pairs=channel_pairs,
            pairing_warnings=pairing_warnings,
        )
        accepted = dialog.exec()
        finalized_schema = dialog.get_finalized_schema() if accepted else None
        # Parented to the main window, so nothing else would ever destroy it.
        dialog.deleteLater()

        if not accepted:
            return

        # Stored and saved in one step; a project that already holds other
        # unsaved edits is only marked unsaved, so the schema cannot commit
        # edits the user may still discard at close (#424). A failed save --
        # a share that dropped, a full disk -- leaves the schema safely in
        # memory and marked unsaved rather than reaching the crash handler.
        session.set_channel_pairs(dialog.channel_pairs)
        errors = save_metadata_schema(context.pool, finalized_schema)
        # Which fields are filterable, and what their values now parse to, both
        # just moved -- so did the facets on offer, and with them every open
        # graph's mask (§1.56). Done whether or not the save went through, so
        # a failed save does not leave the panel describing the old schema.
        self.refresh_filters_after_schema_change()
        if errors:
            for message in errors:
                self.log_panel.log_message(f"ERROR: {message}")
            self.refresh_project_ui()
            return

        if session.is_dirty:
            self.log_panel.log_message(
                "SYSTEM: Metadata schema updated; it will be stored with the "
                "project's other unsaved changes."
            )
        else:
            self.log_panel.log_message(
                "SYSTEM: Metadata schema updated and stored in the project."
            )

        self.explorer_panel.rebuild_tree_view()
        self.refresh_project_ui()

    # =========================================================================
    # FILTER REBUILD
    # =========================================================================

    def refresh_filters_after_schema_change(self) -> None:
        """
        Rebuilds the Filter panel's facets and every open dock's mask against the
        schema that was just saved -- by the Metadata Editor here, or by the
        schema conflict dialog's Exclude (DataPoolHandler's schema-changed
        listener).

        Forced rather than left to the ordinary staleness gate: a mask closes over
        the schema and source lookup it was built with, and nothing about that is
        visible in the (profile, selection, offering) key a dock compares against
        (FilterRoutingHandler.reapply_active_filter_everywhere). A window with no
        Filter routing handler (a spawned view-only workspace, a test frame) is
        skipped.
        """
        if self.filter_routing is None:
            return

        self.filter_routing.refresh_filter_panel()
        self.filter_routing.reapply_active_filter_everywhere()
