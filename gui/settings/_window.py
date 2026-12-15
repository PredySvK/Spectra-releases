"""The Settings window: page tree on the left, breadcrumb and page on the right, Apply · Revert · Close."""

from html import escape
from typing import Any, Callable

import math

from PySide6.QtCore import QSettings, Qt, Signal, Slot
from PySide6.QtGui import QDoubleValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QSpinBox,
    QStackedWidget,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gui.dialogs.dialog_state import remember_dialog_geometry
from core.settings import resolve_setting_value
from io_modules.changelog import read_changelog
from view_models.display_prefix import resolve_display_prefix_setting_choices
from view_models.settings import (
    SETTINGS_IMMEDIATE_KEYS,
    SETTINGS_PAGES,
    SettingsDraft,
    SettingsField,
    SettingsPage,
    UnitsRow,
    build_about_lines,
    build_settings_breadcrumb,
    build_settings_search_results,
    resolve_settings_page,
    resolve_units_row_preview,
)
from gui.appearance import APP_TOKENS


_PAGE_KEY = "settings_window_page"
_PAGE_ROLE = Qt.ItemDataRole.UserRole
_PREVIEW_WIDTH = 130
_NUMBER_DECIMALS = 1
_NUMBER_MAXIMUM = 1e9


def _format_db_reference(value: float, editor: QLineEdit) -> str:
    """``1e-06``, ``2e-05``, ``1,5``: short, with the decimal point of the editor's
    validator, so the shown text is one the editor accepts and reads back unchanged."""
    return f"{float(value):.12g}".replace(".", editor.validator().locale().decimalPoint())


def _parse_db_reference(editor: QLineEdit) -> float:
    """The typed number read by the same locale its validator accepted it under
    (a decimal comma under sk_SK, AS15); NaN when it is not a number."""
    value, ok = editor.validator().locale().toDouble(editor.text())
    return value if ok else math.nan


class _FilePick(QWidget):
    """
    A "file" field: the path typed or picked with Browse..., Clear for none
    (""). `edited` carries the text the user changed, as typed; `setText`
    does not emit it.
    """

    edited = Signal(str)

    def __init__(self, title: str, file_types: str):
        super().__init__()
        self._title = title
        self._file_types = file_types
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.path = QLineEdit()
        self.path.editingFinished.connect(self._on_typed)
        self.btn_browse = QPushButton("Browse...")
        self.btn_browse.setAutoDefault(False)
        self.btn_browse.clicked.connect(self._on_browse)
        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setAutoDefault(False)
        self.btn_clear.clicked.connect(lambda: self._take(""))
        layout.addWidget(self.path, 1)
        layout.addWidget(self.btn_browse)
        layout.addWidget(self.btn_clear)

    def setText(self, text: str) -> None:  # noqa: N802 -- as QLineEdit names it
        self.path.setText(text)
        self.path.setModified(False)

    def _on_typed(self) -> None:
        if self.path.isModified():
            self._take(self.path.text())

    def _on_browse(self) -> None:
        # A modal pick the user asked for; nothing is read until the file is used.
        chosen, _filter = QFileDialog.getOpenFileName(self, self._title, self.path.text(), self._file_types)
        if chosen:
            self._take(chosen)

    def _take(self, path: str) -> None:
        self.setText(path)
        self.edited.emit(path)


def _build_highlighted_text(parts: tuple[tuple[str, bool], ...]) -> str:
    return "".join(
        f'<span style="background-color: {APP_TOKENS.search_highlight_background};'
        f' color: {APP_TOKENS.search_highlight_text};">{escape(text)}</span>'
        if highlighted else escape(text)
        for text, highlighted in parts)


