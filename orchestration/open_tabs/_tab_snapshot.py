"""A live dock's saved recipe: what a Save writes for one open tab."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from core.evaluation import EvaluationConfig
from core.legend_config import LegendConfig
from session.open_tabs import TabSpec, TraceSpec


def build_tab_spec(
    *,
    analysis_kind: str,
    dock_id: str,
    traces: List[TraceSpec],
    loaded_result_set_ids: List[str],
    filter_selections: Dict[str, dict],
    evaluation_config: EvaluationConfig,
    custom_label: Optional[str] = None,
    legend_config: Optional[LegendConfig] = None,
    auto_refresh_quiet: bool = False,
    shown_set_spectrogram: Optional[Dict[str, Any]] = None,
) -> Optional[TabSpec]:
    """The ``TabSpec`` a dock is saved as, or None when there is nothing worth saving.

    ``traces`` and ``loaded_result_set_ids`` are the tab's Graph recipe: its
    channels in legend order and its result sets, as the user decided them,
    whether they have landed or not (dock §1.413).
    ``shown_set_spectrogram`` is the Shown spectrogram when only a result set
    holds it (``GraphResultSets.shown_set_spectrogram``).

    A tab with neither a channel nor a result set is not saved.
    """
    result_set_ids = set(loaded_result_set_ids)
    if not traces and not result_set_ids:
        return None
    return TabSpec(
        analysis_kind=analysis_kind,
        traces=list(traces),
        dock_id=dock_id,
        filter_selections=filter_selections,
        loaded_result_set_ids=sorted(result_set_ids),
        shown_set_spectrogram=shown_set_spectrogram,
        evaluation_config=evaluation_config,
        custom_label=custom_label,
        legend_config=legend_config,
        auto_refresh_quiet=auto_refresh_quiet,
    )
