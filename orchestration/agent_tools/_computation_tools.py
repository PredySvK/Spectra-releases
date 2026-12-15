"""
compute: the Agent computes a Result set over a saved Measurement selection
the way the user's Calculate & Save does (mcp-tools §1.352, mcp-project
§1.358): the same plan and Batch run, with the user's Current DSP
parameters re-read before each call and `overrides` for this one call.

A `name` the project has already is replaced only after the user said yes
(`confirm_change`, mcp-project §1.355 b.1), asked once everything else of
the call checked out and before the job starts; the run then overwrites the
set as Calculate & Save's Overwrite does, keeping its id and name.

The run is a job (mcp-server §1.359): the call waits for it up to
FIRST_WAIT_S, then answers with its `job_id`; a cancelled run writes
nothing and ends `outcome: cancelled`. A window that takes the project's
claim meanwhile stops the run right before it commits (`before_commit`,
§1.355 b.5). The answer tells counts, axis ranges and
units of the new set and which measurements it skipped -- never curve
values; a run that produced no curve writes nothing and is `failed`.

describe(what=dsp_parameters) reads the same Current DSP parameters.
"""

import os
from typing import Any, Callable, Dict, List, Tuple

from core.block_kinds import KIND_SPECTROGRAM, KIND_SPECTRUM
from core.project_model import ResultSetRef
from io_modules.project_store import project_folder
from io_modules.result_cache import ResultCacheReader, sanitize_result_set_label
from session.settings import build_unit_preferences
from view_models.agent_tools import (
    COMPUTE,
    COMPUTE_KINDS,
    DSP_CURRENT,
    AxisFacts,
    ComputationFacts,
    build_computed_result_set,
    build_dsp_parameters_description,
    build_replace_question,
    build_window_holds_refusal,
)
from view_models.analysis_kinds import (
    resolve_ribbon_dsp_fields,
)
from view_models.display_prefix import resolve_number_format
from view_models.plot import resolve_shown_unit

from ._agent_host import AgentHost
from ._agent_jobs import AgentJob, run_as_job
from ._computation_run import (
    ANALYSIS_BY_KIND,
    ComputationGaps,
    ComputedResultSet,
    plan_computation,
    resolve_dsp_choice,
    run_computation,
)
from ._confirmations import confirm_change, resolve_project_name, resolve_result_set_key
from ._project_lookup import resolve_selection
from ._graph_pngs import resolve_tab_display_settings
from ._tool_call import ToolCall, build_invalid_argument
from ._write_rules import run_write

_RESULT_SET = "Result set"