class SettingsWindow(QDialog):
    """
    Non-modal; edits are a draft until Apply. ``apply`` receives the changed values.
    Closing (Close, ✕, Esc) all go through ``reject``, which asks about unapplied changes.
    """

    def __init__(
        self,
        values: dict[str, Any],
        apply: Callable[[dict[str, Any]], None],
        settings: QSettings | None = None,
        parent: QWidget | None = None,
        *,
        preview: Callable[[dict[str, Any]], None] | None = None,
        reset_layout: Callable[[], bool] | None = None,
        reset_all_settings: Callable[[], bool] | None = None,
        check_updates: Callable[[], None] | None = None,
        read_values: Callable[[], dict[str, Any]] | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self._draft = SettingsDraft(values)
        self._apply_values = apply
        self._preview = preview
        self._reset_layout = reset_layout
        self._reset_all_settings = reset_all_settings
        self._check_updates = check_updates
        self._read_values = read_values
        self._settings = settings
        self.editors: dict[str, QWidget] = {}
        self._labels: dict[str, QWidget] = {}
        self._match_labels: dict[str, QLabel] = {}
        self._unit_previews: list[tuple[QLabel, UnitsRow]] = []
        self._page_items: dict[str, QTreeWidgetItem] = {}
        self._page_index: dict[str, int] = {}
        self._search_results = {result.page_id: result for result in build_settings_search_results("")}

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search settings…")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setObjectName("SettingsSearch")
        self.search_box.textChanged.connect(self._on_search_changed)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setObjectName("SettingsPageTree")
        self.breadcrumb = QLabel()
        self.breadcrumb.setStyleSheet("font-weight: bold; font-size: 14px;")
        self.pages = QStackedWidget()
        sections: dict[tuple[str, ...], QTreeWidgetItem] = {}
        for page in SETTINGS_PAGES:
            parent_item = self.tree.invisibleRootItem()
            for depth in range(1, len(page.path)):
                prefix = page.path[:depth]
                if prefix not in sections:
                    section = QTreeWidgetItem(parent_item, [prefix[-1]])
                    section.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    sections[prefix] = section
                parent_item = sections[prefix]
            item = QTreeWidgetItem(parent_item, [page.path[-1]])
            item.setData(0, _PAGE_ROLE, page.page_id)
            self._page_items[page.page_id] = item
            self._page_index[page.page_id] = self.pages.addWidget(self._build_page(page))
        self.tree.expandAll()
        self._section_items = sections
        self.tree.currentItemChanged.connect(self._on_tree_changed)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(self.search_box)
        left_layout.addWidget(self.tree, 1)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.addWidget(self.breadcrumb)
        right_layout.addWidget(self.pages, 1)
        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([200, 560])

        self.btn_apply = QPushButton("Apply")
        self.btn_revert = QPushButton("Revert")
        self.btn_close = QPushButton("Close")
        self.btn_apply.setObjectName("SettingsApply")
        self.btn_apply.clicked.connect(self.apply)
        self.btn_revert.clicked.connect(self.revert)
        self.btn_close.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch()
        for button in (self.btn_apply, self.btn_revert, self.btn_close):
            button.setAutoDefault(False)  # Enter in a field must not Apply or close
            buttons.addWidget(button)

        layout = QVBoxLayout(self)
        layout.addWidget(splitter, 1)
        layout.addLayout(buttons)

        remember_dialog_geometry(self, settings, "settings_window", default_size=(760, 480))
        self.finished.connect(self.deleteLater)
        saved = str(settings.value(_PAGE_KEY, "")) if settings is not None else ""
        self.open_page(resolve_settings_page(saved).page_id)
        self._load_editors()

    # ---- public ------------------------------------------------------------

    @property
    def page_id(self) -> str:
        item = self.tree.currentItem()
        return item.data(0, _PAGE_ROLE) if item is not None else ""

    def open_page(self, page_id: str) -> None:
        self.tree.setCurrentItem(self._page_items[resolve_settings_page(page_id).page_id])

    def apply(self) -> None:
        self._apply_values(self._draft.apply())
        self._refresh_marks()

    @Slot(dict)
    def adopt_external_values(self, values: dict[str, Any]) -> None:
        """Show external updates without overwriting unapplied edits."""
        self._draft.adopt_external_values(values)
        self._load_editors()

    def adopt_project_values(self, values: dict[str, Any]) -> None:
        """Another project was opened: show its values, dropping unapplied edits of project fields."""
        self._draft.adopt_project_values(values)
        self._load_editors()

    def revert(self) -> None:
        restore = self._draft.revert()
        if restore and self._preview is not None:
            self._preview(restore)
        self._load_editors()

    def reject(self) -> None:
        if self._draft.is_dirty:
            answer = self._ask_apply_changes()
            if answer == QMessageBox.StandardButton.Cancel:
                return
            if answer == QMessageBox.StandardButton.Apply:
                self.apply()
            else:
                self.revert()
        super().reject()

    # ---- building ----------------------------------------------------------

    def _build_page(self, page: SettingsPage) -> QWidget:
        page_id, fields, rows = page.page_id, page.fields, page.rows
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)

        group = ""
        if rows:
            group = "Application"
            heading = QLabel(group)
            heading.setStyleSheet("font-weight: bold; margin-top: 8px;")
            layout.addWidget(heading)
            self._build_units_rows(layout, rows, {f.key: f for f in fields})
        handled_keys = {key for row in rows for key in row.keys}
        for field in fields:
            if field.key in handled_keys:
                continue
            if field.group != group:
                group = field.group
                heading = QLabel(group)
                heading.setStyleSheet("font-weight: bold; margin-top: 8px;")
                layout.addWidget(heading)
            if field.kind == "choice":
                label = QLabel(field.label)
                editor = QComboBox()
                for text, value in field.choices:
                    editor.addItem(text, value)
                editor.currentIndexChanged.connect(
                    lambda _i, key=field.key, box=editor: self._on_edited(key, box.currentData()))
                layout.addWidget(label)
            elif field.kind == "integer":
                label = QLabel(field.label)
                editor = QSpinBox()
                editor.setRange(field.minimum, field.maximum)
                editor.setSuffix(field.suffix)
                editor.valueChanged.connect(lambda value, key=field.key: self._on_edited(key, value))
                layout.addWidget(label)
            elif field.kind in ("number", "positive"):
                label = QLabel(field.label)
                editor = QDoubleSpinBox()
                editor.setDecimals(_NUMBER_DECIMALS)
                # No upper limit of its own; a spin box needs one. A positive
                # number starts at the smallest step the box can show, so 0 cannot be typed.
                editor.setRange(0.0 if field.kind == "number" else 10.0 ** -_NUMBER_DECIMALS, _NUMBER_MAXIMUM)
                editor.setSuffix(field.suffix)
                editor.valueChanged.connect(lambda value, key=field.key: self._on_edited(key, value))
                layout.addWidget(label)
            elif field.kind == "file":
                label = QLabel(field.label)
                editor = _FilePick(field.label, field.file_types)
                editor.edited.connect(lambda text, key=field.key, pick=editor: self._on_file_edited(key, pick, text))
                layout.addWidget(label)
            elif field.kind == "toggle":
                editor = label = QPushButton(field.label)
                editor.setCheckable(True)
                editor.setAutoDefault(False)
                editor.toggled.connect(lambda on, key=field.key: self._on_edited(key, on))
            else:
                editor = label = QCheckBox(field.label)
                editor.toggled.connect(lambda on, key=field.key: self._on_edited(key, on))
            editor.setObjectName(f"Settings_{field.key}")  # Help figures point at it
            editor.setToolTip(field.description)
            layout.addWidget(editor)
            # Choices and tooltip descriptions must be visible when search hits them.
            match_label = QLabel()
            match_label.setTextFormat(Qt.TextFormat.RichText)
            match_label.setWordWrap(True)
            match_label.hide()
            layout.addWidget(match_label)
            self._match_labels[field.key] = match_label
            if field.note:
                note = QLabel(field.note)
                note.setEnabled(False)  # dimmed
                layout.addWidget(note)
            self.editors[field.key] = editor
            self._labels[field.key] = label
        if page_id == "layout":
            self.btn_reset_layout = QPushButton("Reset Layout")
            self.btn_reset_layout.setAutoDefault(False)
            self.btn_reset_layout.clicked.connect(lambda: self._run_reset(self._reset_layout))
            layout.addWidget(self.btn_reset_layout)
        elif page_id == "maintenance":
            self.btn_reset_all_settings = QPushButton("Reset All Settings")
            self.btn_reset_all_settings.setAutoDefault(False)
            self.btn_reset_all_settings.clicked.connect(
                lambda: self._run_reset(self._reset_all_settings))
            layout.addWidget(self.btn_reset_all_settings)
        elif page_id == "about":
            for line in build_about_lines():
                layout.addWidget(QLabel(line))
            self.btn_check_updates = QPushButton("Check for Updates")
            self.btn_check_updates.setAutoDefault(False)
            if self._check_updates is not None:
                self.btn_check_updates.clicked.connect(self._check_updates)
            layout.addWidget(self.btn_check_updates)
            layout.addWidget(QLabel("Changelog"))
            self.changelog = QTextBrowser()
            # Small bundled file, read synchronously like the Welcome page.
            self.changelog.setPlainText("\n\n".join(
                f"{entry.version} - {entry.date}\n"
                + "\n".join(f"• {change.text}" for change in entry.changes)
                for entry in read_changelog()) or "No changelog available.")
            layout.addWidget(self.changelog, 1)
            return widget
        layout.addStretch()
        return widget

    def _build_units_rows(
        self, layout: QVBoxLayout, rows: tuple[UnitsRow, ...], fields: dict[str, SettingsField],
    ) -> None:
        """Header, then per row: label, preview, unit, prefix, decimals, dB reference editors."""
        header_row = QHBoxLayout()
        quantity_header = QLabel("Quantity")
        quantity_header.setFixedWidth(110)
        quantity_header.setStyleSheet("font-weight: bold;")
        header_row.addWidget(quantity_header)
        preview_header = QLabel("Preview")
        preview_header.setFixedWidth(_PREVIEW_WIDTH)
        preview_header.setStyleSheet("font-weight: bold;")
        header_row.addWidget(preview_header)
        for column_title in ("Unit", "Prefix", "Decimals", "dB reference"):
            column_header = QLabel(column_title)
            column_header.setStyleSheet("font-weight: bold;")
            header_row.addWidget(column_header, 1)
        layout.addLayout(header_row)

        for units_row in rows:
            row = QHBoxLayout()
            label = QLabel(units_row.label)
            label.setFixedWidth(110)
            preview = QLabel()
            preview.setFixedWidth(_PREVIEW_WIDTH)
            preview.setObjectName(f"Settings_preview_{units_row.unit_key or units_row.prefix_key}")
            self._unit_previews.append((preview, units_row))
            row.addWidget(label)
            row.addWidget(preview)
            for key in (units_row.unit_key, units_row.prefix_key, units_row.decimals_key):
                if key is None:
                    row.addWidget(QWidget(), 1)  # empty cell keeps the columns aligned
                    continue
                editor = QComboBox()
                for text, val in fields[key].choices:
                    editor.addItem(text, val)
                editor.currentIndexChanged.connect(
                    lambda _i, key=key, box=editor: self._on_edited(key, box.currentData()))
                editor.setObjectName(f"Settings_{key}")
                row.addWidget(editor, 1)
                self.editors[key] = editor
            reference_cell = QWidget()
            if units_row.reference_key:
                self.editors[units_row.reference_key] = self._build_db_reference_editor(
                    fields[units_row.reference_key], reference_cell)
            row.addWidget(reference_cell, 1)
            layout.addLayout(row)
            for key in units_row.keys:
                self._labels[key] = label
            for key in units_row.keys:
                match_label = QLabel()
                match_label.setTextFormat(Qt.TextFormat.RichText)
                match_label.setWordWrap(True)
                match_label.hide()
                layout.addWidget(match_label)
                self._match_labels[key] = match_label

    def _build_db_reference_editor(self, field: SettingsField, cell: QWidget) -> QLineEdit:
        """A positive number typed in any notation (``1e-6``), its fixed unit beside it."""
        cell_layout = QHBoxLayout(cell)
        cell_layout.setContentsMargins(0, 0, 0, 0)
        editor = QLineEdit()
        validator = QDoubleValidator(editor)
        validator.setNotation(QDoubleValidator.Notation.ScientificNotation)
        validator.setBottom(0.0)
        editor.setValidator(validator)
        editor.setObjectName(f"Settings_{field.key}")
        editor.setToolTip(field.description)
        editor.editingFinished.connect(lambda key=field.key, box=editor: self._on_reference_edited(key, box))
        cell_layout.addWidget(editor, 1)
        cell_layout.addWidget(QLabel(field.suffix))
        return editor

    def _on_reference_edited(self, key: str, editor: QLineEdit) -> None:
        """Take a valid positive number; anything else puts the draft value back.
        Leaving the field without typing changes nothing."""
        if not editor.isModified():
            return
        editor.setModified(False)
        value = _parse_db_reference(editor)
        if math.isfinite(value) and value > 0:
            self._on_edited(key, value)
        else:
            editor.setText(_format_db_reference(self._draft.value(key), editor))

    def _ask_apply_changes(self) -> QMessageBox.StandardButton:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Settings")
        box.setText("Apply changes?")
        box.setStandardButtons(
            QMessageBox.StandardButton.Apply
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        box.button(QMessageBox.StandardButton.Cancel).setText("Back")
        box.setDefaultButton(QMessageBox.StandardButton.Apply)
        return QMessageBox.StandardButton(box.exec())

    # ---- state -> widgets --------------------------------------------------

    def _load_editors(self) -> None:
        self._load_acceleration_prefix_choices()
        for key, editor in self.editors.items():
            editor.blockSignals(True)
            if isinstance(editor, QComboBox):
                editor.setCurrentIndex(max(0, editor.findData(self._draft.value(key))))
            elif isinstance(editor, (QSpinBox, QDoubleSpinBox)):
                editor.setValue(self._draft.value(key))
            elif isinstance(editor, _FilePick):
                editor.setText(self._draft.value(key))
            elif isinstance(editor, QLineEdit):
                editor.setText(_format_db_reference(self._draft.value(key), editor))
            else:
                editor.setChecked(bool(self._draft.value(key)))
            editor.blockSignals(False)
        self._refresh_marks()

    def _load_acceleration_prefix_choices(self) -> None:
        """Offer the prefixes of the drafted acceleration unit (``g`` has no ``k``/``M``) and show the drafted one."""
        prefix_box = self.editors["prefix_acceleration"]
        prefix_box.blockSignals(True)
        prefix_box.clear()
        for label, value in resolve_display_prefix_setting_choices(self._draft.value("global_unit_acceleration")):
            prefix_box.addItem(label, value)
        prefix_box.setCurrentIndex(max(0, prefix_box.findData(self._draft.value("prefix_acceleration"))))
        prefix_box.blockSignals(False)

    def _refresh_units_previews(self) -> None:
        for preview, row in self._unit_previews:
            preview.setText(resolve_units_row_preview(row, self._draft))

    def _refresh_marks(self) -> None:
        self._refresh_units_previews()
        dirty = self._draft.dirty_keys
        for key, label in self._labels.items():
            font = label.font()
            font.setBold(key in dirty)
            label.setFont(font)
        for page in SETTINGS_PAGES:
            for field in page.fields:
                enabled = all(self._draft.value(key) == value for key, value in field.enabled_when)
                self.editors[field.key].setEnabled(enabled)
                self._labels[field.key].setEnabled(enabled)
            item = self._page_items[page.page_id]
            font = item.font(0)
            font.setBold(self._draft.page_is_dirty(page))
            item.setFont(0, font)
        self.btn_apply.setEnabled(bool(dirty))
        self.btn_revert.setEnabled(bool(dirty))

    def _run_reset(self, reset: Callable[[], bool] | None) -> None:
        """A confirmed reset drops every draft and reloads the applied values."""
        if self._read_values is not None and reset is not None and reset():
            self._draft = SettingsDraft(self._read_values())
            self._load_editors()

    def _on_edited(self, key: str, value: Any) -> None:
        self._draft.set_value(key, value)  # the draft also drops a prefix the new unit lacks
        if key == "global_unit_acceleration":
            self._load_acceleration_prefix_choices()
        if key in SETTINGS_IMMEDIATE_KEYS and self._preview is not None:
            self._preview({key: value})
        self._refresh_marks()

    def _on_file_edited(self, key: str, pick: _FilePick, text: str) -> None:
        """Draft the path as the setting keeps it (trimmed, unquoted) and show it so."""
        path = str(resolve_setting_value(key, text))
        pick.setText(path)
        self._on_edited(key, path)

    def _on_tree_changed(self, current: QTreeWidgetItem | None, _previous) -> None:
        if current is None or current.data(0, _PAGE_ROLE) is None:
            return
        page = resolve_settings_page(current.data(0, _PAGE_ROLE))
        result = self._search_results.get(page.page_id)
        if result is not None and any(highlighted for _, highlighted in result.breadcrumb):
            self.breadcrumb.setText(_build_highlighted_text(result.breadcrumb))
        else:
            self.breadcrumb.setText(build_settings_breadcrumb(page))
        self.pages.setCurrentIndex(self._page_index[page.page_id])
        if self._settings is not None:
            self._settings.setValue(_PAGE_KEY, page.page_id)

    def _on_search_changed(self, query: str) -> None:
        self._search_results = {
            result.page_id: result for result in build_settings_search_results(query)}
        for page_id, item in self._page_items.items():
            item.setHidden(page_id not in self._search_results)
        for item in reversed(tuple(self._section_items.values())):
            item.setHidden(all(item.child(i).isHidden() for i in range(item.childCount())))
        for label in self._match_labels.values():
            label.clear()
            label.hide()
        for result in self._search_results.values():
            for key, parts in result.field_matches.items():
                label = self._match_labels[key]
                label.setText(_build_highlighted_text(parts))
                label.show()
        self.pages.setVisible(bool(self._search_results))
        if not self._search_results:
            self.tree.setCurrentItem(None)
            self.breadcrumb.setText("No settings found.")
            return
        page_id = self.page_id if self.page_id in self._search_results else next(iter(self._search_results))
        self.open_page(page_id)
        self._on_tree_changed(self.tree.currentItem(), None)
        self.tree.expandAll()
