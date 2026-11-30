"""GUI-only helpers for updating workspace Tab labels."""

from typing import List

from PySide6.QtWidgets import QTabWidget

from gui.workspace.graph_dock import GraphDock
from gui.workspace.spectrogram_dock import SpectrogramDock
from view_models.plot import build_curve_tab_source
from view_models.tab_label import (
    TabLabel,
    TabSource,
    build_tab_label,
)


def resolve_dock_sources(dock_instance) -> List[TabSource]:
    """Resolves the TabSource items represented on `dock_instance`."""
    if isinstance(dock_instance, GraphDock):
        model = dock_instance.curves.model
        if model is not None and model.traces:
            return [build_curve_tab_source(trace) for trace in model.traces]

    if isinstance(dock_instance, SpectrogramDock) and not dock_instance.spectrogram.is_empty:
        return [TabSource(file_name=channel.descriptor.get("file_name", ""),
                          channel_name=channel.descriptor.get("channel_name", ""))
                for channel in dock_instance.spectrogram.channels]

    return []


def resolve_dock_tab_label(dock_instance) -> TabLabel:
    """Builds the TabLabel for `dock_instance` from its state."""
    return build_tab_label(
        dock_instance.analysis_kind,
        resolve_dock_sources(dock_instance),
        custom_label=dock_instance.custom_tab_label,
    )


def set_dock_tab_label(dock_instance, label: str, tooltip: str):
    """Sets the label and tooltip of the QTabWidget tab that hosts `dock_instance`."""
    current_parent = dock_instance.parentWidget()
    while current_parent is not None:
        if isinstance(current_parent, QTabWidget):
            index = current_parent.indexOf(dock_instance)
            if index != -1:
                current_parent.setTabText(index, label)
                current_parent.setTabToolTip(index, tooltip)
            break
        current_parent = current_parent.parentWidget()


def update_dock_tab_label(dock_instance) -> TabLabel:
    """Rewrites the tab's label and tooltip from the dock's state -- the one
    writer of a live tab's text, so no other text can go stale under it (#900)."""
    tab_label = resolve_dock_tab_label(dock_instance)
    set_dock_tab_label(dock_instance, tab_label.label, tab_label.tooltip)
    return tab_label
