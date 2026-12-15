"""
view_models.analysis_kinds -- one register entry per Analysis kind.

Architecture:
- View-model floor (Floor 3): What does an open dock of a given Analysis kind
  ("time", "spectrum", "spectrogram", "orders", "overall_level") mean for how
  it is shown -- its name on a tab, the Block kind it computes, which of that
  Block kind's parameters are display-only, what its Refresh and a missing
  tacho say -- and which Analysis kind and settings does the active ribbon tab
  (the Analysis mode) open?
- Register: AnalysisKind, ANALYSIS_KINDS, resolve_analysis_kind and the
  ANALYSIS_* name constants; AnalysisMode, ANALYSIS_MODES,
  resolve_analysis_mode, resolve_analysis_mode_of_kind and the
  ANALYSIS_MODE_* name constants (ANALYSIS_MODE_WORKFLOW / _TOOLS name the
  two ribbon tabs that open no Analysis kind and are not in ANALYSIS_MODES).
- Open plan: resolve_open_plan decides, from channels and an Analysis mode,
  which kind opens, as one tab or a comparison tab, and which channels are
  skipped. An Imported result opens in the Analysis kind that shows its Block
  kind (resolve_imported_analysis_kind, resolve_channel_analysis_kind); a
  graph of a kind takes the Result sets of resolve_result_set_kinds. A graph is
  named by the kind its first curve's Block kind gives (resolve_curve_analysis_kind).
- DSP choices: resolve_dsp_choices (by Analysis kind) and
  resolve_dsp_choices_of_config (by DSP config DTO class) give a DSP kind's
  DspChoices -- every DSP parameter's ParameterChoices as ordered (label,
  value) pairs with label <-> value translation and the default (the DTO's
  field default), its tracking StepRule per tracking mode and the NumberRule
  of a free number shown in other units than the DTO keeps (the Exponential
  parameter in percent). An editor of
  DSP parameters reads its lists from here instead of carrying a copy
 .
- Ribbon DSP fields: resolve_ribbon_dsp_fields gives the saved controls of a
  DSP ribbon tab as RibbonDspField -- parameter, QSettings key, kind (choice /
  flag / number / Tracking range bound / Target Orders), default in the form QSettings
  keeps and a number's limits -- so the tab and the Current DSP parameters
  load, save and reset them from one list. Kept apart from
  DspChoices: the Workflow block form shares the choices but has no ribbon
  keys. The Tacho Tracking group is in the list with its own keys per tracking
  mode (TRACKING_RANGE_FIELDS names each mode's range); F_STOP_GAP is how far
  the Overall Level band's F max stays above F min.

Analysis kind is not Block kind (CONTEXT.md "Kind"): an entry *points at* its
Block kind and reads `display_only_params` from `core.block_kinds`, it never
stands in for it.

What does NOT belong here: Qt widgets or drawing calls, or how a kind is read
and computed -- that is `orchestration.live_compute`.
"""

from ._analysis_kind import (
    ANALYSIS_KINDS,
    ANALYSIS_ORDERS,
    ANALYSIS_OVERALL_LEVEL,
    ANALYSIS_SPECTROGRAM,
    ANALYSIS_SPECTRUM,
    ANALYSIS_TIME,
    AnalysisKind,
    resolve_analysis_kind,
    resolve_curve_analysis_kind,
    resolve_imported_analysis_kind,
    resolve_result_set_kinds,
)
from ._analysis_mode import (
    ANALYSIS_MODES,
    ANALYSIS_MODE_ACC_ORDER_TRACKING,
    ANALYSIS_MODE_ACC_OVERALL_LEVEL,
    ANALYSIS_MODE_ACC_SPECTROGRAM,
    ANALYSIS_MODE_ACC_SPECTRUM,
    ANALYSIS_MODE_PROJECT,
    ANALYSIS_MODE_TOOLS,
    ANALYSIS_MODE_WORKFLOW,
    AnalysisMode,
    resolve_analysis_mode,
    resolve_analysis_mode_of_kind,
)
from ._dsp_choices import (
    DspChoices,
    NumberRule,
    ParameterChoices,
    StepRule,
    resolve_dsp_choices,
    resolve_dsp_choices_of_config,
)
from ._ribbon_dsp_fields import (
    F_STOP_GAP,
    FIELD_BOUND,
    FIELD_CHOICE,
    FIELD_FLAG,
    FIELD_NUMBER,
    FIELD_ORDERS,
    TRACKING_RANGE_FIELDS,
    RibbonDspField,
    resolve_ribbon_dsp_fields,
)
from ._open_plan import (
    SKIP_IMPORTED, OpenPlan, resolve_channel_analysis_kind, resolve_open_plan,
)

__all__ = [
    "DspChoices",
    "NumberRule",
    "ParameterChoices",
    "StepRule",
    "resolve_dsp_choices",
    "resolve_dsp_choices_of_config",
    "F_STOP_GAP",
    "FIELD_BOUND",
    "FIELD_CHOICE",
    "FIELD_FLAG",
    "FIELD_NUMBER",
    "FIELD_ORDERS",
    "RibbonDspField",
    "TRACKING_RANGE_FIELDS",
    "resolve_ribbon_dsp_fields",
    "ANALYSIS_MODES",
    "AnalysisMode",
    "ANALYSIS_MODE_ACC_ORDER_TRACKING",
    "ANALYSIS_MODE_ACC_OVERALL_LEVEL",
    "ANALYSIS_MODE_ACC_SPECTROGRAM",
    "ANALYSIS_MODE_ACC_SPECTRUM",
    "ANALYSIS_MODE_PROJECT",
    "ANALYSIS_MODE_TOOLS",
    "ANALYSIS_MODE_WORKFLOW",
    "OpenPlan",
    "SKIP_IMPORTED",
    "resolve_open_plan",
    "resolve_channel_analysis_kind",
    "resolve_imported_analysis_kind",
    "resolve_curve_analysis_kind",
    "resolve_result_set_kinds",
    "resolve_analysis_mode",
    "resolve_analysis_mode_of_kind",
    "ANALYSIS_KINDS",
    "ANALYSIS_ORDERS",
    "ANALYSIS_OVERALL_LEVEL",
    "ANALYSIS_SPECTROGRAM",
    "ANALYSIS_SPECTRUM",
    "ANALYSIS_TIME",
    "AnalysisKind",
    "resolve_analysis_kind",
]
