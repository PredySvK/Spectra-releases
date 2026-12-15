"""
The worker-thread half of a batch run: `_run_source_chain` reads one
measurement's channels through the reader it is handed
(`_measurement_reader`), runs the graph over each and writes that
measurement's shard into every save block it belongs to (ARCHITECTURE_DECISIONS
§1.21, §1.6.2). The ancestry rules that decide which save blocks a missing
mandatory bound channel blocks (`_blocked_save_blocks`, #331) live here with it.

A channel whose curves a save block already has in a saved Result set is not
computed: the batch asks the Cache lookup, as a live view does, and copies
the hit's blocks into its own shard (results §1.406). Only when every curve of
the measurement is taken is the measurement not read at all.

`run_unsaved_source_chain` runs the same graph over one measurement without
writing anything: what a caller keeps of each channel's blocks is its own.

`source_result_from` describes one measurement's results to the writer, shared
with the pre-existing tests of how a measurement is filed on disk.

No Qt, no window and no app_context.
"""
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import partial
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from core.block_kinds import resolve_clipped_f_stop, resolve_invalid_samples
from core.channel_types import CHANNEL_TYPE_TACHO
from core.data_block import NVHDataBlock, build_source_ref
from core.filed_channel import filed_name
from core.jobs import CancelToken, JobCancelled
from core.models import READING_WAVEFORM, ChannelMetadata, MeasurementRunIndex, resolve_channel_reading
from core.workflow_graph import SaveSpec, Workflow
from io_modules.import_template import resolve_template_read_by
from io_modules.result_cache import (
    ChannelBlocks, ResultSetDraft, SourceResult, write_result_shard,
)
from orchestration.batch._batch_plan import BatchStep, PlannedSaveBlock
from orchestration.batch._measurement_reader import MeasurementReader, OpenedMeasurement
from orchestration.live_compute import build_wanted_block_params, read_cached_blocks
from selection.measurement_selection import resolve_run_channel_type, save_spec_allows_channel
from selection.tacho import find_tacho_channel
from signal_processing.workflow import (
    needed_block_ids, resolve_unread_ports, run_graph, save_block_ids, sole_input_block_id, spec_for,
)


@dataclass(frozen=True)
class _BlockSavePlan:
    """
    What one save block needs the workers to know: where its shards go and the
    channel-level filter to apply per shard. `overwrites`: its set replaces
    one, so it computes every curve and takes no Cache hit -- Overwrite is how
    the user forces a recompute of that set (results §1.406).

    Frozen plain data because it is handed to background steps.
    """
    block_id: str
    draft: ResultSetDraft
    save: SaveSpec
    overwrites: bool = False


def _block_bindings(workflow_block) -> Dict[str, Tuple[str, bool]]:
    """A single block's bound ports -> (channel type, whether that port is mandatory)."""
    if workflow_block.is_input:
        return {}
    spec = spec_for(workflow_block.block_type)
    optional_ports = {port.name for port in spec.inputs if port.optional}
    return {
        port_name: (binding.channel_type, port_name not in optional_ports)
        for port_name, binding in workflow_block.bindings.items()
    }


def _block_bound_types(workflow_block) -> Dict[str, bool]:
    """A single block's bound channel types -> whether that port is mandatory."""
    return dict(_block_bindings(workflow_block).values())


def _block_read_types(workflow_block) -> Dict[str, bool]:
    """`_block_bound_types` without a port the block's computation ignores
    (`resolve_unread_ports`: the tacho of a block tracking against time)."""
    bindings = _block_bindings(workflow_block)
    unread = resolve_unread_ports(workflow_block) if bindings else set()
    return dict(typed for port_name, typed in bindings.items() if port_name not in unread)


def _merged_bound_types(workflow: Workflow,
                        block_types: Callable[[Any], Dict[str, bool]]) -> Dict[str, bool]:
    wanted: Dict[str, bool] = {}
    for workflow_block in workflow.blocks:
        for channel_type, required in block_types(workflow_block).items():
            wanted[channel_type] = wanted.get(channel_type, False) or required
    return wanted


