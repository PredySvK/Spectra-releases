"""
Step 3 of the wizard, "Texts → roles" (#1031): a slot per role -- Channel
name, Axis, Order (an order cut), Sample rate (a time signal whose rate is in a
text) -- filled first by the guess from how the chips change, and the table of
what the roles make of every channel, which goes under the preview.

"+ Pick" (first in its slot) arms a slot; a click on a header cell or on the Sheet /
File / Folder text above the grid then offers that text's chips. Without an
armed slot the click offers every role for every chip. ✕ on a slot chip takes
only that one role. Name chips go in text order and are dragged to another
place; "‿" between two says the text between them stays, and the axis is the
locked last chip. Everything here draws `RoleSlots.resolve_view()` and hands
each click to RoleSlots as the chip it showed (`ShownChip`) or a slot chip's
place; what that changes comes back through TemplateWizardJobs, and the view is
cheap, so it is redrawn on the GUI thread at once.
"""

import os
from typing import Optional, Tuple

from PySide6.QtCore import QMimeData, QPoint, Qt, Signal
from PySide6.QtGui import QDrag, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QTableWidget,
    QToolButton, QVBoxLayout, QWidget,
)

from core.import_template import ROLE_AXIS, ROLE_FIELDS, ROLE_NAME, ROLE_ORDER, ROLE_SAMPLE_RATE
from io_modules.import_template import NAME_JOIN
from orchestration.import_template import TemplateWizardJobs
from view_models.import_template import CutAsk, FieldAsk, RoleSlots, RolesView, ShownChip

from ._choices import fill_channel_preview
from ._cut_dialog import CutDialog
from ._field_dialog import FieldDialog
from ._role_chips import CHANGE_LABELS, ROLE_COLORS, ROLE_LABELS, role_chip_style, role_tint_over_base
from ._sample_grid import RED, SampleGridPane, muted_color

_NAME_CHIP_MIME = "application/x-spectra-name-chip"
_SLOT_NAMES = {ROLE_NAME: "WizardSlotName", ROLE_AXIS: "WizardSlotAxis", ROLE_ORDER: "WizardSlotOrder",
               ROLE_SAMPLE_RATE: "WizardSlotSampleRate", ROLE_FIELDS: "WizardSlotMetadata"}


