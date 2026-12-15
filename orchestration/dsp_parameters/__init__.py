"""
orchestration.dsp_parameters -- the Current DSP parameters (CONTEXT.md).

What a click computes with now: the saved values of every DSP ribbon tab
(Spectrum, Spectrogram, Order Tracking, Overall Level, the Tacho Tracking
group of each tracking mode included) and the Tacho cleaning of Settings.
One Qt-free store both hosts compute through (mcp-project §1.358 points 4
and 5): the ribbon binds its controls to it and writes every change at once,
the headless host reads it before each computation.

- CurrentDspParameters: `value` / `apply` / `reset` of a kind's ribbon fields
  (named as in `view_models.analysis_kinds.resolve_ribbon_dsp_fields`),
  `tacho_cleaning` / `apply_tacho_cleaning`, `build_config` -- the DSP config
  of an Analysis kind exactly as its ribbon tab composes it -- and `reload`,
  which reads the storages again and tells subscribers which keys changed;
  `snapshot` -- a DspParametersSnapshot.
- DspParametersSnapshot: the values as read at one moment (`value`,
  `build_config`, `resolve_unused`); a later write or reload does not reach it,
  so one Agent call computes with one set (mcp-tools §1.389).
- DSP_ANALYSIS_KINDS: the Analysis kinds with DSP parameters, in ribbon order.

The storage is the Root QSettings group in the window (`gui.settings_storage`)
and an in-memory one in tests; the Settings store holds the Tacho cleaning.

What does NOT belong here: the DSP Defaults themselves (the DTOs in
`core.dsp_configs` and the register in `view_models.analysis_kinds`), widgets,
or telling a running window to reload (the window's message, mcp-project §1.358
point 3).
"""

from ._current_dsp_parameters import DSP_ANALYSIS_KINDS, CurrentDspParameters, DspParametersSnapshot

__all__ = ["CurrentDspParameters", "DSP_ANALYSIS_KINDS", "DspParametersSnapshot"]
