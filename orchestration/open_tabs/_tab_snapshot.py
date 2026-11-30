"""A live dock's saved recipe: what a Save writes for one open tab."""

from __future__ import annotations

from typing import Dict, List, Optional

from core.evaluation import EvaluationConfig
from core.legend_config import LegendConfig
from session.open_tabs import TabSpec, TraceSpec


def _identity(trace: TraceSpec) -> tuple:
    return trace.source_id, trace.channel_name


def _with_saved(live: List[TraceSpec], saved: List[TraceSpec]) -> List[TraceSpec]:
    """The saved channels in their saved order, each the live one once it
    landed, then the live channels the saved tab did not have."""
    live_by_identity = {_identity(trace): trace for trace in live}
    merged = [live_by_identity.pop(_identity(trace), trace) for trace in saved]
    return merged + [trace for trace in live if _identity(trace) in live_by_identity]


def build_tab_spec(
    *,
    analysis_kind: str,
    dock_id: str,
    traces: List[TraceSpec],
    restored: Optional[TabSpec],
    awaiting: bool,
    loaded_result_set_ids: List[str],
    filter_selections: Dict[str, dict],
    evaluation_config: EvaluationConfig,
    custom_label: Optional[str] = None,
    legend_config: Optional[LegendConfig] = None,
    auto_refresh_quiet: bool = False,
) -> Optional[TabSpec]:
    """The ``TabSpec`` a dock is saved as, or None when there is nothing worth saving.

    ``traces`` are the dock's live channels: a graph's in legend order, a
    spectrogram's own one. ``restored`` is the recipe the tab was reopened
    from; ``awaiting`` says what it holds has not all landed yet.

    A tab with neither a channel nor a result set is not saved: a graph
    whose reopen brought nothing back is dropped from the project (#1062).
    A reopened tab still landing keeps its saved channels and result sets merged with those
    landed or added meanwhile (#384).
    """
    result_set_ids = set(loaded_result_set_ids)
    if restored is not None and awaiting:
        traces = _with_saved(traces, restored.traces)
        result_set_ids |= set(restored.loaded_result_set_ids)
        if custom_label is None:
            custom_label = restored.custom_label
    if not traces and not result_set_ids:
        return None
    return TabSpec(
        analysis_kind=analysis_kind,
        traces=list(traces),
        dock_id=dock_id,
        filter_selections=filter_selections,
        loaded_result_set_ids=sorted(result_set_ids),
        evaluation_config=evaluation_config,
        custom_label=custom_label,
        legend_config=legend_config,
        auto_refresh_quiet=auto_refresh_quiet,
    )
