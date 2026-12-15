# =====================================================================
# FILE: gui/dialogs/signal_preview.py
# =====================================================================
"""
Preview handler for the Signal Generator dialog.
Acts as the bridge between the dumb View (UI) and the core Math models.
Handles debounce timing, live preview calculations, and dynamic view scaling.
Forces strict Auto-Ranging on plots to prevent viewport lock-ups during axis swaps.

The live preview builds the same full-length arrays the export does, so it runs
as a quiet background job over the JobRunner port (see
io_modules.signal_generation.compute_preview_arrays) rather than on the GUI
thread -- otherwise every parameter edit at a high sampling rate would freeze the
dialog while tens of millions of samples are regenerated.
The handler is the dialog's Job owner (background-work §1.412), opened below the
one it is handed: a newer preview replaces the in-flight one, and `shutdown()`
ends the owner, so nothing of a preview lands once the dialog is closed.
All internal documentation strings and variable labels are standardly written in English.
"""

from PySide6.QtCore import QTimer
import pyqtgraph as pg

from gui.appearance import GRAPH_TOKENS
from core.jobs import job_step
from gui.job_owner import end_when_destroyed
from orchestration.job_owner import DIALOG_CLOSED, JobOwner, JobOwnerLevel, WorkKind
from io_modules.signal_generation import compute_preview_arrays, compute_preview_start_rpm

# The live preview: only the preview of the parameters shown now is wanted.
SIGNAL_PREVIEW = WorkKind("signal_preview", replaces=True)
# Curve palette indices of the red and the amber hue, readable on either Graph theme.
_RPM_PALETTE_INDEX = 0
_VIBRATION_PALETTE_INDEX = 10


class SignalPreviewHandler:
    """`owner`: the Job owner the dialog's own lives below (the application's)."""

    def __init__(self, view, owner: JobOwner):
        self.view = view
        self._jobs = jobs = owner.open(JobOwnerLevel.TAB, "Signal Generator")
        end_when_destroyed(view, lambda: jobs.end(DIALOG_CLOSED))
        self.preview_timer = QTimer()
        self.preview_timer.setSingleShot(True)
        self.preview_timer.timeout.connect(self.update_live_preview)

        self._bind_signals()

        # Enforce "View All" on startup
        self.set_view_all()

    def _bind_signals(self):
        self.view.sig_parameters_changed.connect(self.trigger_preview_update)
        self.view.btn_view_all.clicked.connect(self.set_view_all)
        self.view.btn_view_4p.clicked.connect(self.set_view_4_periods)
        self.view.tabs_channels.currentChanged.connect(self.trigger_preview_update)

    def trigger_preview_update(self):
        self.preview_timer.start(300)

    def set_view_all(self):
        params = self.view.get_generation_parameters()
        self.view.spin_prev_start.blockSignals(True)
        self.view.spin_prev_end.blockSignals(True)
        self.view.spin_prev_start.setValue(0.0)
        self.view.spin_prev_end.setValue(params["duration"])
        self.view.spin_prev_start.blockSignals(False)
        self.view.spin_prev_end.blockSignals(False)
        self.trigger_preview_update()

    def set_view_4_periods(self):
        components = self.view.get_active_channel_components()
        if not components:
            return

        params = self.view.get_generation_parameters()
        start_time = params["prev_start"]
        duration = params["duration"]

        current_rpm = compute_preview_start_rpm(params, start_time)

        if current_rpm <= 0:
            current_rpm = 60.0

        min_freq = float('inf')

        for comp in components:
            c_type = comp["type"]
            c_val = comp["value"]

            if c_val <= 0:
                continue

            if c_type == "Sine signal":
                freq = c_val
            elif c_type == "Order":
                freq = c_val * (current_rpm / 60.0)
            else:
                continue

            if freq < min_freq:
                min_freq = freq

        if min_freq == float('inf'):
            self.view.spin_prev_end.setValue(start_time + 0.1)
        else:
            period = 1.0 / min_freq
            new_end = start_time + (4.0 * period)
            self.view.spin_prev_end.setValue(min(new_end, duration))

    def update_live_preview(self):
        params = self.view.get_generation_parameters()

        active_idx = self.view.tabs_channels.currentIndex()
        if active_idx >= 0 and params["channels"]:
            active_unit = params["channels"][active_idx]["unit"]
            self.view.vib_plot.setLabel('left', 'Amplitude', active_unit)

        # Read from the widgets here, on the GUI thread; hand plain data to the worker.
        active_components = self.view.get_active_channel_components()

        self._jobs.run(
            SIGNAL_PREVIEW, "Signal generator preview",
            [job_step("Compute preview", compute_preview_arrays, params, active_components)],
            lane="interactive",
            quiet=True,
            on_step=lambda payload, _idx: self._on_preview_ready(payload),
            on_error=lambda message, _idx: self._on_preview_error(message),
        )

    def shutdown(self):
        """Stop accepting preview results before the dialog is destroyed.

        An in-flight preview job calls back later; left alone, its
        on_step/on_error would draw into plot widgets whose C++ objects the
        dialog's deleteLater() already freed -> RuntimeError in a Qt slot ->
        crash popup (audit 02, S11/11.1). Ending the dialog's Job owner stops
        the job and drops every callback of it.
        """
        self.preview_timer.stop()
        self._jobs.end(DIALOG_CLOSED)

    def _on_preview_ready(self, data: dict):
        self.view.rpm_plot.clear()
        self.view.rpm_plot.plot(data["t"], data["rpm"], pen=pg.mkPen(GRAPH_TOKENS.curve_palette[_RPM_PALETTE_INDEX], width=2))
        self.view.rpm_plot.enableAutoRange(axis=pg.ViewBox.XYAxes)

        self.view.vib_plot.clear()
        if data["vib"] is None:
            return

        # Dynamic X-Axis plotting with forced auto-ranging to prevent locked viewports
        if data["x_axis_mode"] == "Time":
            self.view.vib_plot.setLabel('bottom', 'Time', 's')
            self.view.vib_plot.plot(data["t"], data["vib"], pen=pg.mkPen(GRAPH_TOKENS.curve_palette[_VIBRATION_PALETTE_INDEX], width=1))
        elif data["x_axis_mode"] == "RPM":
            self.view.vib_plot.setLabel('bottom', 'Speed', 'RPM')
            self.view.vib_plot.plot(data["rpm"], data["vib"], pen=pg.mkPen(GRAPH_TOKENS.curve_palette[_VIBRATION_PALETTE_INDEX], width=1))

        self.view.vib_plot.enableAutoRange(axis=pg.ViewBox.XYAxes)

    def _on_preview_error(self, _message: str = ""):
        self.view.vib_plot.setTitle("Preview failed - check parameters")


