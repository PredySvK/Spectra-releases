"""
A graph's grey legend rows: the channels and result sets its Graph recipe holds
but cannot show now -- a file not in the Data Pool, a read or compute that
failed -- each with the reason (dock §1.413 b.4). A right-click on one offers
Remove, which takes it off the Graph recipe the way unchecking a set does; a
graph that shows nothing at all says so in its title.

Each row is an empty curve item named by its label: pyqtgraph draws the row in
the legend. `show_missing` puts them on from one place, `GraphDock._update_graph`:
after each decision of the Graph recipe and after each full draw, which clears
the plot (#1295). Runs synchronously on the GUI thread: it only adds a few
legend rows.
"""

from typing import Any, List

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QMenu

from gui.workspace.graph_render import build_graph_title
from gui.workspace.plot_title import LOADING_TITLE, set_plot_title
from view_models.plot import NOTHING_SHOWN_TITLE, MissingRow, build_missing_rows

# The grey of a missing row's sample.
_MISSING_PEN = pg.mkPen((140, 140, 140), width=1, style=Qt.PenStyle.DashLine)


class MissingRowsMixin:
    """Grey legend rows of a graph; expects `plot_widget`, `content`,
    `graph_recipe`, `pending_drops`, `app_context` and `sig_missing_removed`."""

    def _init_missing_rows(self) -> None:
        self._missing_items: List[Any] = []
        self.missing_rows: List[MissingRow] = []
        # The title says nothing of the graph could be shown.
        self._says_nothing_shown = False

    def accounted_channels(self) -> set:
        """The channels of the Graph recipe that landed or are being computed:
        the rest is missing (dock §1.413 b.3)."""
        return self.content.user_channel_keys() | self.pending_drops.computing_channels()

    def missing_result_sets(self) -> List[str]:
        """The result sets of the Graph recipe neither loaded nor being read:
        what the legend shows as missing (dock §1.413 b.4)."""
        return self.graph_recipe.missing_result_sets(self.content.result_sets.loaded_or_pending_ids)

    def show_missing(self) -> None:
        """Puts the grey rows of what the Graph recipe holds but the graph does
        not show -- neither landed nor being computed or read -- on the legend."""
        for item in self._missing_items:
            self.plot_widget.removeItem(item)
        self._missing_items = []
        computing = self.pending_drops.computing_channels()
        accounted = self.accounted_channels()
        result_sets = self.content.result_sets
        sets = [(ref_id, self._result_set_label(ref_id))
                for ref_id in self.missing_result_sets()]
        self.missing_rows = build_missing_rows(self.graph_recipe.missing_channels(accounted), sets)
        legend = self.plot_widget.plotItem.legend
        for row in self.missing_rows:
            if legend is None:
                break
            item = pg.PlotDataItem([], [], pen=_MISSING_PEN, name=row.label)
            self.plot_widget.addItem(item)
            self._missing_items.append(item)
            self._offer_remove(legend, item, row)
        landing = bool(computing or result_sets.pending_ids)
        nothing_shown = bool(self.missing_rows) and not landing and self.content.model is None
        if nothing_shown:
            set_plot_title(self.plot_widget, NOTHING_SHOWN_TITLE)
        elif self._says_nothing_shown:
            # It no longer holds: something lands, or what is missing left.
            set_plot_title(self.plot_widget, LOADING_TITLE if landing else build_graph_title(self.content))
        self._says_nothing_shown = nothing_shown

    def _result_set_label(self, ref_id: str) -> str:
        session = getattr(self.app_context, "project_session", None)
        project = getattr(session, "project", None)
        for ref in getattr(project, "result_sets", ()):
            if ref.id == ref_id:
                return ref.label
        return ref_id

    def _offer_remove(self, legend: Any, item: Any, row: MissingRow) -> None:
        """A right-click on the row's label offers Remove."""
        for _sample, label in legend.items:
            if getattr(_sample, "item", None) is item:
                def _clicked(event, row=row):
                    if event.button() != Qt.MouseButton.RightButton:
                        return
                    event.accept()
                    menu = QMenu(self)
                    remove = menu.addAction("Remove from graph")
                    if menu.exec(QCursor.pos()) is remove:
                        self.remove_missing(row)
                label.mouseClickEvent = _clicked

    def remove_missing(self, row: MissingRow) -> None:
        """The user removed a missing row: it leaves the Graph recipe, and the
        project is changed (`sig_missing_removed`)."""
        if row.channel_key is not None:
            self.graph_recipe.discard_channels([row.channel_key])
        if row.result_set_id is not None:
            self.graph_recipe.remove_result_sets([row.result_set_id])
        self.sig_missing_removed.emit()
