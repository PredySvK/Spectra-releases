"""Which FFT settings a channel dropped onto a Spectrum dock is computed with."""

import dataclasses
from typing import Any, Mapping, Optional

from core.dsp_configs import SpectrumConfig

# The settings a curve's compute spec records and a drop takes over.
_FROM_COMPUTE_SPEC = ("fft_size", "window_type", "averaging_type", "exponential_parameter")


def resolve_spectrum_drop_config(ribbon_config: SpectrumConfig, *, config_from_trace: bool,
                                 first_compute_spec: Optional[Mapping[str, Any]],
                                 first_spectrum_format: str = "",
                                 first_amplitude_mode: str = "",
                                 recompute: bool = False) -> SpectrumConfig:
    """
    The config a channel dropped onto a Spectrum dock is computed with (R1,
    the session persistence plan §4; ADR §1.324).

    Default is ``ribbon_config``, and a recompute of a channel the graph
    holds (``recompute``: Refresh, Refresh Last N, Auto Refresh, a drop of it
    again) always obeys it (#1058). With ``config_from_trace`` on ("new curve takes the trace's
    settings") and a first curve in the graph whose ``compute_spec`` is
    recorded, a new drop takes that curve's settings, so it lands on the same
    FFT/window/format as what is already on screen: the FFT and window from
    its compute spec, the format and amplitude it is shown in
    (``first_spectrum_format``/``first_amplitude_mode``, "" when it says
    neither). ``remove_dc`` always comes from the ribbon.
    """
    if recompute or not config_from_trace or not first_compute_spec:
        return ribbon_config
    taken = {name: first_compute_spec.get(name, getattr(ribbon_config, name)) for name in _FROM_COMPUTE_SPEC}
    if first_spectrum_format:
        taken["spectrum_format"] = first_spectrum_format
    if first_amplitude_mode:
        taken["amplitude_mode"] = first_amplitude_mode
    return dataclasses.replace(ribbon_config, **taken)
