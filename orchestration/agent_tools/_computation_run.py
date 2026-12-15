"""
A computation of the Agent tools: compute's, a Report's and the Dominant-order
search's -- one computation over one saved Measurement selection, planned as
Calculate & Save plans it and run on a job's runner as Calculate & Save runs it
(mcp-tools §1.389).

- `resolve_dsp_choice`: the DSP Defaults or the Current DSP parameters, read
  once per call; every computation the call plans takes the same values,
  whatever the window or another call writes meanwhile.
- `plan_computation`: checks `overrides` (an unknown or unused one is the
  call's invalid_argument), plans and returns one `PlannedComputation` -- its
  Result set name, the measurements it covers, `overwriting` for a set it
  replaces. One saved selection plans exactly one computation.
- `run_computation`: runs it; a cancelled job settles `cancelled`, a run
  that produced no curve fails with each measurement's reason -- the same
  for every tool -- and a window that took the project is the caller's
  `refusal`. Only a committed Result set reaches the caller.
- `run_unsaved_computation`: runs it the same way but writes nothing; each
  channel's blocks go to the caller's `keep` on the worker (the Dominant-order
  search).

Both answer which covered measurements the run did not compute whole, each
with why (`ComputationGaps`), so compute, a Report and the search tell the
Agent the same.
"""

from dataclasses import dataclass, replace
from typing import Any, Callable, Collection, Dict, List, Mapping, Optional, Sequence, Tuple

from core.jobs import job_step
from core.project_model import ResultSetRef
from orchestration.batch import (
    BatchOutcome,
    CalculateAndSaveRequest,
    OverwriteCandidate,
    SelectionsInput,
    UnsavedSource,
    apply_overwrites,
    plan_calculate_and_save,
    plan_result_set_batches,
    read_measurement_from_disk,
    run_chain_batches,
    run_unsaved_source_chain,
)
from orchestration.dsp_parameters import DspParametersSnapshot
from signal_processing.workflow import BLOCKS
from view_models.agent_tools import (
    COMPUTE,
    COMPUTE_ORDER_CUT,
    COMPUTE_OVERALL_LEVEL,
    DESCRIBE,
    DESCRIBE_DSP_PARAMETERS,
    DSP_DEFAULTS,
    ComputationFacts,
    build_computation_failure,
)
from view_models.analysis_kinds import ANALYSIS_KINDS, FIELD_CHOICE, TRACKING_RANGE_FIELDS, resolve_ribbon_dsp_fields

from ._agent_host import AgentHost, window_holds_open_project
from ._agent_jobs import AGENT_COMPUTATION, AgentJob, run_job_steps
from ._pool_columns import resolve_pool_schema
from ._tool_call import ToolError, build_invalid_argument

# Block kind key -> the analysis kind whose ribbon tab holds its parameters.
ANALYSIS_BY_KIND = {kind.block_kind: kind.name for kind in ANALYSIS_KINDS}
# Block kind key -> the workflow block that produces it.
_BLOCK_BY_KIND = {spec.produces: block_type for block_type, spec in BLOCKS.items()}

# Order Tracking's "Overall Level + Residual": a ribbon field no order-cut Result set keeps.
_ORDER_OVERALL_LEVEL = "overall_level"
# Overall Level's F max: Full Bandwidth computes without it.
_F_STOP = "f_stop"

# Orders tracked over rpm, as Reports and the Dominant-order search compute them;
# overrides never write the Current DSP parameters.
RPM_TRACKED = {"tracking_mode": "RPM Tracked"}

# What the run answers when a window took the project meanwhile.
WINDOW_TOOK_PROJECT = "the project is open in a Spectra window"


@dataclass(frozen=True)
class DspChoice:
    """The call's `dsp` (DSP_CURRENT or DSP_DEFAULTS) and the Current DSP parameters as read for it."""

    name: str
    parameters: DspParametersSnapshot


@dataclass(frozen=True)
class PlannedComputation:
    """
    One computation of `kind` over the saved Measurement selection
    `selection`, writing the Result set `label` of the project as the Agent
    wrote it (`written`); `covered` are the measurements it is to cover --
    its planned steps and the unlocated ones. `chain` is the planned run.
    """

    written: str
    kind: str
    selection: str
    label: str
    covered: Tuple[str, ...]
    chain: Any

    def overwriting(self, existing: ResultSetRef) -> "PlannedComputation":
        """The same computation overwriting `existing` as Calculate & Save's Overwrite does: it keeps its id and name."""
        (chain,) = apply_overwrites((self.chain,), [
            {block.block_id: OverwriteCandidate(existing.label, existing.id) for block in self.chain.batch.save_blocks}])
        return replace(self, chain=chain, label=chain.batch.label)


