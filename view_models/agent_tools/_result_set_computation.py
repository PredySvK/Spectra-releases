"""
What compute and describe(what=dsp_parameters) tell the Agent (mcp-tools
§1.352, §1.353 b.4, §1.354 b.5, mcp-project §1.358): a computed Result set's
name, curve counts per channel type, axis ranges and units and what it
skipped -- never curve values; a computation that wrote nothing; and the
user's Current DSP parameters.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Sequence, Tuple

from ._project_summary import MAX_LISTED_ITEMS
from ._argument_schemas import DSP_CURRENT
from ._compute_tool import COMPUTE
from ._describe_tool import DESCRIBE, DESCRIBE_RESULT_SET
from ._evaluate_tool import EVALUATE
from ._tool_result import FAILED, build_tool_error, build_tool_result


@dataclass(frozen=True)
class AxisFacts:
    """One axis of a Result set's curves: its quantity, unit and the span of every curve."""

    quantity: str
    unit: str
    low: float
    high: float


@dataclass(frozen=True)
class ComputationFacts:
    """
    One compute call as it ended. `skipped`: measurements of the selection
    the Result set does not hold, `partial`: ones it holds although some of
    their channels failed -- each as (Source ID, why). `dsp`: whether it ran
    with the Current DSP parameters or the DSP Defaults; `overrides` are the
    parameters this computation alone ran with. `replaced`: it took the
    place of an existing set of that name, after the user said yes.
    """

    name: str
    kind: str
    selection: str
    measurements: int = 0
    curves: Mapping[str, int] = field(default_factory=dict)
    axes: Sequence[AxisFacts] = ()
    value_units: Sequence[str] = ()
    dsp: str = DSP_CURRENT
    overrides: Mapping[str, Any] = field(default_factory=dict)
    skipped: Sequence[Tuple[str, str]] = ()
    partial: Sequence[Tuple[str, str]] = ()
    replaced: bool = False


def build_computed_result_set(project: str, facts: ComputationFacts) -> Dict[str, Any]:
    """The compute result: the new Result set and, in `warnings`, what it skipped."""
    total = sum(facts.curves.values())
    data: Dict[str, Any] = {
        "name": facts.name,
        "kind": facts.kind,
        "selection": facts.selection,
        "measurements": facts.measurements,
        "curves": dict(facts.curves),
        "axes": [{"quantity": axis.quantity, "unit": axis.unit, "from": axis.low, "to": axis.high}
                 for axis in facts.axes],
        "value_units": list(facts.value_units),
        "dsp": facts.dsp,
    }
    if facts.overrides:
        data["overrides"] = dict(facts.overrides)
    return build_tool_result(
        f"{'Replaced' if facts.replaced else 'Computed'} the Result set '{facts.name}': "
        f"{total} curve(s) over "
        f"{facts.measurements} measurement(s) of '{facts.selection}'.",
        project=project, warnings=_warnings(facts),
        next_step=f'{EVALUATE}(result_sets=["{facts.name}"]) reads its values; '
                  f'{DESCRIBE}(what="{DESCRIBE_RESULT_SET}", name="{facts.name}") shows its recipe.',
        **data)


def build_computation_failure(project: str, facts: ComputationFacts, reasons: Sequence[str]
                              ) -> Dict[str, Any]:
    """A computation that produced no curve: `failed`, nothing written (mcp-tools §1.354 b.5)."""
    why = [f"Source ID '{source_id}': {reason}" for source_id, reason in facts.skipped] or list(reasons)
    return build_tool_error(
        FAILED, f"Computing '{facts.name}' over '{facts.selection}' produced no curve; nothing "
                f"was written.",
        project=project, reasons=_capped(why),
        next_step=f"Tell the user why; {COMPUTE} again only once the cause is fixed (another "
                  f"selection, or other parameters in `overrides`).")


def build_dsp_parameters_description(parameters: Mapping[str, Mapping[str, Any]],
                                     tacho_cleaning: Mapping[str, Any]) -> Dict[str, Any]:
    """
    describe(what=dsp_parameters): per kind (Block kind key) every parameter's
    name and value as compute's `overrides` take them, and the Tacho cleaning.
    """
    return build_tool_result(
        "The user's Current DSP parameters: what compute computes with unless `overrides` "
        "says otherwise.",
        kinds={kind: dict(values) for kind, values in parameters.items()},
        tacho_cleaning=dict(tacho_cleaning),
        next_step=f"Call {COMPUTE} with a kind; put a parameter in `overrides` to change it for "
                  f"that computation only.")


def build_computation_gap_lines(skipped: Sequence[Tuple[str, str]], partial: Sequence[Tuple[str, str]], *,
                                result_set: str = "") -> List[str]:
    """
    The measurements a computation did not compute whole, a line each by
    Source ID with why: `skipped` it made nothing of, `partial` only part of
    -- compute's, a Report's (naming its `result_set`) and the Dominant-order
    search's `warnings` alike.
    """
    prefix = f"'{result_set}': " if result_set else ""
    return ([f"{prefix}Source ID '{source_id}' skipped: {reason}" for source_id, reason in skipped]
            + [f"{prefix}Source ID '{source_id}' only in part: {reason}" for source_id, reason in partial])


def build_invalid_samples_warning(source_id: str) -> str:
    """A measurement whose channels held invalid (NaN) samples, as the Dominant-order search warns of it."""
    return f"Source ID '{source_id}': invalid (NaN) samples left gaps in its spectrograms."


def _warnings(facts: ComputationFacts) -> List[str]:
    return _capped(build_computation_gap_lines(facts.skipped, facts.partial))


def _capped(lines: List[str]) -> List[str]:
    """At most MAX_LISTED_ITEMS lines, then how many more the server log has."""
    if len(lines) <= MAX_LISTED_ITEMS:
        return lines
    return [*lines[:MAX_LISTED_ITEMS],
            f"and {len(lines) - MAX_LISTED_ITEMS} more; the Spectra server log lists them all"]

