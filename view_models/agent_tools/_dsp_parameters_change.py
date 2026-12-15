"""
What change_dsp_parameters tells the Agent and the server log (mcp-project
§1.358 b.2, b.3): each value from -> to, which were held already, and how
many running Spectra windows were told to reload.
"""

from typing import Any, Dict, Mapping, Tuple

from ._change_dsp_parameters_tool import CHANGE_DSP_PARAMETERS, DSP_TACHO_CLEANING
from ._compute_tool import COMPUTE
from ._tool_result import build_tool_result


def build_dsp_parameters_change(kind: str, values: Mapping[str, Tuple[Any, Any]],
                                windows: int) -> Dict[str, Any]:
    """
    change_dsp_parameters' answer: `values` is `{name: (from, to)}` of every
    parameter the call named; `windows` how many running Spectra windows were
    told to show the change.
    """
    changed = {name: {"from": old, "to": new} for name, (old, new) in values.items() if old != new}
    unchanged = [name for name, (old, new) in values.items() if old == new]
    whose = "the Tacho cleaning" if kind == DSP_TACHO_CLEANING else f"the {kind} parameters"
    if changed:
        message = f"Changed {len(changed)} of {whose} in the user's Current DSP parameters."
        if windows:
            message += (f" {windows} running Spectra window{'s were' if windows != 1 else ' was'} "
                        f"told to show them.")
    else:
        message = f"Nothing changed: {whose} already held these values."
    uses = ("every tracked computation" if kind == DSP_TACHO_CLEANING
            else f"{COMPUTE}(kind=\"{kind}\")")
    return build_tool_result(
        message, changed=changed, unchanged=unchanged,
        next_step=f"Tell the user what changed; {uses} now computes with it, and so does "
                  f"Calculate in Spectra.")


def build_dsp_parameters_change_entry(kind: str, values: Mapping[str, Tuple[Any, Any]]) -> str:
    """The change as one line of the server log: each value from -> to (§1.358, mcp-gui-host §1.361)."""
    changes = ", ".join(f"{name} {old!r} -> {new!r}" for name, (old, new) in values.items()
                        if old != new)
    return f"write {CHANGE_DSP_PARAMETERS}: {kind} {changes or 'nothing changed'}"