def _required_channel_types(workflow: Workflow) -> Dict[str, bool]:
    """
    Channel type -> whether at least one block needs it on a mandatory port:
    every bound type, kept out of the primary inputs (`_plan_channels`) even
    where no block reads it -- a Free Run graph saving "Any type" does not
    compute the tacho as a channel.

    An optional port that is still bound (an rpm spectrogram's tacho, optional
    because Free Run takes none) is resolved when present and skipped when
    absent; a mandatory one missing
    used to fail the whole file -- now only the save blocks whose subgraph
    needs it (`_blocked_save_blocks`).
    """
    return _merged_bound_types(workflow, _block_bound_types)


def _read_channel_types(workflow: Workflow) -> Dict[str, bool]:
    """
    The part of `_required_channel_types` some block's computation reads: the
    bound channels a step reads off disk, and whether a run carries a tacho
    at all (`_plan_tacho_interpolation_lines`). A graph whose every tacho port
    tracks against time reads no tacho, as a live compute in Free Run does not.
    """
    return _merged_bound_types(workflow, _block_read_types)


def _read_bound_channels(entry, measurement: OpenedMeasurement, port_bound_types: Dict[str, bool]):
    """
    Read the channels that feed block ports (a spectrogram's or order cut's
    tacho). These are delivered to the graph through `bound_channels`, never as
    the primary input -- without that an all_channels selection paired with a
    typeless save spec ("Any type") slips the measurement's own tacho in as a
    vibration channel, order-tracks it against itself, and files the nonsense
    curve as a real channel (audit 02, finding S1/1.2).

    Returns (bound_channels, errors, missing_required). `missing_required` maps
    a *mandatory* port's channel type to the message when it is missing or
    unreadable -- the caller (`_run_source_chain`) turns that into per-block
    exclusion via `_blocked_save_blocks` rather than abandoning the whole file:
    a save block whose subgraph never binds that type still runs (#331).
    `errors` collects the same for an *optional* port (an rpm spectrogram's
    tacho; a Free Run one is not read, `_read_channel_types`): the graph goes on without the channel, but silently
    dropping *why* it could not be read left the blocks reporting "no tacho"
    once per channel, which is both untrue and a dead end for whoever reads the
    log (audit 02, finding S1/1.5).
    """
    bound_channels = {}
    errors: List[str] = []
    missing_required: Dict[str, str] = {}
    for channel_type, required in port_bound_types.items():
        try:
            block = _read_bound_channel(measurement, channel_type)
        except JobCancelled:
            raise
        except Exception as error:
            message = f"{entry.relpath}: {channel_type}: {error}"
            if required:
                missing_required[channel_type] = message
            else:
                errors.append(message)
            continue
        if block is None:
            if required:
                missing_required[channel_type] = f"{entry.relpath}: no '{channel_type}' channel"
            continue
        bound_channels[channel_type] = block
    return bound_channels, errors, missing_required


def _read_bound_channel(measurement: OpenedMeasurement, channel_type: str):
    """
    The block a port bound to `channel_type` takes, None when the file has none.

    A tacho is the one `find_tacho_channel` picks, the rule a live compute's
    `read_tacho` reads by: a first tacho that does not read
    fails here rather than the next one being taken. Any other type is the
    file's first computable channel of that type.
    """
    run = measurement.run
    if channel_type == CHANNEL_TYPE_TACHO:
        meta = find_tacho_channel(run)
    else:
        meta = next((m for m in run.computable_channels() if m.type == channel_type), None)
    return None if meta is None else measurement.read_channel(meta)


def _ancestry_mandatory_types(workflow: Workflow, block_id: str) -> Set[str]:
    """The mandatory bound channel types of `block_id` and everything upstream of it."""
    types: Set[str] = set()
    for current in needed_block_ids(workflow, {block_id}):
        types |= {
            channel_type for channel_type, required
            in _block_bound_types(workflow.block(current)).items() if required
        }
    return types