class _NameChip(QFrame):
    """A name chip in its slot: dragged to another place of the name, ✕ takes it out of the name."""

    removed = Signal()

    def __init__(self, index: int, text: str, tooltip: str, parent=None):
        super().__init__(parent)
        self.index = index
        self._pressed: Optional[QPoint] = None
        self.setObjectName("chip")
        self.setStyleSheet(f"QFrame#chip {{ {role_chip_style(ROLE_NAME)} }}")
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip(tooltip + "\ndrag = another place in the name · ✕ = out of the name · right click = split")
        line = QHBoxLayout(self)
        line.setContentsMargins(4, 0, 0, 0)
        line.addWidget(QLabel(text))
        cross = QToolButton()
        cross.setText("✕")
        cross.setAutoRaise(True)
        cross.clicked.connect(self.removed.emit)
        line.addWidget(cross)

    def mousePressEvent(self, event) -> None:
        self._pressed = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._pressed is None or (event.position().toPoint() - self._pressed).manhattanLength() \
                < QApplication.startDragDistance():
            return
        self._pressed = None
        mime = QMimeData()
        mime.setData(_NAME_CHIP_MIME, str(self.index).encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
        drag.exec(Qt.DropAction.MoveAction)


class _NameRow(QWidget):
    """The name slot's line; a name chip dropped on it goes where it was dropped."""

    moved = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.line = QHBoxLayout(self)
        self.line.setContentsMargins(0, 0, 0, 0)

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(_NAME_CHIP_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat(_NAME_CHIP_MIME):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        index = int(bytes(event.mimeData().data(_NAME_CHIP_MIME)).decode())
        x = event.position().x()
        others = [chip for chip in self.findChildren(_NameChip) if chip.index != index]
        to = sum(1 for chip in others if chip.geometry().center().x() < x)
        event.acceptProposedAction()
        if to != index:
            self.moved.emit(index, to)


class RoleChannelPreview(QTableWidget):
    """What the roles make of every channel, under the preview; a click on a row is `channel_selected`."""

    channel_selected = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.verticalHeader().setVisible(False)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setStretchLastSection(True)
        self.cellClicked.connect(lambda row, _column: self.channel_selected.emit(row))

    def fill_rows(self, rows, labels, selected: int) -> None:
        self.blockSignals(True)
        fill_channel_preview(self, labels, rows, RED)
        self.blockSignals(False)
        self.select_channel(selected)

    def select_channel(self, channel: int) -> None:
        """Marks a channel's row without telling `channel_selected`."""
        self.blockSignals(True)
        if 0 <= channel < self.rowCount():
            self.selectRow(channel)
        self.blockSignals(False)


class RolesStep(QWidget):
    """Step 3: the role slots over the preview `grid`; `channel_preview` is the table the dialog puts under it."""

    def __init__(self, jobs: TemplateWizardJobs, grid: SampleGridPane, parent=None):
        super().__init__(parent)
        self.jobs, self.grid = jobs, grid
        self.picking: Optional[str] = None
        self.view: Optional[RolesView] = None
        self._turned_to: Optional[int] = None       # the channel whose sheet the preview was turned to
        self._preview_shown = None
        self._order_edit: Optional[QLineEdit] = None
        self._order_typing: Optional[Tuple[str, int]] = None      # (text, cursor) of the order field being typed in
        layout = QVBoxLayout(self)
        self.slots_box = QFrame()
        self.slots_box.setFrameShape(QFrame.Shape.StyledPanel)
        self.slots = QGridLayout(self.slots_box)
        self.slots.setColumnStretch(1, 1)
        layout.addWidget(self.slots_box)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet(f"color:{RED}; font-weight:bold;")
        layout.addWidget(self.warning)
        self.status = QLabel()
        self.status.setObjectName("WizardRolesHint")  # Help figure target
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch(1)
        self.channel_preview = RoleChannelPreview()
        self.channel_preview.setObjectName("WizardRoleResults")  # Help figure target
        self.channel_preview.channel_selected.connect(self.select_channel)
        grid.text_clicked.connect(self._on_text)
        grid.channel_clicked.connect(self.select_channel)
        self.escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=lambda: self._pick(None))
        self.escape.setContext(Qt.ShortcutContext.WindowShortcut)
        self.escape.setEnabled(False)

    # ---- what is shown -------------------------------------------------------------------

    @property
    def role_slots(self) -> Optional[RoleSlots]:
        wizard = self.jobs.wizard
        return wizard.slots if wizard is not None else None

    def refresh(self) -> None:
        """Draws the slots, the marks in the preview and the channel preview of RoleSlots' view."""
        slots = self.role_slots
        view = self.view = slots.resolve_view() if slots is not None else None
        self._clear_slots()
        if view is None:
            self.status.setText("The texts are being split into chips…" if slots is not None else "")
            self.warning.setVisible(False)
            self.channel_preview.fill_rows([], [], -1)
            self._preview_shown, self._turned_to = None, None
            self.grid.show_roles(None, None)
            return
        if view.selected != self._turned_to:
            self._turned_to = view.selected
            channel = view.channel
            self.grid.show_sheet((channel.path, channel.sheet),
                                 tuple(column for column in (channel.x_column, channel.y_column) if column >= 0))
        for row, kind in enumerate(view.kinds):
            head = QLabel(f"<b>{ROLE_LABELS[kind]}</b>")
            head.setStyleSheet(f"color:{ROLE_COLORS[kind]};")
            self.slots.addWidget(head, row, 0)
            slot = self._slot(kind, view)
            slot.setObjectName(_SLOT_NAMES[kind])  # Help figure target
            self.slots.addWidget(slot, row, 1)
        twice = view.axis_in_name
        self.warning.setText(f"⚠ The axis chip is also in the name of {twice} of {view.channel_count} channel(s), "
                             f"so the axis would be in the name twice: take it out of the name." if twice else "")
        self.warning.setVisible(bool(twice))
        channel = view.channel
        if self.picking:
            self.status.setText(f"Picking the <b>{ROLE_LABELS[self.picking]}</b>: click a header cell, or the "
                                f"Sheet / File / Folder text above the preview, and choose the chip (Esc: stop).")
        else:
            self.status.setText(
                f"<span style='color:{muted_color().name()}'>The slots show the selected channel "
                f"({os.path.basename(channel.path)} › {channel.sheet}, column {channel.y_column + 1}). A click on a "
                f"text in the preview offers its chips; a click on a row of the table selects its channel.</span>")
        self.grid.show_roles(slots, view)
        if view.channel_preview is not self._preview_shown:     # the same roles on the same chips: nothing to refill
            self._preview_shown = view.channel_preview
            shown = view.channel_preview
            self.channel_preview.fill_rows(shown.rows, shown.labels, view.selected)
        else:
            self.channel_preview.select_channel(view.selected)
        if self._order_typing is not None and self._order_edit is not None:
            text, cursor = self._order_typing
            self._order_edit.setText(text)
            self._order_edit.setFocus()
            self._order_edit.setCursorPosition(cursor)
        self._order_typing = None

    def _clear_slots(self) -> None:
        edit = self._order_edit
        # The slots are rebuilt on every change, typing the order too: its field keeps what is typed in it.
        self._order_typing = (edit.text(), edit.cursorPosition()) if edit is not None and edit.hasFocus() else None
        self._order_edit = None
        while self.slots.count():
            widget = self.slots.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()

    def _slot(self, kind: str, view: RolesView) -> QWidget:
        box = _NameRow() if kind == ROLE_NAME else QWidget()
        line = box.line if kind == ROLE_NAME else QHBoxLayout(box)
        line.setContentsMargins(0, 0, 0, 0)
        slot, slots = view.resolve_slot(kind), self.role_slots
        if kind == ROLE_NAME:
            box.moved.connect(slots.move_name_chip)
            for chip in slot.chips:
                if chip.index:
                    joiner = QLabel("‿" if chip.joined else NAME_JOIN)
                    joiner.setToolTip("next to each other in the text: the text between them stays" if chip.joined
                                      else f"joined by '{NAME_JOIN}'")
                    line.addWidget(joiner)
                widget = _NameChip(chip.index, chip.text, _tooltip(chip))
                widget.removed.connect(lambda index=chip.index: slots.drop_slot_chip(ROLE_NAME, index))
                self._offer_menu_on_right_click(widget, ROLE_NAME, chip.index, chip.flip)
                line.addWidget(widget)
            if view.axis:
                line.addWidget(QLabel(NAME_JOIN))
                locked = QLabel(f"🔒 {view.axis}")
                locked.setStyleSheet(f"border:1px solid {ROLE_COLORS[ROLE_AXIS]}; border-radius:9px; "
                                     f"padding:2px 8px; background:{role_tint_over_base(ROLE_AXIS, 40)};")
                locked.setToolTip("The axis is always the last part of the name.")
                line.addWidget(locked)
            shown = (f"<b>{view.name}</b>" if not view.name_problem
                     else f"<span style='color:{RED}'>{view.name_problem}</span>")
            line.addWidget(QLabel(f"  =  {shown}"))
        elif kind == ROLE_FIELDS:
            for field in slot.fields:
                line.addWidget(self._field_chip(field))
        else:
            for chip in slot.chips:
                widget = QToolButton()
                widget.setText(f"{chip.text}   ✕")
                widget.setToolTip(_tooltip(chip) + "\nclick = take this role off · right click = more")
                self._offer_menu_on_right_click(widget, kind, chip.index, chip.flip)
                widget.setStyleSheet(f"QToolButton {{ {role_chip_style(kind)} }}")
                widget.clicked.connect(lambda _=False, index=chip.index: slots.drop_slot_chip(kind, index))
                line.addWidget(widget)
        pick = QToolButton()
        pick.setText("… click a text in the preview (Esc: stop)" if self.picking == kind else "+ Pick")
        pick.setToolTip("Pick a chip for this slot: click a text in the preview")
        pick.setStyleSheet(f"QToolButton {{ {role_chip_style(kind, picking=self.picking == kind, dashed=True)} }}")
        pick.clicked.connect(lambda _=False: self._pick(None if self.picking == kind else kind))
        line.insertWidget(0, pick)      # first in the slot, where it does not move as chips come and go
        if kind == ROLE_ORDER:
            line.addWidget(QLabel("  or the same for all:"))
            fixed = QLineEdit(f"{view.fixed_order:g}" if view.fixed_order > 0 else "")
            fixed.setMaximumWidth(70)
            fixed.setToolTip("One order for every channel, used while no chip is the order")
            fixed.textEdited.connect(slots.fix_order)       # every keystroke counts, no Enter needed
            line.addWidget(fixed)
            self._order_edit = fixed
        line.addStretch(1)
        return box

    def _field_chip(self, field) -> QWidget:
        """A field in the slot: its name and the selected channel's value; a click edits it, ✕ takes it off."""
        slots = self.role_slots
        frame = QFrame()
        frame.setObjectName("chip")
        frame.setStyleSheet(f"QFrame#chip {{ {role_chip_style(ROLE_FIELDS)} }}")
        line = QHBoxLayout(frame)
        line.setContentsMargins(0, 0, 0, 0)
        edit = QToolButton()
        edit.setText(f"{field.field.field} = {field.value}")
        edit.setAutoRaise(True)
        edit.setToolTip(_tooltip(field) + "\nclick = edit the field")
        edit.clicked.connect(lambda _=False: self._ask_field(slots.offer_slot_field(field.index)))
        self._offer_menu_on_right_click(edit, ROLE_FIELDS, field.index, field.flip)
        line.addWidget(edit)
        cross = QToolButton()
        cross.setText("✕")
        cross.setAutoRaise(True)
        cross.setToolTip("take this field off")
        cross.clicked.connect(lambda _=False: slots.drop_slot_chip(ROLE_FIELDS, field.index))
        line.addWidget(cross)
        return frame

    def _ask_field(self, ask: Optional[FieldAsk]) -> None:
        """Asks for the name, value and kind of a field from a chip, then hands it to RoleSlots."""
        if ask is None:
            return
        dialog = FieldDialog(ask.ref, ask.offer, ask.existing, self)
        if dialog.exec():
            self.role_slots.set_field(dialog.field())

    def _offer_menu_on_right_click(self, widget: QWidget, kind: str, index: int, flip: str) -> None:
        widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        widget.customContextMenuRequested.connect(
            lambda _pos: self.slot_chip_menu(kind, index, flip).exec(self.cursor().pos()))

    def slot_chip_menu(self, kind: str, index: int, flip: str) -> QMenu:
        """A slot chip's menu: split it, and -- in a text whose chip count varies -- count it from the other end."""
        slots = self.role_slots
        menu = QMenu(self)
        menu.addAction("Split this chip…").triggered.connect(
            lambda _=False: self.split(slots.offer_slot_cuts(kind, index)))
        if flip:
            action = menu.addAction(flip)
            action.setToolTip("The headers have different numbers of chips: count this chip from the other end "
                              "of its text.")
            action.triggered.connect(lambda _=False: slots.flip_slot_chip(kind, index))
        return menu

    def split(self, ask: Optional[CutAsk]) -> None:
        """Opens the editor of a chip's own cuts; what it says goes to RoleSlots."""
        if ask is None:
            return
        dialog = CutDialog(ask, self)
        if dialog.exec():
            self.role_slots.set_cuts(ask, dialog.cuts())

    # ---- the user's clicks -----------------------------------------------------------------

    def select_channel(self, channel: int) -> None:
        """Selects a channel: the slots show its chips and the preview its sheet."""
        slots = self.role_slots
        if slots is not None:
            slots.select(channel)

    def stop_picking(self) -> None:
        if self.picking is not None:
            self._pick(None)

    def _pick(self, kind: Optional[str]) -> None:
        self.picking = kind
        self.escape.setEnabled(kind is not None)
        self.refresh()

    def _on_text(self, channel: int, key) -> None:
        """A click on a text in the preview: its chips, for the armed slot or for any role."""
        slots = self.role_slots
        if slots is None or self.view is None:
            return
        slots.select(channel)
        text = slots.resolve_text(channel, key)
        if not text.chips:
            return
        menu = QMenu(self)
        kind = self.picking
        if kind is not None:
            title = menu.addAction(f"Which chip is the {ROLE_LABELS[kind]}?")
            title.setEnabled(False)
        for chip in text.chips:
            held = ", ".join(ROLE_LABELS[other] for other in chip.kinds)
            label = f"{chip.text}    — {CHANGE_LABELS.get(chip.change, '')}" + (f"   (now: {held})" if held else "")
            if kind is not None:
                menu.addAction(label).triggered.connect(lambda _=False, shown=chip.shown: self._give(kind, shown))
                continue
            sub = menu.addMenu(label)
            for other in self.view.kinds:
                action = sub.addAction(ROLE_LABELS[other])
                action.setCheckable(True)
                action.setChecked(other in chip.kinds)
                action.triggered.connect(lambda checked, shown=chip.shown, other=other: (
                    self._set_role(other, shown) if checked else slots.drop_role(other, shown)))
        menu.addSeparator()
        first_pieces = {}
        for chip in text.chips:
            first_pieces.setdefault(chip.chip, chip)        # a piece is split as its whole chip
        for chip in first_pieces.values():
            menu.addAction(f"Split chip {chip.chip + 1}…").triggered.connect(
                lambda _=False, shown=chip.shown: self.split(slots.offer_cuts(shown)))
        menu.exec(self.cursor().pos())

    def _give(self, kind: str, shown: ShownChip) -> None:
        self.picking = None
        self.escape.setEnabled(False)
        self._set_role(kind, shown)

    def _set_role(self, kind: str, shown: ShownChip) -> None:
        """Gives a shown chip a role; a field needs its name and value first, from the chip it will take."""
        if kind == ROLE_FIELDS:
            self._ask_field(self.role_slots.offer_field(shown))
        else:
            self.role_slots.take_role(kind, shown)


def _tooltip(chip) -> str:
    """Where a slot chip is from and how it changes across the samples."""
    change = CHANGE_LABELS.get(chip.change, "")
    return chip.where + (f" · {change}" if change else "")
