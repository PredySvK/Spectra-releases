"""
NumberEdit: a field that holds a number and shows it as text.

The text only shows the number; it is never read back in its place. A number
given to the field comes back unchanged until the user types another one, and
a typed number comes back exactly as typed. A display that rounded (a fixed
count of decimals, six significant digits) would otherwise change a value
nobody touched: Apply in Properties turned 0.00001 into 0.0 (AS07) and the
Tracking range turned 1500.123 into 1500.12 (S27-1).

The number is shown in the shortest text that reads back as the same float
("0.123456789", "1e-05", "12800"). A decimal comma is taken as a point and
shown as a point once the entry is finished.
"""
from typing import Optional

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import QLineEdit, QWidget

from view_models.number_text import parse_number_text

# Any finite decimal number, with an optional exponent.
ANY_NUMBER = r"^[+-]?(\d+([.,]\d*)?|[.,]\d+)([eE][+-]?\d{1,3})?$"


def _format(value: Optional[float]) -> str:
    if value is None:
        return ""
    text = repr(float(value))
    return text[:-2] if text.endswith(".0") else text


class NumberEdit(QLineEdit):
    """`set_number` shows a number, `number()` hands back the number the field
    stands for. `pattern` is what may be typed; an empty match means "no
    number" (None)."""

    def __init__(self, pattern: str = ANY_NUMBER, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setValidator(QRegularExpressionValidator(QRegularExpression(pattern), self))
        self._number: Optional[float] = None
        self._shown = ""
        self.editingFinished.connect(self._on_editing_finished)

    def set_number(self, value: Optional[float]) -> None:
        self._number = None if value is None else float(value)
        self._shown = _format(self._number)
        self.setText(self._shown)

    def number(self) -> Optional[float]:
        """The held number while the text is the one it was shown as, or the text
        is not a finished entry; otherwise the typed number."""
        text = self.text()
        if text.strip() == self._shown or not self.hasAcceptableInput():
            return self._number
        if not text.strip():
            return None
        typed = parse_number_text(text)
        return self._number if typed is None else typed

    def has_typed_text(self) -> bool:
        """Whether the text is not the number last shown: typed and not yet committed."""
        return self.text().strip() != self._shown

    def _on_editing_finished(self) -> None:
        typed = self.number()
        if typed != self._number or self.text() != self._shown:
            self.set_number(typed)