def _blocked_save_blocks(workflow: Workflow,
                        missing_required: Dict[str, str]) -> Dict[str, Dict[str, str]]:
    """
    Save block id -> {channel type: message} for the missing mandatory channel
    types that block it -- because it or a block upstream of it needs that type
    on a mandatory bound port.

    A save block absent from the result is unaffected: its subgraph never binds
    the missing type, so it runs and is saved even though a sibling branch of
    the same file cannot (#331) -- the same class of fix audit 02 S1/1.11
    already made for a failed channel via `block_errors`, extended here to a
    missing bound channel, which used to abandon the whole file via `fatal`.
    """
    if not missing_required:
        return {}
    blocked: Dict[str, Dict[str, str]] = {}
    for save_id in save_block_ids(workflow):
        hit = _ancestry_mandatory_types(workflow, save_id) & missing_required.keys()
        if hit:
            blocked[save_id] = {channel_type: missing_required[channel_type] for channel_type in hit}
    return blocked


def _run_branches(workflow: Workflow, inputs, bound_channels, cancel: Optional[CancelToken],
                  scratch: Dict[str, object], roots: Sequence[str]):
    """
    Run the graph for the save blocks `roots` over one channel and return
    (outputs, {save block id: error}) -- a branch that raises costs only its own
    save block its result, not a sibling's (#686).

    The branches run in one `run_graph` call first, so an ancestor they share is
    computed once. Only when that call raises and there is more than one root
    is each re-run alone, to tell the failing branch from the healthy ones; a
    shared ancestor that is itself at fault then fails every branch below it, as
    it should. The retry costs a channel that fails, never one that succeeds.
    Cancelling is not a branch failure and goes straight out.
    """
    try:
        return run_graph(workflow, inputs, bound_channels, cancel,
                         scratch=scratch, roots=set(roots)), {}
    except JobCancelled:
        raise
    except Exception as error:
        if len(roots) == 1:
            return {}, {roots[0]: error}
    outputs: Dict[str, list] = {}
    failures: Dict[str, Exception] = {}
    for root in roots:
        try:
            outputs.update(run_graph(workflow, inputs, bound_channels, cancel,
                                     scratch=scratch, roots={root}))
        except JobCancelled:
            raise
        except Exception as error:
            failures[root] = error
    return outputs, failures


@dataclass(frozen=True)
class _BlockContribution:
    """
    What one measurement contributed to one save block's Result set: the
    manifest entry of the shard written there (None while none is, or when
    the measurement gave the block no curve), the failures that belong to this
    block alone -- a bad channel, or a missing mandatory bound channel only its
    subgraph needs, so one block's failure cannot mark a sibling set "partial"
    (audit 02, S1/1.11; #331) -- and what the set's log counts: an Overall
    Level F max clipped to the file's Nyquist (§1.62 point 9, #131), a channel
    with invalid (NaN) samples (#673), and the channels taken from a Cache hit
    instead of computed, per Result set label (results §1.406).

    The worker builds it as the channels go (`with_failures`, `with_curves`)
    and hands it on whole, so a new notice is a field, the line that sets it
    and the line that reads it. Immutable: it crosses from the worker thread.
    """
    entry: Optional[dict] = None
    errors: Tuple[str, ...] = ()
    f_stop_clipped: bool = False
    invalid_samples: bool = False
    taken: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "errors", tuple(self.errors))
        object.__setattr__(self, "taken", MappingProxyType(dict(self.taken)))

    def with_failures(self, lines: Iterable[str]) -> "_BlockContribution":
        """This contribution with `lines` added to the block's own failures."""
        return replace(self, errors=(*self.errors, *lines))

    def with_curves(self, blocks: Sequence[NVHDataBlock], taken_from: Optional[str] = None
                    ) -> "_BlockContribution":
        """This contribution with one channel's curves kept: computed, or taken from Result set `taken_from`."""
        taken = dict(self.taken)
        if taken_from is not None:
            taken[taken_from] = taken.get(taken_from, 0) + 1
        return replace(
            self, taken=taken,
            f_stop_clipped=self.f_stop_clipped or any(resolve_clipped_f_stop(block) for block in blocks),
            invalid_samples=self.invalid_samples or any(resolve_invalid_samples(block) for block in blocks))


