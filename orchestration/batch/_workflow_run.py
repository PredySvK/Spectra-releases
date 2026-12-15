"""
The lifecycle half of a batch run: `run_batch` performs a runnable `BatchPlan`
under a `JobOwner` as one background job (ARCHITECTURE_DECISIONS §1.6, §1.13,
Epic P phases 5 / 7A / 7B). It supersedes the previous run *before* opening any
draft, opens one draft per save block, submits a step per measurement, and
reports the whole run once, through `on_finished`.

The other two thirds of the runner: `_batch_plan` decides what a run would do,
`_source_chain` is the worker-thread body of one step, handed the disk's
measurement reader from here (`_measurement_reader`). This is the only batch
path -- all three ribbon tabs and the Workflow tab's Run button come through
`plan_batch` + `run_batch`.

`run_graph`'s `scratch` bag, one per measurement, restores the per-file
`TrackingPlan` the pre-Epic-P controller used to build by hand; the numbers are
pinned by tests/test_order_tracking_runner_parity.py.

No Qt, no window and no app_context: every message this produces is returned as
data, and the thin wrapper in gui/workspace/workflow_run_controller.py owns when
and how to show it.
"""
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.channel_types import CHANNEL_TYPE_TACHO
from core.jobs import JobRecord, JobState, job_step
from core.workflow_graph import Workflow
from io_modules.result_cache import result_params_from_block
from orchestration.batch._batch_plan import BatchPlan
from orchestration.batch._measurement_reader import read_measurement_from_disk
from orchestration.batch._result_set_sink import ResultSetSink
from orchestration.batch._source_chain import (
    _BlockSavePlan, _MeasurementOutcome, _read_channel_types, _run_source_chain,
)
from orchestration.job_owner import JobOwner, WorkKind
from orchestration.tacho_interpolation import build_tacho_interpolation_line
from selection.tacho import find_tacho_interpolation
from session.data_pool import run_from_entry
from signal_processing.workflow import spec_for

#: A Batch run: results asked for and not written yet (background-work
#: §1.412), whose `on_done` lets its drafts go even once its owner ended. It
#: adds: a second run on the owner supersedes the first through
#: `stop_running_batch` -- before it opens a draft -- rather than racing it
#: into the same result-set folders.
BATCH_RUN = WorkKind("Batch run", replaces=False, requested=True, settles=True)

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class BatchOutcome:
    """
    How a run ended: the label it was started under, whether anything was
    written, the messages to log, and the job's terminal state -- `FAILED` when
    the run never reached the queue at all (no draft could be opened).
    `written_ids` pairs each save block that committed a set with that set's
    id, so a Batch run waiting to overwrite it knows which set it is (#967).
    """
    label: str
    written: bool
    messages: Tuple[str, ...]
    state: JobState
    written_ids: Tuple[Tuple[str, str], ...] = ()
    #: Every failure of the run that belongs to one measurement, as
    #: (Source ID, log line without the run's prefix), in the order it happened:
    #: what an Agent is told was skipped and why (mcp-tools §1.354 b.5).
    source_errors: Tuple[Tuple[str, str], ...] = ()
    #: Why the run computed and was not saved: what `before_commit` answered.
    refused: str = ""


# ---- running ----------------------------------------------------------------


@dataclass
class _RunState:
    """
    What the job's callbacks share, built whole *before* `submit`: the port
    allows `on_done` to arrive before `submit` returns (§1.70, contract 2).
    Each save block's account is its sink; `errors` are the failures of whole
    measurements, which every set of the run shares.
    """
    sinks: Dict[str, ResultSetSink]
    entries: List[Any]
    errors: List[str]
    source_errors: List[Tuple[str, str]] = field(default_factory=list)
    before_commit: Optional[Callable[[], str]] = None
    # The session and the project file the drafts were opened under. The
    # session is one object that swaps its project on New / Open / Save As, so
    # by the time `on_done` arrives it may name another project; committing
    # then would register the set in a project whose folder does not hold it
    # (#329).
    session: Any = None
    project_path: Optional[str] = None


