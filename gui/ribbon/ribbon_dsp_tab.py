# =====================================================================
# FILE: gui/ribbon/ribbon_dsp_tab.py
# =====================================================================
"""
Shared plumbing between the ACC DSP ribbon tabs (Spectrum, Spectrogram, Order
Tracking, Overall Level) and the Current DSP parameters.

The tabs differ only in which widgets they lay out; the plumbing around it --
show a saved value, write every change at once, and refresh the DSP config held
on AppContext -- lives here so that it cannot drift per tab (audit 02 /
refactor_candidates_3.md, S10).

Every value lives in the Current DSP parameters (`AppContext.dsp_parameters`,
`orchestration.dsp_parameters`, mcp-project §1.358): the tab shows what they
hold, writes every accepted change to them, and its DSP config is the one they
compose (`get_dsp_config`) -- the same one the headless host computes with.

A subclass sets `_settings_attr` (the AppContext attribute readers consult --
Workspace and the drop router read that, never the widget), `_analysis_kind`
and `_ready_widget_name` (the widget built last, used to tell whether
`init_ui()` has progressed far enough to publish), defines `init_ui()`, and may
override `_after_push()` to publish more than the config and
`_sync_dependent_widgets()` to re-derive widget state that follows other
widgets (greyed items, minimums).

Every saved control is bound to its entry of the tab's ribbon DSP fields
(`resolve_ribbon_dsp_fields`, ADR §1.186) with `_bind_field()`: the field gives
its default, a closed-list control its register list (ADR §1.186, QSettings
keeps the label) and a number control its limits.

A tracked tab builds its Tacho Tracking group with `_build_tracking_sweep()`
(#830): the group keeps its own values per tracking mode, every accepted change
refreshes the DSP config like any other control, and reset returns it too.
"""
from typing import Any, Dict

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QDoubleSpinBox, QLineEdit, QWidget

from gui.ribbon.ribbon_widgets import is_being_edited
from gui.ribbon.tracking_sweep_fields import TrackingSweepFields
from orchestration.dsp_parameters import CurrentDspParameters
from view_models.analysis_kinds import (
    DspChoices, RibbonDspField, resolve_dsp_choices, resolve_ribbon_dsp_fields,
)


def _show(widget: QWidget, value: Any) -> None:
    """Put a field value (label, bool, float or str) into its control."""
    if isinstance(widget, QComboBox):
        widget.setCurrentText(value)
    elif isinstance(widget, QCheckBox):
        widget.setChecked(bool(value))
    elif isinstance(widget, QDoubleSpinBox):
        widget.setValue(float(value))
    elif isinstance(widget, QLineEdit):
        widget.setText(str(value))
    else:
        raise TypeError(f"no ribbon field binding for {type(widget).__name__}")


def _change_signal(widget: QWidget):
    """The signal carrying a control's new value in the form QSettings keeps."""
    if isinstance(widget, QComboBox):
        return widget.currentTextChanged
    if isinstance(widget, QCheckBox):
        return widget.toggled
    if isinstance(widget, QDoubleSpinBox):
        return widget.valueChanged
    return widget.textChanged