@dataclass(frozen=True)
class _MeasurementOutcome:
    """
    What one measurement's step hands back to the run: per save block of the
    plan, what the measurement contributed to its set, and the failures that
    hit every save block alike (the file, an optional bound channel, a channel
    this file does not have).

    Immutable all the way down: the containers are frozen on construction, so
    the value that crosses from the worker thread cannot be changed by either side.
    """
    blocks: Mapping[str, _BlockContribution] = field(default_factory=dict)
    errors: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "blocks", MappingProxyType(dict(self.blocks)))
        object.__setattr__(self, "errors", tuple(self.errors))


def _run_source_chain(entry, directory: str, channel_labels: Sequence[str],
                      workflow: Workflow, save_plan: Dict[str, _BlockSavePlan],
                      reader: MeasurementReader,
                      cancel: Optional[CancelToken] = None,
                      progress_fn: Optional[Callable[[int, int], None]] = None,
                      finder: Optional[Callable] = None):
    """
    Worker-thread body: read this file's channels, run the graph over each, and
    write this measurement's shard into every save block it belongs to.

    `reader` opens the measurement (`read_measurement_from_disk`, a fake in
    tests); the step reaches the disk through nothing else.

    `finder` is the Cache lookup (`ProjectSession.entry_cache_finder`), None
    to compute everything: a channel a save block finds there is copied from
    the hit instead of computed (results §1.406).

    The write happens out here, not in the GUI-thread callback, for two reasons
   : a spectrogram shard is tens of megabytes, so writing it on the
    GUI thread would stutter the window; and returning the manifest entries
    instead of the blocks means what crosses back to the GUI thread is names
    and numbers, not the arrays that were just persisted.

    No logging and no Qt here -- returns one `_MeasurementOutcome`: per save
    block a `_BlockContribution`, its `entry` the manifest entry of the shard
    written there (None for a block this file gave no curve), and the failures
    that hit every save block alike.

    The shards are filed under the stamp the reader took when it opened the
    measurement -- the one the Cache-hit check compared -- never one taken
    after the graph ran: a file replaced meanwhile would otherwise file the
    old curves under its new size, a hit for ever after (S23-1, results
    §1.406 point 5).
    """
    channels = _run_channels(entry, directory, channel_labels, workflow,
                             {block_id: plan.save for block_id, plan in save_plan.items()},
                             reader, cancel, progress_fn, lambda _label, _meta, blocks: blocks,
                             None if finder is None else partial(_take_cached, finder, entry, save_plan))
    if channels.measurement is None or not any(channels.per_block.values()):
        return _MeasurementOutcome(blocks=channels.contributions, errors=channels.errors)

    contributions = dict(channels.contributions)
    for block_id, results in channels.per_block.items():
        if not results:
            continue
        source = source_result_from(entry, results, channels.measurement.stamp)
        contributions[block_id] = replace(contributions[block_id],
                                          entry=write_result_shard(save_plan[block_id].draft, source))
    return _MeasurementOutcome(blocks=contributions, errors=channels.errors)


@dataclass(frozen=True)
class _Taken:
    """One channel's blocks for one save block, copied from a Cache hit, and the set they came from."""
    blocks: Tuple[NVHDataBlock, ...]
    result_set_label: str


def _take_cached(finder: Callable, entry, save_plan: Mapping[str, _BlockSavePlan], block_id: str,
                 run: MeasurementRunIndex, meta: ChannelMetadata) -> Optional[_Taken]:
    """
    The Cache lookup's hit for one channel of one save block, asked with what
    the block's Result set is identified by (its draft's kind and params), its
    blocks read with values through the reading a live view's hit takes
    (`read_cached_blocks`); None on a miss. A lookup or read that fails is a
    miss, as it is for a live view.
    """
    plan = save_plan[block_id]
    if plan.overwrites:
        return None
    draft = plan.draft
    wanted = build_wanted_block_params(draft.kind, draft.params.get("orders_to_extract") or ())
    if wanted == []:
        return None  # an order cut without orders has nothing to look up
    try:
        cached = finder(entry, meta.name, draft.kind, dict(draft.params), wanted, meta.index)
        if cached is None or not cached.blocks:
            return None
        _location, blocks = read_cached_blocks(cached, build_source_ref(run, meta))
    except (OSError, KeyError, ValueError):
        return None
    if not all(isinstance(block, NVHDataBlock) for block in blocks):
        return None
    return _Taken(tuple(blocks), cached.result_set_label)


