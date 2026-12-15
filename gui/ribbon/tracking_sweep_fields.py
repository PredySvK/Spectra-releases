# =====================================================================
# FILE: gui/ribbon/tracking_sweep_fields.py
# =====================================================================
"""
The ribbon's Tacho Tracking group: the Tracking sweep of a tracked analysis
(tracking mode, step, direction and Tracking range), for the Spectrogram,
Order Tracking and Overall Level tabs (#830).

A tab hands over its Current DSP parameters, Analysis kind and ribbon DSP
fields and gets back the group to lay out. The values live in the Current DSP
parameters, which also compose them into the tab's DSP config; the group shows
them and writes every accepted change: the step and the Tracking range are
remembered per tracking mode (ribbon fields `step_rpm` / `step_time`,
`rpm_min` / `rpm_max`, `time_start` / `time_end`), the labels follow the mode,
and the direction greys out in Free Run, which has none. An analysis without
Free Run (Order Tracking) gets the group without the mode choice.

The Tracking range is one pair of fields showing the range of the shown mode.
Empty means auto (None). A pair whose minimum is at or above its maximum is
refused as it is entered: the field just edited goes back to its last accepted
value and a tooltip says why, so a computation that cannot succeed is never
started. A bound is held as a number and shown with every digit it has
(`NumberEdit`): the config gets exactly what was entered (S27-1). Only the shown
mode's range reaches the config.
"""
from typing import Dict, Optional, Tuple

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QGridLayout, QLabel, QToolTip, QVBoxLayout

from gui.number_edit import NumberEdit
from gui.ribbon.ribbon_widgets import RibbonGroup, is_being_edited, labeled_column
from orchestration.dsp_parameters import CurrentDspParameters
from view_models.analysis_kinds import TRACKING_RANGE_FIELDS, RibbonDspField

# Digits with an optional decimal part, or nothing at all (auto). A
# QDoubleValidator treats an empty field as unfinished and never reports it as
# entered, so clearing a field back to auto would not take.
_NUMBER_OR_EMPTY = r"^(\d{1,7}([.,]\d{0,3})?)?$"

# tracking mode -> its wording
_MODES = {
    "rpm": {
        "step_label": "Step [RPM]",
        "range_labels": ("Min [RPM]", "Max [RPM]"),
        "range_tooltips": ("Lowest rpm that counts; empty = auto",
                           "Highest rpm that counts; empty = auto"),
        "refusal": "Min must be below Max. Leave a field empty for auto.",
    },
    "time": {
        "step_label": "Step [s]",
        "range_labels": ("Start [s]", "End [s]"),
        "range_tooltips": ("Time on the time axis the analysis starts at; empty = start of the record",
                           "Time on the time axis the analysis ends at; empty = end of the record"),
        "refusal": "Start must be before End. Leave a field empty for auto.",
    },
}

_TOOLTIP_WITH_FREE_RUN = (
    "RPM Tracked resamples onto engine speed; Free Run keeps the time axis. "
    "Step, ramp and range are remembered per mode.")
_TOOLTIP_RPM_ONLY = "RPM step, ramp and rpm range the tacho is followed over"


