"""Which settings a dropped channel is computed with -- one rule for every Analysis kind."""

from typing import Any, Optional, Sequence

from selection.parameter_sets import ParameterSet
from view_models.analysis_kinds import resolve_analysis_kind

from orchestration.channel_drop._drop_target import DropInputs
from orchestration.channel_drop._result_content_drop_config import resolve_result_content_drop_config
from orchestration.channel_drop._spectrum_drop_config import resolve_spectrum_drop_config


def resolve_drop_config(analysis_kind: str, ribbon_config: Any, inputs: DropInputs, *,
                        recompute: bool,
                        parameter_sets: Optional[Sequence[ParameterSet]] = None) -> Any:
    """
    The config a channel without a saved recipe dropped onto a tab of
    ``analysis_kind`` is computed with (#1060). A recompute of a channel the
    graph holds obeys ``ribbon_config`` (#1058). A new channel fits the tab:
    on a tab of a kind that follows the first curve (``AnalysisKind
    .follows_first_curve``: Spectrum) with "new curve takes the trace's
    settings" on, the settings of the first curve in the graph
    (``resolve_spectrum_drop_config``);
    on the result-content lane -- ``parameter_sets`` are then the dock's --
    the dock's most-used order Parameter Set
    (``resolve_result_content_drop_config``, ADR §1.239); otherwise the ribbon.
    """
    if resolve_analysis_kind(analysis_kind).follows_first_curve:
        return resolve_spectrum_drop_config(
            ribbon_config, config_from_trace=inputs.config_from_trace,
            first_compute_spec=inputs.first_compute_spec,
            first_spectrum_format=inputs.first_spectrum_format,
            first_amplitude_mode=inputs.first_amplitude_mode,
            recompute=recompute)
    if parameter_sets is not None:
        return resolve_result_content_drop_config(ribbon_config, parameter_sets, recompute=recompute)
    return ribbon_config