def _unchanged_since_scan(entry, measurement: OpenedMeasurement) -> bool:
    """
    Whether the file the step opened has the byte count the lookup compares
    (`entry.size_bytes`, from the last scan) -- by the stamp its shard is
    filed under. A file replaced since would otherwise file the old curves
    under the new file's stamp, a hit for ever after (results §1.406).
    """
    stamp = measurement.stamp
    return stamp is not None and stamp["size"] == entry.size_bytes


@dataclass
class _ChannelRun:
    """
    What the graph made of one measurement's channels: the opened
    measurement (None when the file is not scanned), per save block the (channel meta, what `keep`
    made of its blocks) pairs and its `_BlockContribution` with no shard yet,
    and the failures that hit every save block alike.
    """
    measurement: Optional[OpenedMeasurement]
    per_block: Dict[str, List[Tuple[ChannelMetadata, Any]]]
    contributions: Dict[str, _BlockContribution]
    errors: List[str]


@dataclass(frozen=True)
class _PlannedChannel:
    """One channel of the measurement some save block keeps: where it is in the request, and which blocks."""
    position: int
    label: str
    meta: ChannelMetadata
    targets: Tuple[str, ...]


def _plan_channels(entry, run: MeasurementRunIndex, channel_labels: Sequence[str],
                   saves: Mapping[str, SaveSpec], port_bound_types: Mapping[str, bool]
                   ) -> Tuple[List[_PlannedChannel], List[str]]:
    """
    The channels of `channel_labels` a save block keeps, with those blocks,
    and a line for each label the file does not have.

    Which save blocks would keep a channel is decided *before* the graph
    runs. A channel no block saves produces nothing on disk and the graph has
    no other side effect, so running it is pure waste -- and for a selection
    resolved with all_channels that includes the tacho, which would otherwise
    be order-tracked against itself. The type is the one the plan resolved
    this channel by (the stored one, ADR §1.97), not the reader's: judged
    twice by two types, a planned channel was skipped here. Port binding
    stays on the reader's type -- it is about which signal the file holds,
    not about which channels were asked for.
    """
    planned: List[_PlannedChannel] = []
    missing: List[str] = []
    for position, label in enumerate(channel_labels):
        meta = run.available_channels.get(label)
        if meta is None:
            # Every channel-level message carries the file it came from: a batch
            # over forty files otherwise logged the same bare line three times
            # with no way to tell which files it meant (audit 02, S1/1.6).
            missing.append(f"{entry.relpath}: {label}: not found in this file")
            continue
        if resolve_channel_reading(meta) != READING_WAVEFORM:
            continue
        if meta.type in port_bound_types:
            continue    # fed to the graph as a bound channel, not a primary input
        channel_type = resolve_run_channel_type(entry, meta)
        targets = tuple(block_id for block_id, save in saves.items()
                        if save_spec_allows_channel(save, meta.name, channel_type))
        if targets:
            planned.append(_PlannedChannel(position, label, meta, targets))
    return planned, missing


