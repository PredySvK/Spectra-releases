"""
The planning half of a batch run: `plan_batch` decides *what* a run over a
MeasurementSelection would do -- it validates the graph, resolves the selection,
maps data roots and works out each save block's scope. It touches no disk and no
queue, and it says "no" as data: a refusal is a `BatchPlan` with
`runnable=False` whose messages already spell out why (ARCHITECTURE_DECISIONS
§1.71). `save_channel_types` hands the save blocks' type scope down to
`resolve()` so an `all_channels` selection never feeds the measurement's own
tacho in as a vibration channel.

No Qt, no window and no app_context.
"""
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, List, Mapping, Optional, Sequence, Set, Tuple

from core.measurement_selection import MeasurementSelection
from core.workflow_graph import SaveSpec, Workflow
from io_modules.project_store import resolve_root
from selection.measurement_selection import resolve as resolve_selection, resolve_unknown_columns
from orchestration.batch._in_pool_sources import resolve_in_pool_sources
from orchestration.batch._overwrite import UpcomingTarget
from signal_processing.workflow import check_versions, save_block_ids
from signal_processing.workflow_readiness import ISSUE_INPUT_NOT_CHOSEN, resolve_chain_readiness


@dataclass(frozen=True)
class PlannedSaveBlock:
    """
    One save block as the plan sees it: everything decided before a draft exists
    -- what its result set will be called, which existing set (if any) it replaces.

    `overwrite_upcoming` names a set a Batch run ahead is still writing: its id
    is unknown until that run ends, so `resolve_upcoming_overwrites` turns it
    into `overwrite_result_set_id` when this run starts (#967).

    `sink_what` is the name the sink puts in its own messages: the run's `what`
    when one block saves, and `what '<set label>'` when several do, so two
    "Saved result set" lines are not left to be told apart by the set they name.
    """
    block_id: str
    set_label: str
    overwrite_result_set_id: Optional[str]
    save: SaveSpec
    sink_what: str
    overwrite_upcoming: Optional[UpcomingTarget] = None


@dataclass(frozen=True)
class BatchStep:
    """
    One measurement's worth of work: the file, where it lives, its channels.

    `entry` is the plan's own copy of the project entry, taken at the click: the
    project keeps mutating its entries in place (Remove from the Data Pool clears
    `in_pool`, a setup or metadata edit rewrites them), and a run waiting behind
    another must compute what was planned, not what the pool says later
   .
    """
    entry: Any
    directory: str
    channel_labels: Tuple[str, ...]


@dataclass(frozen=True)
class BatchPlan:
    """
    What a run would do -- or why it will not happen -- as data.

    `messages` are the log lines the caller emits in order, the refusal
    included: a plan that is not `runnable` ends its messages with the line
    saying so, so the caller logs the same list either way and then looks at one
    flag. That is what keeps "the selection resolved to no runs" a decision of
    this floor rather than of whoever draws the window.
    """
    label: str
    what: str
    runnable: bool
    messages: Tuple[str, ...] = ()
    save_blocks: Tuple[PlannedSaveBlock, ...] = ()
    steps: Tuple[BatchStep, ...] = ()
    #: Failures known before the job starts (a file whose data folder is gone),
    #: as (Source ID, log line). They ride along to the end and are reported
    #: with the run's own errors.
    source_errors: Tuple[Tuple[str, str], ...] = ()
    #: The line announcing the submitted job, emitted by `run_batch`.
    submit_message: str = ""

    @property
    def errors(self) -> Tuple[str, ...]:
        """The failures known before the job starts, as log lines."""
        return tuple(message for _source_id, message in self.source_errors)

    @property
    def job_label(self) -> str:
        # Short on purpose: the status strip is narrow (#469). The log keeps
        # the full "Calculate & Save Data" wording.
        return f"Compute '{self.label}'"


def save_channel_types(workflow: Workflow) -> Optional[Set[str]]:
    """
    The channel types the run has to read at all: the union of the save blocks'
    `SaveSpec.channel_types`, or None as soon as one block imposes no constraint.

    None is "every type", so one unconstrained save block widens the run back to
    everything -- narrowing on the union would silently drop channels that block
    asked to keep. This is what stops an `all_channels` selection from feeding
    the tacho in as a vibration channel (`resolve`'s `channel_types`).
    """
    types: Set[str] = set()
    for block_id in save_block_ids(workflow):
        block_types = workflow.block(block_id).save.channel_types
        if not block_types:
            return None
        types.update(block_types)
    return types or None


def _refused(label: str, what: str, messages: List[str]) -> BatchPlan:
    return BatchPlan(label=label, what=what, runnable=False, messages=tuple(messages))


