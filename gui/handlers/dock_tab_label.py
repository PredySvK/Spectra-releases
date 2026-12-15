"""GUI-only helpers for updating workspace Tab labels."""

from typing import List

from PySide6.QtWidgets import QTabWidget

from view_models.tab_label import (
    TabLabel,
    TabSource,
    build_tab_label,
)


def resolve_dock_sources(dock_instance) -> List[TabSource]:
    """The TabSource of every item `dock_instance`'s graph holds, curves and
    spectrograms alike (`GraphContent.tab_sources`)."""
    return dock_instance.content.tab_sources()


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