def _open_save_plan(plan: BatchPlan, workflow: Workflow, session, *, compression) -> tuple:
    """
    Open one result-set draft per save block and pair it with its sink and its
    `_BlockSavePlan`. Returns (sinks, save_plan).

    Its own function because it is the one block that has to unwind itself:
    `begin_result_set` can fail on the second of two save blocks, and the first
    block's draft is a staging folder already on disk. On any failure every draft
    opened so far in this call is aborted and the original OSError/ValueError is
    re-raised for `run_batch` to report.
    """
    sinks: Dict[str, ResultSetSink] = {}
    save_plan: Dict[str, _BlockSavePlan] = {}
    opened: List[object] = []
    for workflow_block in plan.save_blocks:
        try:
            draft = session.begin_result_set(
                spec_for(workflow.block(workflow_block.block_id).block_type).produces,
                result_params_from_block(workflow, workflow_block.block_id), label=workflow_block.set_label,
                overwrite_result_set_id=workflow_block.overwrite_result_set_id,
                compression=compression,
            )
        except (OSError, ValueError):
            for spent in opened:
                session.abort_result_set(spent)
            raise
        opened.append(draft)
        sinks[workflow_block.block_id] = ResultSetSink(
            session, draft, all_channels=workflow_block.save.all_channels,
            overwrite_result_set_id=workflow_block.overwrite_result_set_id, what=workflow_block.sink_what,
        )
        save_plan[workflow_block.block_id] = _BlockSavePlan(
            block_id=workflow_block.block_id, draft=draft, save=workflow_block.save,
            overwrites=workflow_block.overwrite_result_set_id is not None,
        )
    return sinks, save_plan


#: Why a run stopped or never started when a newer one replaced it.
SUPERSEDED_WHY = "superseded by a newer run"
#: Why a Batch run stopped or never started when the user answered Interrupt (#968, #1294).
INTERRUPTED_WHY = "interrupted"
#: What the log says of a run that a newer one or the user's Interrupt stopped -- one text per end.
STOPPED_WHY = {JobState.SUPERSEDED: SUPERSEDED_WHY, JobState.INTERRUPTED: INTERRUPTED_WHY}


def stop_running_batch(owner: JobOwner, state: JobState = JobState.SUPERSEDED,
                       kind: WorkKind = BATCH_RUN) -> None:
    """
    Stop whatever batch of `kind` `owner` is running; its job ends `state`. Called when a new run
    is submitted, before it opens a draft (§1.71) -- SUPERSEDED -- and when the
    user answers Interrupt (`BatchRuns`, §1.266) -- INTERRUPTED -- never
    earlier: a run that is refused, or cancelled in one of its questions,
    leaves the running batch alone (§1.264).
    """
    owner.cancel(BATCH_RUN, state=state)


def run_batch(plan: BatchPlan, workflow: Workflow, session, owner: JobOwner, *,
              kind: WorkKind = BATCH_RUN,
              compression=None, on_message: Optional[Callable[[str], None]] = None,
              on_finished: Optional[Callable[[BatchOutcome], None]] = None,
              before_commit: Optional[Callable[[], str]] = None,
              cache_lookup: bool = False) -> None:
    """
    Perform a runnable `plan`: one job with one step per source file (ADR §1.13,
    §1.6 phases 5 / 7B).

    `cache_lookup`: each step asks the Cache lookup first and copies a hit's
    curves instead of computing them (results §1.406) -- except for a save
    block whose set overwrites one, which computes every curve.

    `on_message` takes the lines the launch itself produces -- the announcement
    of the submitted job, or the one error that stops it from being submitted at
    all. They are delivered *before* `submit`, because `on_done` may arrive
    before `submit` returns (§1.70, contract 2) and would otherwise report the
    finished run above the line announcing it. Everything the run has to say
    afterwards arrives once, through `on_finished`.

    The owner's previous run is superseded *before* any draft is opened:
    otherwise the old job outlives the new `begin_result_set` calls and its
    `abort()` then deletes the folders the new run is about to write into
    (audit 02, S1/1.4). An owner that has ended runs nothing: the run ends
    `CANCELLED`, its drafts thrown away. `kind` is the owner's work the run
    is -- a `settles` kind, so its drafts are let go even once the owner
    ended: `BATCH_RUN` in the window, the Agent job's own in its host.

    Only a `runnable` plan may be handed here -- a refused one has already said
    why, in its own messages.

    `before_commit` is asked once the run computed, right before its result
    sets are committed: a reason (non-empty) throws the drafts away and ends
    the run `FAILED` with `refused` -- the Agent's host asks whether a window
    took the project meanwhile (mcp-project §1.355 b.5).

    Whatever raises on the way to `submit`, or in it, still ends the run once:
    `FAILED`, its drafts thrown away, the error said through `on_message`
    (§1.238, #912). Only an exception from `on_finished` itself reaches the
    caller.
    """
    stop_running_batch(owner, JobState.SUPERSEDED, kind)
    report = _ReportOnce(on_finished)

    try:
        sinks, save_plan = _open_save_plan(plan, workflow, session, compression=compression)
    except (OSError, ValueError) as error:
        _say(on_message, f"ERROR: {plan.what} skipped -- {error}")
        _finish(report, plan, False, [], JobState.FAILED)
        return

    try:
        _submit_run(plan, workflow, session, owner, kind, sinks, save_plan, on_message, report,
                    before_commit, session.entry_cache_finder() if cache_lookup else None)
    except Exception as error:
        if report.reported:  # The outcome went out; what raised is its listener.
            raise
        _log.exception("%s failed before it was submitted", plan.what)
        _say(on_message, _unexpected_line(plan, error))
        _discard_uncommitted(sinks.values())
        _finish(report, plan, False, [], JobState.FAILED)


