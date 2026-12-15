"""
What report tells the Agent (spec #1206): the file it wrote, the Result sets
it left in the project and what it skipped; why a selection of several
measurements, or Current DSP parameters whose FFTs differ, give no Report.
A Measurement comparison (spec #1228) answers with counts, never a list of
its measurements, and says which field to fix when a graph holds too many
curves; its Report parameters are refused with the reason.
"""

import json
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple, Union

from ._argument_schemas import DSP_DEFAULTS
from ._change_dsp_parameters_tool import CHANGE_DSP_PARAMETERS
from ._compute_tool import COMPUTE_SPECTROGRAM
from ._evaluate_tool import EVALUATE
from ._report_tool import REPORT, REPORT_DOMINANT_COUNT, REPORT_ORDERS
from ._save_selection_tool import SAVE_SELECTION
from ._tool_result import FAILED, INVALID_ARGUMENT, REFUSED, build_tool_error, build_tool_result
from ._write_rules import build_window_holds_refusal


@dataclass(frozen=True)
class ReportFacts:
    """
    One Report as it was written: its name and Report template, the
    measurement it covers, the `.pptx` it wrote, the Result sets it left in
    the project as (name, kind), which DSP parameters it computed with
    (`dsp`) and the orders its order cuts follow.
    """

    name: str
    template: str
    measurement: str
    file: str
    result_sets: Sequence[Tuple[str, str]]
    dsp: str
    orders: Sequence[float] = ()


def build_written_report(project: str, facts: ReportFacts, warnings: Sequence[str]) -> Dict[str, Any]:
    """The report result: the file's path, the Result sets made and, in `warnings`, what was skipped."""
    return _build_written(project, f"Wrote the Report '{facts.name}' of '{facts.measurement}' and kept its "
                                   f"{len(facts.result_sets)} Result sets in the project.",
                          facts, warnings, measurement=facts.measurement)


@dataclass(frozen=True)
class ComparisonFacts:
    """
    One Measurement comparison as it was written: its name, Report template
    and Measurement selection, how many measurements, channels and slides
    it holds, the `.pptx` it wrote, the Result sets it left in the project
    as (name, kind), which DSP parameters it computed with (`dsp`), the
    orders it compares and -- with dominant_count -- each channel's own
    Dominant orders, by Channel name (`orders` is then their union).
    """

    name: str
    template: str
    selection: str
    measurements: int
    channels: int
    slides: int
    file: str
    result_sets: Sequence[Tuple[str, str]]
    dsp: str
    orders: Sequence[float]
    dominant_orders: Optional[Mapping[str, Sequence[float]]] = None


def build_written_comparison(project: str, facts: ComparisonFacts, warnings: Sequence[str]) -> Dict[str, Any]:
    """
    The report result of a Measurement comparison: counts, orders -- with
    dominant_count each channel's own -- the file's path, the Result sets made.
    """
    dominant = ({} if facts.dominant_orders is None else
                {"dominant_orders": {channel: list(orders) for channel, orders in facts.dominant_orders.items()}})
    return _build_written(project, f"Wrote the Report '{facts.name}' comparing {facts.measurements} measurements "
                                   f"of '{facts.selection}' on {facts.slides} slides and kept its "
                                   f"{len(facts.result_sets)} Result sets in the project.",
                          facts, warnings, selection=facts.selection, measurements=facts.measurements,
                          channels=facts.channels, slides=facts.slides, **dominant)


def _written_next(result_sets: Sequence[Tuple[str, str]]) -> str:
    """Where the file is, then which of the Report's Result sets each evaluate reads."""
    spectrograms = [name for name, kind in result_sets if kind == COMPUTE_SPECTROGRAM]
    curves = [name for name, kind in result_sets if kind != COMPUTE_SPECTROGRAM]
    reads = []
    if curves:
        reads.append(f"{EVALUATE}(result_sets={json.dumps(curves)}) for Max and Top-N maxima")
    if spectrograms:
        reads.append(f"{EVALUATE}(result_sets={json.dumps(spectrograms)}) for dominant_orders and "
                     f"typed_orders")
    step = "Tell the user where the file is."
    if reads:
        step += f" To read values, call {' and '.join(reads)} -- no need to compute these curves again."
    return step


def _build_written(project: str, summary: str, facts: Union[ReportFacts, ComparisonFacts],
                   warnings: Sequence[str], **own: Any) -> Dict[str, Any]:
    """What every written Report answers -- `summary`, its name, template, DSP choice, orders, Result sets
    and file -- with the template's `own` facts."""
    return build_tool_result(
        summary, project=project, warnings=list(warnings),
        next_step=_written_next(facts.result_sets),
        name=facts.name, template=facts.template, **own, dsp=facts.dsp, orders=list(facts.orders),
        result_sets=[{"name": name, "kind": kind} for name, kind in facts.result_sets],
        files=[{"path": facts.file, "kind": "pptx"}])