class RibbonDspTab(QWidget):
    # What the tab computes with, after every change it published -- the DSP
    # config, plus whatever else the tab's compute reads (`resolve_published_settings`).
    # Auto Refresh (#1054) compares one with the next.
    sig_settings_published = Signal(object)

    _settings_attr = ""
    _ready_widget_name = ""
    _analysis_kind = ""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.app_context = parent.app_context
        self.dsp_parameters: CurrentDspParameters = self.app_context.dsp_parameters
        self.dsp_choices: DspChoices = resolve_dsp_choices(self._analysis_kind)
        self.ribbon_fields: Dict[str, RibbonDspField] = {
            field.name: field for field in resolve_ribbon_dsp_fields(self._analysis_kind)}
        self._bound: Dict[str, QWidget] = {}
        self._resetting = False
        self.init_ui()

    # ---- binding ------------------------------------------------------------

    def _bind_field(self, name: str, widget: QWidget, *, save_on_change: bool = True) -> QWidget:
        """
        Show ribbon field `name`'s saved value in `widget` and, unless the tab saves
        it itself (a value it validates first), save every change. A combo with no
        items gets the field's register list, a number control the field's limits.
        """
        field = self.ribbon_fields[name]
        if isinstance(widget, QComboBox) and widget.count() == 0:
            widget.addItems(list(field.choices.labels))
        if isinstance(widget, QDoubleSpinBox):
            # Arrows and the wheel commit at once, a typed number on Enter or
            # leaving the field -- not "0" and "0.2" on the way to "0.25" (#1054).
            widget.setKeyboardTracking(False)
            widget.setDecimals(field.decimals)
            widget.setRange(field.minimum, field.maximum)
        _show(widget, self.dsp_parameters.value(self._analysis_kind, name))
        self._bound[name] = widget
        if save_on_change:
            _change_signal(widget).connect(lambda value, name=name: self._set_val(name, value))
        return widget

    def _build_field_combo(self, name: str) -> QComboBox:
        """A combo for closed-list ribbon field `name`, saved under its key."""
        return self._bind_field(name, QComboBox())

    def _save_field(self, name: str, value) -> None:
        """Save `value` as ribbon field `name` (a control bound without saving)."""
        self._set_val(name, value)

    # ---- reset --------------------------------------------------------------

    def reset_to_defaults(self) -> None:
        """
        Every saved control of the tab, the Tacho Tracking group in every tracking
        mode included, back to its default (`show_saved` after the reset).
        """
        self.dsp_parameters.reset(self._analysis_kind)
        self.show_saved()

    def show_saved(self, keep_edited: bool = False) -> None:
        """
        Show what the Current DSP parameters hold in every saved control -- after a
        reset, or a reload that changed them under the tab (Reset All Settings, the
        Agent's change_dsp_parameters). The controls change as if clicked (so
        whatever listens to them follows), but the DSP config and the display
        settings are published once, after the last one -- never a half-shown tab.

        `keep_edited`: a field the user is typing in keeps the text (mcp-project
        §1.358 b.3); committing it writes it, so the last write wins.
        """
        # Read before showing: a control on its way may write a value in between
        # (F max clamped by the new F min), which the saved one then overwrites.
        saved = {name: self.dsp_parameters.value(self._analysis_kind, name) for name in self._bound}
        self._resetting = True
        try:
            for name, widget in self._bound.items():
                if not (keep_edited and is_being_edited(widget)):
                    _show(widget, saved[name])
            if hasattr(self, "tracking_sweep"):
                self.tracking_sweep.show_saved(keep_edited)
            self._sync_dependent_widgets()
        finally:
            self._resetting = False
        self._push_dsp_config()
        self._emit_display_settings_changed()

    def _sync_dependent_widgets(self) -> None:
        """Hook: re-derive widget state that follows other widgets (after init and reset)."""

    def _emit_display_settings_changed(self) -> None:
        if not self._resetting and hasattr(self, "sig_display_settings_changed"):
            self.sig_display_settings_changed.emit()

    # ---- plumbing -----------------------------------------------------------

    def _build_tracking_sweep(self) -> TrackingSweepFields:
        """The Tacho Tracking group of the tab's Analysis kind."""
        self.tracking_sweep = TrackingSweepFields(
            self.dsp_parameters, self._analysis_kind, self.ribbon_fields, self)
        self.tracking_sweep.sig_changed.connect(self._push_dsp_config)
        return self.tracking_sweep

    def _resolve_choice_value(self, name: str, combo: QComboBox):
        """The DSP value behind `combo`'s current label for DSP parameter `name`."""
        return self.dsp_choices.parameter(name).resolve_value(combo.currentText())

    def _set_val(self, name: str, val):
        self.dsp_parameters.apply(self._analysis_kind, {name: val})
        # Every control funnels through here, so this is the one place that keeps
        # AppContext current for the readers that never look at this widget.
        self._push_dsp_config()

    def get_dsp_config(self) -> Any:
        """The DSP config this tab computes with, as the Current DSP parameters compose it."""
        return self.dsp_parameters.build_config(self._analysis_kind)

    def _push_dsp_config(self):
        if self._resetting or not hasattr(self, self._ready_widget_name):
            return
        setattr(self.app_context, self._settings_attr, self.get_dsp_config())
        self._after_push()
        self.sig_settings_published.emit(self.resolve_published_settings())

    def _after_push(self):
        """Hook for a tab that publishes more than its DSP config."""

    def resolve_published_settings(self) -> Any:
        """What `sig_settings_published` carries: the DSP config; a tab whose
        compute reads more than that adds it (a mapping is fine)."""
        return self.get_dsp_config()
