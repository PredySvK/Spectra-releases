# =====================================================================
# FILE: gui/workspace/legend_settings.py
# =====================================================================
"""
Legend Settings on a graph: "Legend Settings…" in the graph's right-click menu
and the gear at the legend (`LegendGear`) -- on a spectrogram graph the gear of
its spectrogram list -- open the shared Cursor / Track cursor Settings window
(`LEGEND_SETTINGS`) over this graph's legend configuration (plot §1.296).

The configuration lives in the graph's content (`GraphContent.set_legend_config`),
which names every item by it -- the legend, the Cursor Box and Track table
"Curve", the Band RMS readout, a spectrogram's row in the list and the title all
read that one Curve name (dock §1.378 b.8). Auto apply previews on this graph
only; Cancel puts back what the graph had (filter-card §1.37).

A metadata part (Parameter set, a Raw or Excel field...) is read off the
graph's Curve metadata records (`build_curve_metadata_records`, which an
exported graph uses too), whole graph at once on each redraw.

The window's Default column is the legend every new graph starts with; OK keeps it
in the app context (`legend_default_config`), the graph itself is saved in its TabSpec.

Runs synchronously on the GUI thread: the window builds a few rows and
re-assembling the Curve names is in-memory text work, no disk.
"""

from typing import Any, Dict, List, Sequence

from core.legend_config import DEFAULT_LEGEND_FIELDS, LegendConfig
from gui.dialogs.field_priority_dialog import LEGEND_SETTINGS, FieldPriorityDialog
from orchestration.trace_filter import build_curve_metadata_records
from gui.workspace.legend_gear import LegendGear
from view_models.plot import Trace


class LegendSettingsMixin:
    """A graph's Legend Settings entry and window; expects `plot_widget`, `content`, `app_context`."""

    def _init_legend_settings(self) -> None:
        menu = self.plot_widget.plotItem.vb.menu
        self.legend_settings_action = menu.addAction("Legend Settings…")
        self.legend_settings_action.triggered.connect(self.open_legend_settings)
        legend = self.plot_widget.plotItem.legend
        # A spectrogram's image has no legend; its list carries the gear.
        self.legend_gear = LegendGear(self.plot_widget, legend, self.open_legend_settings) if legend is not None else None
        self.content.set_curve_metadata_source(self._build_curve_metadata_records)
        # A new graph starts with the Default; a restored one is given its saved legend after (Workspace.open_empty_graph_tab).
        default = getattr(self.app_context, "legend_default_config", None)
        if isinstance(default, LegendConfig):
            self.content.set_legend_config(default)

    def _build_curve_metadata_records(self, traces: Sequence[Trace]) -> List[Dict[str, Any]]:
        return build_curve_metadata_records(
            getattr(self.app_context, "project_session", None), getattr(self.app_context, "pool", None), traces)

    def open_legend_settings(self) -> None:
        """The window for this graph; OK keeps its choice, Cancel the one the graph had."""
        ctx = self.app_context
        pool = getattr(ctx, "pool", None)
        schema = pool.schema().master if pool is not None else {}
        before = self.content.legend_config
        default = getattr(ctx, "legend_default_config", None)
        dialog = FieldPriorityDialog(
            schema, before, self, settings=getattr(ctx, "settings", None), spec=LEGEND_SETTINGS,
            on_live_change=lambda config, *_opacities: self.content.set_legend_config(config),
            default_fields=default.fields if isinstance(default, LegendConfig) else DEFAULT_LEGEND_FIELDS)
        try:
            accepted = dialog.exec()
            self.content.set_legend_config(dialog.result_config() if accepted else before)
            if accepted and hasattr(ctx, "set_legend_default_config"):
                ctx.set_legend_default_config(LegendConfig(dialog.result_default_fields()))
        finally:
            dialog.deleteLater()