def _run_channels(entry, directory: str, channel_labels: Sequence[str], workflow: Workflow,
                  saves: Mapping[str, SaveSpec], reader: MeasurementReader,
                  cancel: Optional[CancelToken],
                  progress_fn: Optional[Callable[[int, int], None]],
                  keep: Callable[[str, Any, list], Any],
                  take: Optional[Callable[[str, MeasurementRunIndex, ChannelMetadata], Optional[_Taken]]] = None,
                  ) -> _ChannelRun:
    """
    Reads one measurement's channels and runs the graph over each for the
    save blocks `saves` (save block id -> its SaveSpec) that keep it, as
    `_run_source_chain` documents; `keep(label, meta, blocks)` is what is
    held of each channel's blocks, called as soon as they are made.

    `take(save block id, run, channel)` is asked first, per channel and save
    block (`_take_cached`): what it hands back is kept instead of computed.
    When it covers every planned channel of every save block, neither the
    channels nor the bound tacho are read (results §1.406).
    """
    errors: List[str] = []
    # Per save block: the (channel meta, blocks) pairs this file contributes,
    # and what its set is told of them.
    per_block: Dict[str, List[Tuple[ChannelMetadata, Any]]] = {block_id: [] for block_id in saves}
    contributions: Dict[str, _BlockContribution] = {block_id: _BlockContribution() for block_id in saves}

    measurement = reader(entry, directory)
    if measurement is None:
        return _ChannelRun(None, per_block, contributions, [f"{entry.relpath}: not scanned yet"])
    run = measurement.run

    input_block_id = sole_input_block_id(workflow)
    # One bag for this measurement, shared by every channel of it: order
    # tracking's TrackingPlan comes off the tacho and the sweep settings, so
    # without this it would be re-derived per channel (run_graph's docstring
    # carries the measurement).
    scratch: Dict[str, object] = {}

    port_bound_types = _required_channel_types(workflow)
    planned, missing = _plan_channels(entry, run, channel_labels, saves, port_bound_types)
    taken = _take_planned(take, entry, measurement, planned, cancel)

    # The bound channels are read unless every planned curve was taken: a
    # measurement whose curves all come from Cache hits is not read at all.
    if not planned or any(block_id not in taken.get(channel.label, {})
                          for channel in planned for block_id in channel.targets):
        bound_channels, bound_errors, missing_required = _read_bound_channels(
            entry, measurement, _read_channel_types(workflow)
        )
        errors.extend(bound_errors)
    else:
        bound_channels, missing_required = {}, {}

    # A save workflow blocked by a missing mandatory bound channel (a file with no
    # tacho, on a graph that also saves a branch that never touches it) is
    # excluded from `run_graph`'s roots below rather than aborting the whole
    # file: its own message lands in its own block_errors, and the sibling save
    # block still gets this file (#331).
    blocked = _blocked_save_blocks(workflow, missing_required)
    for block_id, by_type in blocked.items():
        contributions[block_id] = contributions.get(block_id, _BlockContribution()).with_failures(by_type.values())
    active_root_ids = {block_id for block_id in saves if block_id not in blocked}
    if not active_root_ids:
        return _ChannelRun(measurement, per_block, contributions, errors)
    errors.extend(missing)

    for channel in planned:
        if cancel is not None:
            cancel.raise_if_cancelled()
        label, meta = channel.label, channel.meta
        # Channels finished so far, skipped ones included; the last one is
        # counted when the step returns, after the shard is written (#469).
        if progress_fn is not None and channel.position:
            progress_fn(channel.position, len(channel_labels))

        mine = taken.get(label, {})
        # Only the branches this channel is saved by and no hit covers are
        # computed: a branch whose SaveSpec does not want it would be thrown
        # away, and its failure used to cost the wanted one its result (#686).
        # A save block a missing mandatory tacho blocked takes no hit either:
        # it is "partial" for this file, not half computed and half taken.
        targets = [block_id for block_id in channel.targets if block_id in active_root_ids]
        to_compute = [block_id for block_id in targets if block_id not in mine]
        outputs: Dict[str, list] = {}
        if to_compute:
            try:
                vib_block = measurement.read_channel(meta)
            except JobCancelled:
                raise
            except Exception as error:
                for block_id in to_compute:
                    contributions[block_id] = contributions[block_id].with_failures(
                        [f"{entry.relpath}: {label}: {error}"])
            else:
                outputs, failures = _run_branches(
                    workflow, {input_block_id: vib_block}, bound_channels, cancel, scratch, to_compute)
                for block_id, error in failures.items():
                    contributions[block_id] = contributions[block_id].with_failures(
                        [f"{entry.relpath}: {label}: {error}"])
        for block_id in targets:
            hit = mine.get(block_id)
            blocks = list(hit.blocks) if hit is not None else outputs.get(block_id)
            if blocks:
                contributions[block_id] = contributions[block_id].with_curves(
                    blocks, None if hit is None else hit.result_set_label)
                per_block[block_id].append((meta, keep(label, meta, blocks)))

    return _ChannelRun(measurement, per_block, contributions, errors)


