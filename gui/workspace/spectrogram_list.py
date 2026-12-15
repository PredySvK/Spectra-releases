"""
The list of a graph's spectrograms, a panel beside its image (dock §1.380 b.1):
one row per spectrogram the Trace filter lets through, named by its Curve name,
the Shown spectrogram marked. A click on a row picks it; Up and Down step
through the rows, as the list itself moves its current row. The gear in the
header opens the graph's Legend Settings, which the names follow.

The list only shows what the dock hands it and reports the pick; which
spectrogram is shown, and reading its values in the background, stay with the
graph's content and the workspace. Runs synchronously on the GUI thread: it
rebuilds a few dozen rows of text.
"""

from typing import Callable, Sequence

from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QToolButton, QVBoxLayout,
)

# Wide enough for "[file] channel [unit]" of a usual measurement; longer names elide.
SPECTROGRAM_LIST_WIDTH_PX = 260
_SHOWN_MARK = "◉ "
_OTHER_MARK = "○ "


class SpectrogramList(QFrame):
    """The panel; ``on_pick(row)`` is called when the user picks a row -- the
    dock finds the spectrogram listed there now, since the graph may have
    swapped the object for one with the same identity --, ``on_settings()``
    when the gear is clicked."""

    def __init__(self, on_pick: Callable[[int], None], on_settings: Callable[[], None],
                 parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SpectrogramList")
        self.setFixedWidth(SPECTROGRAM_LIST_WIDTH_PX)
        self._on_pick = on_pick
        self.header = QLabel()
        self.settings_button = QToolButton()
        self.settings_button.setText("⚙")
        self.settings_button.setToolTip("Legend Settings…")
        self.settings_button.setAutoRaise(True)
        self.settings_button.clicked.connect(on_settings)
        self.rows = QListWidget()
        self.rows.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.rows.currentRowChanged.connect(self._picked)

        top = QHBoxLayout()
        top.setContentsMargins(6, 2, 2, 2)
        top.addWidget(self.header, 1)
        top.addWidget(self.settings_button)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addLayout(top)
        column.addWidget(self.rows, 1)

    def show_listing(self, names: Sequence[str], shown_row: int) -> None:
        """Show one row per Curve name in ``names``, in content order, the
        row ``shown_row`` marked and current (-1: none). Picks nothing."""
        self.header.setText(f"<b>Spectrograms</b> ({len(names)})")
        self.rows.blockSignals(True)
        try:
            self.rows.clear()
            for row, name in enumerate(names):
                is_shown = row == shown_row
                item = QListWidgetItem((_SHOWN_MARK if is_shown else _OTHER_MARK) + name)
                item.setToolTip(name)
                font = item.font()
                font.setBold(is_shown)
                item.setFont(font)
                self.rows.addItem(item)
            self.rows.setCurrentRow(shown_row)
        finally:
            self.rows.blockSignals(False)

    def _picked(self, row: int) -> None:
        if row >= 0:
            self._on_pick(row)