def plan_batch(workflow: Workflow, selection: MeasurementSelection, *,
               sources: Sequence[Any], schema: Mapping[str, Any],
               project_path: Optional[str], data_roots: Sequence[Any],
               label: str, what: str = "Run workflow",
               overwrite_by_block: Optional[Mapping[str, str]] = None) -> BatchPlan:
    """
    Decide what a run over `selection` would do, without touching a queue or a
    draft folder.

    `sources` is the project's whole SourceEntry list -- which of them are in
    the pool is this floor's rule, not the caller's. `schema` is the pool's
    merged master schema (what the selection's columns are judged by), and
    `project_path` with `data_roots` is what turns a root id into a folder on
    this machine.

    `overwrite_by_block` maps a save block id to the id of the result set that
    block's output should replace in place. A block absent from it starts a fresh
    set. A branching graph with two save blocks can overwrite one and keep the
    other -- there is no `single_save` gate on overwrite, that was a silent trap
    (the second save block's overwrite id was dropped).

    `what` is what the user pressed, for the log and the job title. The Workflow
    tab's Run button leaves the default; the ribbon fast path passes
    "Calculate & Save Data" so a batch does not report itself under a name that
    appears nowhere in the UI the user was looking at.
    """
    overwrite_by_block = overwrite_by_block or {}

    # The selection arrives as an argument, so the Input block's own is not asked.
    issues = [issue for issue in resolve_chain_readiness(workflow)
              if issue.code != ISSUE_INPUT_NOT_CHOSEN]
    if issues:
        return _refused(label, what, [f"ERROR: {what} skipped -- {issues[0].text}"])

    unknown = resolve_unknown_columns(selection, schema)
    if unknown:
        # Running on would compute over more than the user picked (§1.366).
        columns = ", ".join(repr(key) for key in unknown)
        noun = "a column" if len(unknown) == 1 else "columns"
        return _refused(label, what, [
            f"ERROR: {what} skipped -- Selection {selection.name!r} names {noun} "
            f"the metadata schema does not know: {columns}."])

    save_ids = save_block_ids(workflow)

    messages = [f"WARNING: {what} -- {warning}" for warning in check_versions(workflow)]

    candidates = resolve_in_pool_sources(sources)
    resolution = resolve_selection(
        selection, candidates, schema, channel_types=save_channel_types(workflow),
        time_responses_only=True,
    )
    messages.append(f"SYSTEM: {what} over {resolution.describe()}.")
    for relpath in resolution.skipped_non_time_sources:
        messages.append(f"SYSTEM: {what} -- {relpath}: Imported results skipped (not time responses).")
    for note in resolution.unevaluable_constraints:
        messages.append(f"WARNING: {what} -- {note}")
    if resolution.leaf_count == 0:
        messages.append(f"WARNING: {what} skipped -- the selection resolved to no runs.")
        return _refused(label, what, messages)

    directory_by_root = {}
    for root in data_roots:
        resolved = resolve_root(project_path, root)
        if resolved is not None:
            directory_by_root[root.id] = resolved

    # Only decides the default label ("<label>" vs "<label> - <block_id>"),
    # never overwrite -- that is per block now.
    single_save = len(save_ids) == 1
    save_blocks: List[PlannedSaveBlock] = []
    for block_id in save_ids:
        workflow_block = workflow.block(block_id)
        set_label = workflow_block.save.label or (label if single_save else f"{label} - {block_id}")
        sink_what = what if single_save else f"{what} '{set_label}'"
        save_blocks.append(PlannedSaveBlock(
            block_id=block_id, set_label=set_label,
            overwrite_result_set_id=overwrite_by_block.get(block_id),
            save=workflow_block.save, sink_what=sink_what,
        ))

    errors: List[Tuple[str, str]] = []
    steps: List[BatchStep] = []
    for entry in resolution.sources:
        directory = directory_by_root.get(entry.root_id)
        if directory is None:
            errors.append((entry.id, f"{entry.relpath}: its data folder is not available"))
            continue
        steps.append(BatchStep(
            entry=deepcopy(entry), directory=directory,
            channel_labels=tuple(resolution.channels_by_source[entry.id]),
        ))

    if not steps:
        # Decided here rather than after the drafts are open: nothing is on disk
        # yet, so a run that cannot happen never creates a staging folder only
        # to delete it again.
        messages.append(f"WARNING: {what} skipped -- no source file to run (none located).")
        return _refused(label, what, messages)

    set_count = f"{len(save_ids)} result set(s)" if not single_save else "1 result set"
    return BatchPlan(
        label=label, what=what, runnable=True, messages=tuple(messages),
        save_blocks=tuple(save_blocks), steps=tuple(steps), source_errors=tuple(errors),
        submit_message=(f"PROJECT: {what} '{label}' over {len(steps)} file(s) "
                        f"-> {set_count}..."),
    )