@dataclass(frozen=True)
class ComputationGaps:
    """
    The covered measurements a computation did not compute whole, each as
    (Source ID, why): `skipped` it made nothing of, `partial` it made
    something of although some of their channels failed.
    """

    skipped: Tuple[Tuple[str, str], ...] = ()
    partial: Tuple[Tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ComputedResultSet:
    """The Result set a computation committed and the measurements it did not compute whole."""

    ref: ResultSetRef
    gaps: ComputationGaps


# keep(channel label, channel meta, blocks): what an unsaved computation keeps of one channel, on the worker.
Keep = Callable[[str, Any, list], Any]


@dataclass(frozen=True)
class UnsavedComputation:
    """
    What an unsaved computation made: per planned measurement, in the plan's
    order, what `keep` made of its channels -- per save block, channel by
    channel; empty for one not run or that made nothing. `gaps` as for a
    saved one; `invalid_samples` the Source IDs whose channels held invalid
    (NaN) samples that left gaps in their blocks.
    """

    kept: Tuple[Mapping[str, Tuple[Any, ...]], ...]
    gaps: ComputationGaps
    invalid_samples: Tuple[str, ...]


def resolve_dsp_choice(host: AgentHost, dsp: str) -> DspChoice:
    """`dsp` with the Current DSP parameters read again now -- once per call."""
    host.dsp_parameters.reload()
    return DspChoice(dsp, host.dsp_parameters.snapshot())


def plan_computation(host: AgentHost, written: str, kind: str, selection: str, name: str, dsp: DspChoice,
                     overrides: Optional[Mapping[str, Any]] = None, *, tool: str) -> PlannedComputation:
    """
    The computation of `kind` with `dsp` and `overrides` over the saved
    Measurement selection `selection`, the Result set named `name` (the
    plan's label when empty). An override the parameters do not hold or that
    the computation would not read, or a plan that cannot run, is the
    invalid_argument of `tool`, saying why.
    """
    analysis_kind = ANALYSIS_BY_KIND[kind]
    overrides = dict(overrides or {})
    from_defaults = dsp.name == DSP_DEFAULTS
    try:
        config = dsp.parameters.build_config(analysis_kind, overrides, from_defaults=from_defaults)
    except ValueError as error:
        raise build_invalid_argument(
            written, f"overrides: {error}.",
            f'Use the parameter names and values {DESCRIBE}(what="{DESCRIBE_DSP_PARAMETERS}") '
            f'shows under "{kind}".',
            valid=resolve_valid_overrides(analysis_kind, overrides)) from error
    unused = dsp.parameters.resolve_unused(analysis_kind, overrides, from_defaults=from_defaults)
    if unused:
        # An override is never dropped without a word (#1210).
        raise _build_unused_overrides_error(written, kind, unused)

    session = host.session
    schema = resolve_pool_schema(host)
    plans = plan_calculate_and_save(
        _BLOCK_BY_KIND[kind], config,
        CalculateAndSaveRequest(input=SelectionsInput((selection,)), custom_label=name),
        tacho_cleaning=dsp.parameters.tacho_cleaning, loaded_runs=host.pool.loaded_runs,
        sources_by_path=session.source_location.entries_by_path,
        find_selection=session.find_selection, schema=schema)
    refused = [message for plan in plans if not plan.runnable for message in plan.messages]
    if refused:
        raise build_invalid_argument(
            written, " ".join(refused), f"Tell the user why; {tool} over another selection.")
    chains = plan_result_set_batches(
        plans, sources=session.project.sources, schema=schema, project_path=session.path,
        data_roots=session.project.data_roots)
    if len(chains) != 1:
        # Calculate & Save plans one run per selection: anything else is a bug here, never the Agent's.
        raise RuntimeError(f"The Measurement selection '{selection}' planned {len(chains)} computations of "
                           f"{kind}, not one.")
    (chain,) = chains
    batch = chain.batch
    covered = tuple(dict.fromkeys([step.entry.id for step in batch.steps]
                                  + [source_id for source_id, _line in batch.source_errors]))
    return PlannedComputation(written=written, kind=kind, selection=selection, label=batch.label,
                              covered=covered, chain=chain)


def narrow_computation_channels(planned: PlannedComputation, labels: Collection[str]) -> PlannedComputation:
    """
    `planned` computing only the channels of `labels` (as the measurements
    name them): a measurement holding none of them is left out of the run and
    of what it covers; one the plan could not locate stays covered, its
    failure still told.
    """
    batch = planned.chain.batch
    steps = tuple(replace(step, channel_labels=kept) for step in batch.steps
                  for kept in [tuple(label for label in step.channel_labels if label in labels)] if kept)
    chain = replace(planned.chain, batch=replace(batch, steps=steps))
    covered = tuple(dict.fromkeys([step.entry.id for step in steps]
                                  + [source_id for source_id, _line in batch.source_errors]))
    return replace(planned, chain=chain, covered=covered)


def run_computation(job: AgentJob, host: AgentHost, planned: PlannedComputation,
                    committed: Callable[[ComputedResultSet], None],
                    refusal: Callable[[], Dict[str, Any]]) -> None:
    """
    Runs `planned` as Calculate & Save runs it, under an owner `job` opens;
    `committed` hears the Result set it wrote on the owning thread. A run
    stopped in a Jobs dock or by a re-read of the project ends the job
    `cancelled`, nothing committed; a run that wrote nothing fails `job` with each
    covered measurement's reason; a window that took the project meanwhile
    stops the commit (§1.355 b.5) and fails it with `refusal()`.
    """
    def finished(outcome: BatchOutcome) -> None:
        if outcome.refused:
            raise ToolError(refusal())
        ref = _resolve_written_set(host, outcome)
        gaps = resolve_computation_gaps(planned.covered, ref.source_ids if ref else (), outcome.source_errors)
        if ref is None:
            job.fail(build_computation_failure(
                planned.written, ComputationFacts(name=planned.label, kind=planned.kind, selection=planned.selection,
                                                  skipped=gaps.skipped),
                list(outcome.messages)))
            return
        committed(ComputedResultSet(ref, gaps))

    # The window may have changed them since: its Settings are this run's too.
    host.settings.reload(("result_cache_compression", "use_result_cache_lookup"))
    # The project as opened when the job began owns the run: a re-read meanwhile
    # stops it, its drafts are thrown away and nothing is committed.
    owner, landed = job.open_owner(planned.label, job.outcome_step(finished, lambda outcome: outcome.messages))
    run_chain_batches(
        (planned.chain,), host.session, owner, kind=AGENT_COMPUTATION,
        compression=host.settings.value("result_cache_compression"),
        cache_lookup=bool(host.settings.value("use_result_cache_lookup")), on_message=job.log,
        on_finished=landed,
        before_commit=lambda: WINDOW_TOOK_PROJECT if window_holds_open_project(host) else "")


def run_unsaved_computation(job: AgentJob, planned: PlannedComputation, keep: Callable[[int], Keep],
                            finished: Callable[[UnsavedComputation], None], *, label: str,
                            channels: Optional[Mapping[int, Collection[str]]] = None) -> None:
    """
    Computes `planned` as Calculate & Save does, through `run_job_steps`: a step
    per measurement named `label` in the Jobs dock, but writes nothing: each
    channel's blocks go to `keep(index)` -- `index` the measurement's place in
    the plan -- on the worker as soon as they are made, so none is held.
    `channels` narrows the run to those measurements (by index), each to
    those channel labels. `finished` hears what was kept on the owning thread
    as a step of `job`; a run stopped in a Jobs dock ends it `cancelled`.
    """
    chain = planned.chain
    steps = chain.batch.steps
    indices = list(range(len(steps))) if channels is None else sorted(channels)
    run_steps = [steps[index] if channels is None else replace(steps[index], channel_labels=tuple(
        name for name in steps[index].channel_labels if name in channels[index])) for index in indices]
    covered = planned.covered if channels is None else tuple(steps[index].entry.id for index in indices)

    def done(results: List[Optional[UnsavedSource]], errors: Dict[int, str]) -> None:
        kept:List[Mapping[str, Tuple[Any, ...]]] = [{} for _step in steps]
        # Measurements the plan could not locate failed before any step ran.
        source_errors = list(chain.batch.source_errors) if channels is None else []
        invalid: List[str] = []
        for position, (index, source) in enumerate(zip(indices, results, strict=True)):
            source_id = steps[index].entry.id
            if position in errors:
                source_errors.append((source_id, errors[position]))
            if source is None:
                continue
            source_errors.extend((source_id, line) for line in source.errors)
            if source.invalid_samples:
                invalid.append(source_id)
            kept[index] = source.kept
        held = [steps[index].entry.id for index in indices if any(kept[index].values())]
        finished(UnsavedComputation(tuple(kept), resolve_computation_gaps(covered, held, source_errors),
                                    tuple(invalid)))

    run_job_steps(job, label, [job_step(step.entry.relpath, run_unsaved_source_chain, step, chain.workflow,
                                        chain.batch.save_blocks, keep(index), read_measurement_from_disk)
                               for index, step in zip(indices, run_steps, strict=True)],
                  done, cancel_token_keyword="cancel")


def resolve_computation_gaps(covered: Sequence[str], held: Collection[str],
                             source_errors: Sequence[Tuple[str, str]]) -> ComputationGaps:
    """
    Which of the `covered` Source IDs a computation that made something of
    `held` did not compute whole, each with its first failure in
    `source_errors` -- "it produced no curve" for one skipped without one.
    """
    held = set(held)
    failed = {source_id for source_id, _line in source_errors}
    return ComputationGaps(
        skipped=tuple(_resolve_skip_reasons([source_id for source_id in covered if source_id not in held],
                                           source_errors)),
        partial=tuple(_resolve_skip_reasons([source_id for source_id in covered
                                            if source_id in held and source_id in failed], source_errors)))


def _resolve_written_set(host: AgentHost, outcome: BatchOutcome) -> Optional[ResultSetRef]:
    """The Result set the run committed, or None when it wrote none."""
    if not outcome.written:
        return None
    ids = {result_set_id for _block_id, result_set_id in outcome.written_ids}
    return next((ref for ref in host.session.project.result_sets if ref.id in ids), None)


def resolve_valid_overrides(analysis_kind: str, overrides: Dict[str, Any]) -> List[str]:
    """
    What refused ribbon values (compute's `overrides`, change_dsp_parameters)
    could have said: the parameter names when a name is unknown, else the
    choices of the first choice field whose value it cannot hold.
    """
    fields = {field.name: field for field in resolve_ribbon_dsp_fields(analysis_kind)}
    if any(name not in fields for name in overrides):
        return list(fields)
    refused = [fields[name] for name, value in overrides.items()
               if fields[name].kind == FIELD_CHOICE and fields[name].resolve_saved(value) is None]
    return list(refused[0].choices.labels) if refused else list(fields)


def _build_unused_overrides_error(written: str, kind: str, unused: Sequence[str]) -> ToolError:
    """
    The refusal of overrides the computation would not read, each with why:
    Order Tracking's Overall Level, which Calculate & Save never keeps either;
    F max under Full Bandwidth; a step or Tracking range of the tracking mode
    not computed; any other field only changes a graph tab.
    """
    reasons: List[str] = []
    steps: List[str] = []
    for name in unused:
        if kind == COMPUTE_ORDER_CUT and name == _ORDER_OVERALL_LEVEL:
            reasons.append(f"{name} is not part of an order-cut Result set: Calculate & Save keeps "
                           f"only the order cuts, the ribbon's \"Overall Level + Residual\" adds "
                           f"the Overall Level to a graph tab only")
            steps.append(f'for the Overall Level curve call {COMPUTE} with kind '
                         f'"{COMPUTE_OVERALL_LEVEL}" over the same selection')
        elif name == _F_STOP:
            reasons.append(f"{name} does not apply while full_bandwidth is on")
            steps.append("put full_bandwidth false in `overrides` too")
        elif name.startswith("step_") or any(name in names for names in TRACKING_RANGE_FIELDS.values()):
            reasons.append(f"{name} belongs to a tracking mode this computation does not track by")
            steps.append("put the matching tracking_mode in `overrides` too")
        else:
            reasons.append(f"{name} only changes what a graph tab does, not what is computed")
    return build_invalid_argument(
        written, f"overrides: {'; '.join(reasons)}.",
        "; ".join([f"Call {COMPUTE} again without {', '.join(unused)}", *dict.fromkeys(steps)]) + ".")


def _resolve_skip_reasons(source_ids: Sequence[str], source_errors: Sequence[Tuple[str, str]]
                     ) -> List[Tuple[str, str]]:
    """(Source ID, why) for each of `source_ids`, its first failure, "no curve" without one."""
    first: Dict[str, str] = {}
    for source_id, line in source_errors:
        first.setdefault(source_id, line)
    return [(source_id, first.get(source_id, "it produced no curve")) for source_id in source_ids]