class TrackingSweepFields(QObject):
    """The Tacho Tracking group of one tab; `sig_changed` fires after any accepted change is saved."""

    sig_changed = Signal()

    def __init__(self, dsp_parameters: CurrentDspParameters, analysis_kind: str,
                 ribbon_fields: Dict[str, RibbonDspField], parent=None):
        super().__init__(parent)
        self._parameters = dsp_parameters
        self._kind = analysis_kind
        self._fields = ribbon_fields
        self._accepted: Tuple[Optional[float], Optional[float]] = (None, None)

        self.combo_tracking_mode: Optional[QComboBox] = None
        if "tracking_mode" in ribbon_fields:
            self.combo_tracking_mode = self._build_combo("tracking_mode")

        self.lbl_step = QLabel()
        self.spin_step = QDoubleSpinBox()
        # A typed step commits on Enter or leaving the field (#1054).
        self.spin_step.setKeyboardTracking(False)
        self.lbl_direction = QLabel("Ramp")
        self.combo_direction = self._build_combo("direction")
        self.lbl_min = QLabel()
        self.lbl_max = QLabel()
        self.edit_min = self._build_edit()
        self.edit_max = self._build_edit()

        self.group = self._build_group()
        self._show_mode()

        if self.combo_tracking_mode is not None:
            self.combo_tracking_mode.currentTextChanged.connect(self._on_mode_changed)
        self.spin_step.valueChanged.connect(self._on_step_changed)
        self.combo_direction.currentTextChanged.connect(self._on_direction_changed)

    def resolve_tracking_mode(self) -> str:
        return self._parameters.resolve_tracking_mode(self._kind)

    def show_saved(self, keep_edited: bool = False) -> None:
        """
        Show the saved values again -- the mode, the direction and the shown mode's
        step and Tracking range -- without `sig_changed` (after a reset the tab
        publishes its config once). `keep_edited`: the step or a range bound the
        user is typing in keeps its text.
        """
        for combo, name in ((self.combo_tracking_mode, "tracking_mode"),
                            (self.combo_direction, "direction")):
            if combo is None:
                continue
            combo.blockSignals(True)
            combo.setCurrentText(self._get(name))
            combo.blockSignals(False)
        self._show_mode(keep_edited)

    def _get(self, name: str):
        return self._parameters.value(self._kind, name)

    def _set(self, changes: Dict[str, object]) -> None:
        self._parameters.apply(self._kind, changes)

    def _build_combo(self, name: str) -> QComboBox:
        combo = QComboBox()
        combo.addItems(list(self._fields[name].choices.labels))
        combo.setCurrentText(self._get(name))
        return combo

    def _build_edit(self) -> NumberEdit:
        edit = NumberEdit(_NUMBER_OR_EMPTY)
        edit.setPlaceholderText("auto")
        edit.setMaximumWidth(80)
        edit.editingFinished.connect(lambda: self._on_range_edited(edit))
        return edit

    def _build_group(self) -> RibbonGroup:
        # One grid in every tab:  Tracking Mode | Step (over Min + Max)
        #                          Ramp          | Min  | Max
        # An analysis without Free Run shows the Tracking Mode greyed out on
        # RPM Tracked, so the group looks the same in every tab.
        top = Qt.AlignmentFlag.AlignTop
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(0)

        def cell(label, widget) -> QVBoxLayout:
            return labeled_column([(label, widget)])

        if self.combo_tracking_mode is None:
            group = RibbonGroup("Tacho Tracking", tooltip=_TOOLTIP_RPM_ONLY)
            mode_widget = QComboBox()
            mode_widget.addItems(["RPM Tracked", "Free Run (Time)"])  # same width as the live combo
            mode_widget.setEnabled(False)
        else:
            group = RibbonGroup("Tacho Tracking", tooltip=_TOOLTIP_WITH_FREE_RUN)
            mode_widget = self.combo_tracking_mode
        grid.addLayout(cell("Tracking Mode", mode_widget), 0, 0, top)
        grid.addLayout(cell(self.lbl_step, self.spin_step), 0, 1, 1, 2, top)
        grid.addLayout(cell(self.lbl_direction, self.combo_direction), 1, 0, top)
        grid.addLayout(cell(self.lbl_min, self.edit_min), 1, 1, top)
        grid.addLayout(cell(self.lbl_max, self.edit_max), 1, 2, top)
        group.body.addLayout(grid)
        return group

    def _show_mode(self, keep_edited: bool = False) -> None:
        """Word the group for the current mode and show the step and range saved for it
        (but where the user is typing, with `keep_edited`)."""
        mode = self.resolve_tracking_mode()
        wording = _MODES[mode]
        step = self._fields[f"step_{mode}"]

        self.spin_step.blockSignals(True)
        self.lbl_step.setText(wording["step_label"])
        self.spin_step.setDecimals(step.decimals)
        self.spin_step.setRange(step.minimum, step.maximum)
        if not (keep_edited and is_being_edited(self.spin_step)):
            self.spin_step.setValue(self._get(step.name))
        self.spin_step.blockSignals(False)

        self.lbl_direction.setEnabled(mode == "rpm")
        self.combo_direction.setEnabled(mode == "rpm")

        self._range_names = TRACKING_RANGE_FIELDS[mode]
        self._refusal = wording["refusal"]
        self.lbl_min.setText(wording["range_labels"][0])
        self.lbl_max.setText(wording["range_labels"][1])
        self.edit_min.setToolTip(wording["range_tooltips"][0])
        self.edit_max.setToolTip(wording["range_tooltips"][1])
        self._show_range(*self._parameters.resolve_tracking_range(self._kind, mode),
                         keep_edited=keep_edited)

    def _show_range(self, low: Optional[float], high: Optional[float], *,
                    keep_edited: bool = False) -> None:
        self._accepted = (low, high)
        for edit, value in ((self.edit_min, low), (self.edit_max, high)):
            if not (keep_edited and is_being_edited(edit)):
                edit.set_number(value)

    def _on_mode_changed(self, label: str) -> None:
        self._set({"tracking_mode": label})
        self._show_mode()
        self.sig_changed.emit()

    def _on_step_changed(self, value: float) -> None:
        self._set({f"step_{self.resolve_tracking_mode()}": value})
        self.sig_changed.emit()

    def _on_direction_changed(self, label: str) -> None:
        self._set({"direction": label})
        self.sig_changed.emit()

    def _on_range_edited(self, edit: NumberEdit) -> None:
        low, high = self.edit_min.number(), self.edit_max.number()
        if (low, high) == self._accepted:
            return
        if low is not None and high is not None and low >= high:
            self._show_range(*self._accepted)
            QToolTip.showText(edit.mapToGlobal(edit.rect().bottomLeft()), self._refusal, edit)
            return
        self._show_range(low, high)
        # Both bounds are saved before one emit: a config holding the new
        # minimum with the old maximum is never published in between.
        self._set({name: "" if value is None else value
                   for name, value in zip(self._range_names, (low, high), strict=True)})
        self.sig_changed.emit()