def build_dominant_count_error(project: str, problem: str) -> Dict[str, Any]:
    """`dominant_count` that cannot be the Dominant orders' count: `problem` says why."""
    return build_tool_error(
        INVALID_ARGUMENT, f"'{REPORT_DOMINANT_COUNT}' {problem}.",
        project=project, next_step=f"Call {REPORT} again with a valid {REPORT_DOMINANT_COUNT} (e.g. 3).")


def build_orders_error(project: str) -> Dict[str, Any]:
    """`orders` that are not a list of numbers above 0."""
    return build_tool_error(
        INVALID_ARGUMENT, f"'{REPORT_ORDERS}' must list orders, numbers above 0 (e.g. [1, 2, 23.5]).",
        project=project, next_step=f"Call {REPORT} again with {REPORT_ORDERS} as numbers above 0.")


def build_too_many_curves_warning(curves: int, limit: int, field: Optional[str], values: int) -> str:
    """
    The Report's `warnings` when each graph holds `curves` curves, more than
    `limit`: which differing `field` (of `values` values) to fix to narrow
    the selection, or narrowing it at all when no field tells them apart.
    """
    fix = (f"Fixing '{field}' ({values} values) to one value in the Measurement selection" if field
           else "A Measurement selection of fewer measurements")
    return (f"Each graph holds {curves} curves, more than the {limit} that stay readable. {fix} "
            f"narrows it: ask the user, then {SAVE_SELECTION} and {REPORT} again.")


def build_several_measurements_error(project: str, template: str, selection: str, count: int
                                     ) -> Dict[str, Any]:
    """A Report template over one run, asked for a selection of `count` measurements."""
    return build_tool_error(
        INVALID_ARGUMENT,
        f"The Report template '{template}' reports one run; the Measurement selection "
        f"'{selection}' holds {count} measurements. Comparing runs is another Report template.",
        project=project,
        next_step=f"Call {SAVE_SELECTION} for the one measurement the user means, then {REPORT} "
                  f"over it.")


def build_fft_mismatch_error(project: str, fft_sizes: Mapping[str, str]) -> Dict[str, Any]:
    """
    dsp=current whose analyses would compute with different FFTs: one Report
    compares a spectrogram, order cuts and Overall Level only over one FFT.
    """
    listed = ", ".join(f"{kind} {size}" for kind, size in fft_sizes.items())
    return build_tool_error(
        INVALID_ARGUMENT,
        f"The Current DSP parameters compute with different FFTs ({listed}); one Report needs one "
        f"FFT, or its order levels and Overall Level disagree.",
        project=project, fft_sizes=dict(fft_sizes),
        next_step=f"Ask the user: either one fft_size for all of them through "
                  f"{CHANGE_DSP_PARAMETERS} (only when they say so), or {REPORT} with "
                  f"dsp=\"{DSP_DEFAULTS}\".")


def build_window_took_report(project: str, kept: Sequence[str]) -> Dict[str, Any]:
    """
    A window took the project while the Report ran: the write is refused as
    compute's is, and the Result sets already committed stay -- taking them
    back would save over the window's project.
    """
    refusal = build_window_holds_refusal(REPORT, project)
    if not kept:
        return refusal
    names = ", ".join(f"'{name}'" for name in kept)
    return build_tool_error(
        REFUSED, f"{refusal['message']} No Report was written; the Result sets {names} it "
                 f"computed before stay in the project.",
        project=project, next_step=refusal["next"])


def build_no_dominant_orders_error(project: str, spectrogram: str) -> Dict[str, Any]:
    """The spectrogram showed no Dominant order to cut: no Report, nothing kept."""
    return build_tool_error(
        FAILED, f"The spectrogram '{spectrogram}' shows no Dominant order, so there is nothing to "
                f"cut; no Report was written and nothing was kept.",
        project=project,
        next_step="Tell the user; the run may hold no rpm-tracked order content.")


def build_report_name_error(project: str, typed: str) -> Dict[str, Any]:
    """A `name` nothing of which can name the Report's folder and Result sets."""
    return build_tool_error(
        INVALID_ARGUMENT, f"'{typed}' cannot name a Report: nothing of it is left as a folder name.",
        project=project, next_step=f"Call {REPORT} again with a `name` of letters and digits.")


def build_no_slide_master_warning() -> str:
    """The Report's `warnings` when no Slide master is picked: the built-in one dressed it."""
    return ("No Slide master is picked in Settings > Reports; the Report is dressed in the "
            "neutral built-in one.")


def build_unused_slide_master_warning(path: str, why: str) -> str:
    """The Report's `warnings` when the Slide master at `path` could not dress it, for `why`."""
    return (f"The Slide master '{path}' could not be used: {why}. The Report is dressed in the "
            f"neutral built-in one; pick another in Settings > Reports.")


def build_kept_entry(result_set: str) -> str:
    """The server log's line for a Result set a Report that did not succeed left in the project."""
    return f"{REPORT}: kept Result set '{result_set}': the project is open in a Spectra window"


def build_take_back_failed_entry(result_set: str, error: BaseException) -> str:
    """The server log's line for a Result set a Report that did not succeed could not take back."""
    return f"{REPORT}: could not take back Result set '{result_set}': {type(error).__name__}: {error}"