def _submit_run(plan: BatchPlan, workflow: Workflow, session, owner: JobOwner, kind: WorkKind,
                sinks: Dict[str, ResultSetSink], save_plan: Dict[str, _BlockSavePlan],
                on_message: Optional[Callable[[str], None]], report: "_ReportOnce",
                before_commit: Optional[Callable[[], str]] = None,
                finder: Optional[Callable] = None) -> None:
    state = _RunState(sinks=sinks, entries=[step.entry for step in plan.steps],
                      errors=list(plan.errors), source_errors=list(plan.source_errors),
                      before_commit=before_commit, session=session,
                      project_path=session.path)
    steps = [
        job_step(step.entry.relpath, _run_source_chain, step.entry, step.directory,
                 list(step.channel_labels), workflow, save_plan, read_measurement_from_disk, finder=finder)
        for step in plan.steps
    ]

    for line in _plan_tacho_interpolation_lines(plan, workflow):
        _say(on_message, line)

    # Last, and after everything the callbacks read has been built: `on_done`
    # may fire inside this call (§1.70, contract 2).
    _say(on_message, plan.submit_message)
    job_id = owner.run(
        kind, plan.job_label, steps,
        lane="batch", cancel_token_keyword="cancel",
        progress_keyword="progress_fn",
        # One unit per channel, so the job reads 12/30 channels, not 0/1 files.
        step_sizes=[max(1, len(step.channel_labels)) for step in plan.steps],
        on_step=lambda payload, index: _on_source_done(state, payload, index),
        on_error=lambda message, index: _on_source_failed(state, message, index),
        on_done=lambda record: _on_run_done(plan, state, record, report),
    )
    if job_id is None:      # the owner had ended: nothing ran, nothing is kept
        _discard_uncommitted(sinks.values())
        _finish(report, plan, False, [], JobState.CANCELLED)


def _plan_tacho_interpolation_lines(plan: BatchPlan, workflow: Workflow) -> List[str]:
    """One line per file and target rate the run will carry a tacho onto, said before it starts.

    Rates come from the project's stored channels. Said before the run starts,
    so also for a file whose curves a Cache hit then supplies (results §1.406);
    not at all for a graph that reads no tacho (Free Run, order-tracking §1.245).
    """
    if CHANNEL_TYPE_TACHO not in _read_channel_types(workflow):
        return []
    lines: List[str] = []
    for step in plan.steps:
        run = run_from_entry(step.entry, step.directory)
        found = find_tacho_interpolation(run, set(step.channel_labels)) if run is not None else None
        if found is not None:
            lines.extend(build_tacho_interpolation_line(step.entry.relpath, found.tacho_name, found.tacho_rate, rate)
                         for rate in found.channel_rates)
    return lines


def _say(on_message: Optional[Callable[[str], None]], message: str) -> None:
    if on_message is not None:
        on_message(message)


# ---- job callbacks (the thread that called submit) --------------------------


def _on_source_done(state: _RunState, payload: _MeasurementOutcome, index: int) -> None:
    source_id = state.entries[index].id
    state.errors.extend(payload.errors)
    state.source_errors.extend((source_id, message) for message in payload.errors)
    for block_id, contribution in payload.blocks.items():
        if contribution.errors:
            known = set(state.source_errors)
            state.source_errors.extend((source_id, message) for message in contribution.errors
                                       if (source_id, message) not in known)
        sink = state.sinks.get(block_id)
        if sink is not None:
            sink.add(contribution, index)


def _on_source_failed(state: _RunState, message: str, index: int) -> None:
    entry = state.entries[index]
    state.errors.append(f"{entry.relpath}: {message}")
    state.source_errors.append((entry.id, f"{entry.relpath}: {message}"))