def run_compute(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """compute(kind, selection, name?, overrides?, dsp?) in the open project; the write rules ran before."""
    written = arguments["project"]
    kind = arguments["kind"]
    session = host.session
    selection = resolve_selection(host, written, arguments["selection"], COMPUTE)
    typed = (arguments.get("name") or "").strip()
    # The name the folder and the project will carry, as the session makes it.
    name = sanitize_result_set_label(typed)
    if typed and not name:
        raise build_invalid_argument(
            written, f"'{typed}' cannot name a Result set: nothing of it is left as a folder name.",
            "Call again with a `name` of letters and digits.")
    existing = next((item for item in session.project.result_sets if item.label == name),
                    None) if name else None
    computing = call.jobs.find_claim(name) if name else None
    if computing is not None:
        raise build_invalid_argument(
            written, f"Job '{computing.job_id}' is computing a Result set '{name}' already.",
            "Call again with a new `name`.")

    overrides = dict(arguments.get("overrides") or {})
    dsp = arguments.get("dsp", DSP_CURRENT)
    planned = plan_computation(host, written, kind, selection.name, name, resolve_dsp_choice(host, dsp),
                               overrides, tool=COMPUTE)
    if existing is not None:
        # Replacing it is asked before the job starts, never while it runs (§1.355 b.1).
        question = build_replace_question(
            _RESULT_SET, name, resolve_project_name(host, written),
            detail=f"It is a {existing.kind} over {len(existing.source_ids)} measurement(s); "
                   f"the new one is a {kind} over the Measurement selection '{selection.name}'.")
        if not confirm_change(call, host, arguments, action="replace", target=(_RESULT_SET, name),
                              state=resolve_result_set_key(existing), question=question):
            return
        planned = planned.overwriting(existing)
    facts = ComputationFacts(name=planned.label, kind=kind, selection=selection.name, dsp=dsp,
                             overrides=overrides, replaced=existing is not None)

    def work(job: AgentJob) -> None:
        def committed(computed: ComputedResultSet) -> None:
            ref = computed.ref
            if name and ref.label != name:
                # The session gave it another name: a folder of that name was there already.
                job.warn(f"Saved as '{ref.label}': the name '{name}' was taken by a folder "
                              f"in the project's cache.")
            result = _read_computed_facts(host.session.path or written, ref, facts, computed.gaps,
                                          _resolve_unit_shown(host, kind))
            done = "replaced" if facts.replaced else "computed"
            run_write(job, host, COMPUTE, written, f"{_RESULT_SET} '{ref.label}' {done}",
                      lambda: job.succeed(build_computed_result_set(written, result)))

        run_computation(job, host, planned, committed,
                        refusal=lambda: build_window_holds_refusal(COMPUTE, written))

    run_as_job(call, written, work, claim=name)



def run_describe_dsp_parameters(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """
    describe(what=dsp_parameters): the user's Current DSP parameters, read
    again now; the common argument check refused every other argument.
    """
    parameters = host.dsp_parameters
    parameters.reload()
    kinds = {
        kind: {field.name: parameters.value(ANALYSIS_BY_KIND[kind], field.name)
               for field in resolve_ribbon_dsp_fields(ANALYSIS_BY_KIND[kind])}
        for kind in COMPUTE_KINDS
    }
    call.succeed(build_dsp_parameters_description(kinds, parameters.tacho_cleaning.params))


def _resolve_unit_shown(host: AgentHost, kind: str) -> Callable[[str, str], str]:
    """
    (stored value unit, Channel type) -> the unit a new graph tab shows a
    curve of `kind` in: the user's Format, Amplitude, dB or colour scale,
    Display unit and Display prefix -- not the canonical unit it is stored in.
    """
    host.settings.reload()
    host.dsp_parameters.reload()
    prefs = build_unit_preferences(host.settings, host.session.x_axis_unit)
    settings = resolve_tab_display_settings(host, prefs, ANALYSIS_BY_KIND[kind])
    spectral = kind in (KIND_SPECTRUM, KIND_SPECTROGRAM)
    amplitude_mode = settings.spectrum_amplitude_mode if spectral else settings.amplitude_mode
    decibel = "dB" in settings.color_scale if kind == KIND_SPECTROGRAM else settings.decibel_scale

    def shown(value_unit: str, channel_type: str) -> str:
        unit = resolve_shown_unit(kind, value_unit, channel_type, settings.spectrum_format, amplitude_mode,
                                  prefs, decibel=decibel)
        return resolve_number_format(unit, prefs).shown_unit

    return shown


def _read_computed_facts(project_path: str, ref: ResultSetRef, facts: ComputationFacts, gaps: ComputationGaps,
                         unit_shown: Callable[[str, str], str]) -> ComputationFacts:
    """
    What the new set holds, read from its files without its values: curves
    per Channel type, every axis' span and the value units as a new graph
    tab shows them (`unit_shown`); and which of the covered measurements it
    skipped or holds only in part (`gaps`).
    """
    curves: Dict[str, int] = {}
    axes: Dict[Tuple[str, str], List[float]] = {}
    units: List[str] = []
    folder = os.path.join(project_folder(project_path), ref.file)
    with ResultCacheReader(folder) as reader:
        for source in reader.list_sources():
            for channel in source.channel_names:
                extent = reader.read_extent(source.source_id, channel)
                curves[extent.channel_type] = curves.get(extent.channel_type, 0) + len(extent.blocks)
                for block in extent.blocks:
                    unit = unit_shown(block.value_unit, extent.channel_type)
                    if unit not in units:
                        units.append(unit)
                    for axis in block.axes:
                        span = axes.setdefault((axis.quantity, axis.unit), [axis.low, axis.high])
                        span[0], span[1] = min(span[0], axis.low), max(span[1], axis.high)
    return ComputationFacts(
        name=ref.label, kind=facts.kind, selection=facts.selection,
        measurements=len(set(ref.source_ids)), curves=curves,
        axes=[AxisFacts(quantity, unit, low, high) for (quantity, unit), (low, high) in axes.items()],
        value_units=units, dsp=facts.dsp, overrides=facts.overrides, replaced=facts.replaced,
        skipped=gaps.skipped, partial=gaps.partial)