def _take_planned(take, entry, measurement: OpenedMeasurement, planned: Sequence[_PlannedChannel],
                  cancel: Optional[CancelToken]) -> Dict[str, Dict[str, _Taken]]:
    """
    Channel label -> {save block id: its Cache hit} for every planned channel
    `take` finds; nothing for a file that changed since its scan.
    """
    if take is None or not planned or not _unchanged_since_scan(entry, measurement):
        return {}
    taken: Dict[str, Dict[str, _Taken]] = {}
    for channel in planned:
        if cancel is not None:
            cancel.raise_if_cancelled()
        for block_id in channel.targets:
            hit = take(block_id, measurement.run, channel.meta)
            if hit is not None:
                taken.setdefault(channel.label, {})[block_id] = hit
    return taken


@dataclass(frozen=True)
class UnsavedSource:
    """
    One measurement computed and not saved (`run_unsaved_source_chain`):
    its Source ID, per save block what `keep` made of each channel, in
    channel order, every failure as a log line, and whether a channel held
    invalid (NaN) samples that left gaps in its blocks.
    """
    source_id: str
    kept: Mapping[str, Tuple[Any, ...]]
    errors: Tuple[str, ...]
    invalid_samples: bool = False


def run_unsaved_source_chain(step: BatchStep, workflow: Workflow, save_blocks: Sequence[PlannedSaveBlock],
                             keep: Callable[[str, Any, list], Any], reader: MeasurementReader,
                             cancel: Optional[CancelToken] = None) -> UnsavedSource:
    """
    Worker-thread body of a run that saves nothing: one planned measurement
    (`step` of a `BatchPlan`) through the graph exactly as a batch run
    computes it -- the same channels, bound tacho and SaveSpecs of
    `save_blocks` -- but each channel's blocks are handed to
    `keep(channel label, channel meta, blocks)` instead of a shard, so whoever
    needs only a reduction of them never holds them all. `reader` opens the
    measurement, as it does for a batch run. `cancel` stops it between
    channels, as it stops a batch run.
    """
    channels = _run_channels(step.entry, step.directory, step.channel_labels, workflow,
                             {block.block_id: block.save for block in save_blocks}, reader, cancel, None, keep)
    contributions = channels.contributions.values()
    errors = [*channels.errors, *(line for contribution in contributions for line in contribution.errors)]
    return UnsavedSource(step.entry.id, {block_id: tuple(kept for _meta, kept in pairs)
                                         for block_id, pairs in channels.per_block.items()}, tuple(errors),
                         any(contribution.invalid_samples for contribution in contributions))


def source_result_from(entry, results: List[tuple], stamp: Optional[dict]) -> SourceResult:
    """
    One measurement's results as the writer's SourceResult, filed under
    `stamp` -- the one the reader took (`OpenedMeasurement`) -- else the scan's.

    The one place that says how a measurement is described on disk -- which
    stamp wins, under which channel name the results are filed, and which
    Import template fingerprint says how the file was read (results §1.405).
    Runs on the worker that writes the shard.

    Two channels of one file can share a name (an ASC export with two "Mic"
    columns). A shard keys its channel groups by name, so both are filed
    under the name plus their channel index instead -- neither claims the bare
    name, so a lookup by that name misses rather than guessing which one it
    meant (#320).
    """
    names = [meta.name for meta, blocks in results if blocks]
    clashing = {name for name, count in Counter(names).items() if count > 1}
    return SourceResult(
        source_id=entry.id, relpath=entry.relpath,
        size_bytes=stamp["size"] if stamp else entry.size_bytes,
        mtime_ns=stamp["mtime_ns"] if stamp else entry.mtime_ns,
        excel_metadata=dict(entry.excel_metadata),
        read_by=resolve_template_read_by(entry.import_template),
        channels=[
            ChannelBlocks(channel_name=filed_name(meta.name, meta.index, clashing),
                          blocks=blocks)
            for meta, blocks in results if blocks
        ],
    )