def _on_run_done(plan: BatchPlan, state: _RunState, record: JobRecord, report: "_ReportOnce") -> None:
    """
    Settle the run and report it once. An exception nobody planned for --
    anything `ResultSetSink.finish` does not catch itself -- still ends the run
    `FAILED` with its uncommitted drafts thrown away: the job runner would only
    file it in `record.errors`, and the series waiting for this outcome would
    wait for ever (§1.238, #912).
    """
    try:
        _settle_run(plan, state, record, report)
    except Exception as error:
        if report.reported:  # The outcome went out; what raised is its listener.
            raise
        _log.exception("%s failed while it was being finished", plan.what)
        _discard_uncommitted(state.sinks.values())
        written_ids = _written_ids(state.sinks)
        _finish(report, plan, bool(written_ids), [_unexpected_line(plan, error)], JobState.FAILED,
                written_ids)


def _settle_run(plan: BatchPlan, state: _RunState, record: JobRecord,
                on_finished: Callable[[BatchOutcome], None]) -> None:
    what = plan.what
    messages: List[str] = []

    if record.state is not JobState.DONE:
        # Cancelled: each result set would cover an arbitrary subset of what
        # was asked for. The shards already written are deleted rather than
        # committed, so the project never gains a set whose label promises
        # coverage it does not have.
        for sink in state.sinks.values():
            sink.abort()
        # SUPERSEDED is not CANCELLED: a newer run replaced this one, the
        # user never asked for it to stop, and the log must not tell them
        # they cancelled something (audit 02, S3/3.7a, ADR 1.13).
        if record.state in STOPPED_WHY:
            messages.append(f"PROJECT: {what} {STOPPED_WHY[record.state]} -- nothing was written.")
        else:
            messages.append(f"PROJECT: {what} cancelled -- nothing was written.")
        _finish(on_finished, plan, False, messages, record.state)
        return

    if state.session.path != state.project_path:
        # The user opened, started or Save As'd another project while this
        # ran. The drafts sit in the old project's cache folder, which the
        # session no longer points at: committing would add a set to the new
        # project that names a folder it does not have, and leave the old
        # project an orphan folder it never registered (#329).
        for sink in state.sinks.values():
            sink.abort()
        messages.append(f"PROJECT: {what} finished after the project changed -- "
                        f"nothing was written.")
        _finish(on_finished, plan, False, messages, record.state)
        return

    refused = state.before_commit() if state.before_commit is not None else ""
    if refused:
        # Computed, but whoever started it may no longer write the project.
        for sink in state.sinks.values():
            sink.abort()
        messages.append(f"PROJECT: {what} not saved -- {refused}")
        _finish(on_finished, plan, False, messages, JobState.FAILED,
                source_errors=tuple(state.source_errors), refused=refused)
        return

    # dict.fromkeys, not a set: a failure that hit two save blocks is one
    # event and belongs in the log once.
    owned = dict.fromkeys(message for sink in state.sinks.values() for message in sink.errors)
    for message in [*state.errors, *owned]:
        messages.append(f"ERROR: {what} -- {message}")

    written = False
    for sink in state.sinks.values():
        sink_written, sink_messages = sink.finish(measurement_failed=bool(state.errors))
        messages.extend(sink_messages)
        written = sink_written or written
    _finish(on_finished, plan, written, messages, record.state, _written_ids(state.sinks),
            source_errors=tuple(state.source_errors))


def _written_ids(sinks: Dict[str, ResultSetSink]) -> Tuple[Tuple[str, str], ...]:
    return tuple((block_id, sink.result_set_id) for block_id, sink in sinks.items()
                 if sink.result_set_id is not None)


def _unexpected_line(plan: BatchPlan, error: Exception) -> str:
    return f"ERROR: {plan.what} failed unexpectedly -- {type(error).__name__}: {error}"


def _discard_uncommitted(sinks) -> None:
    """Throw away every draft not yet committed; a committed set stays in the project."""
    for sink in sinks:
        if sink.result_set_id is not None:
            continue
        try:
            sink.abort()
        except Exception:
            _log.exception("could not discard a result-set draft")


class _ReportOnce:
    """The run's `on_finished`, remembering whether its one outcome went out."""

    def __init__(self, on_finished: Optional[Callable[[BatchOutcome], None]]):
        self._on_finished = on_finished
        self.reported = False

    def __call__(self, outcome: BatchOutcome) -> None:
        self.reported = True
        if self._on_finished is not None:
            self._on_finished(outcome)


def _finish(on_finished, plan: BatchPlan, written: bool, messages: List[str],
            state: JobState, written_ids: Tuple[Tuple[str, str], ...] = (), *,
            source_errors: Tuple[Tuple[str, str], ...] = (), refused: str = "") -> None:
    if on_finished is not None:
        on_finished(BatchOutcome(label=plan.label, written=written,
                                 messages=tuple(messages), state=state, written_ids=written_ids,
                                 source_errors=source_errors, refused=refused))
