"""Runs a planned channel drop: the order of its lanes, the claim-run-release
skeleton and the landing of what the lanes bring back."""

import dataclasses
import functools
import json
from typing import Any, Callable, Iterable, Mapping

from core.block_kinds import resolve_clipped_f_stop
from core.channel_drop import PLACE_KEY, RECIPE_KEY, TAB_CACHE_KEY, TACHO_KEY
from selection.tacho import is_tacho_channel
from session.open_tabs import GraphRecipe, build_recipe_channel
from session.trace_resolution import find_dropped_channel
from view_models.analysis_kinds import (
    ANALYSIS_ORDERS,
    ANALYSIS_OVERALL_LEVEL,
    ANALYSIS_SPECTROGRAM,
    ANALYSIS_TIME,
    resolve_analysis_kind,
    resolve_imported_analysis_kind,
)
from view_models.plot import overall_level_band_differs_from_dock

from orchestration.channel_drop._drop_config import resolve_drop_config
from orchestration.channel_drop._drop_plan import is_recompute, plan_channel_drop
from orchestration.channel_drop._drop_target import DropInputs, DropTarget
from orchestration.channel_drop._dropped_channels import (
    DroppedChannel,
    resolve_dropped_channels,
    resolve_tacho_per_file,
)
from orchestration.channel_drop._pending_drops import PendingDrops
from orchestration.channel_drop._routing import drop_key, drop_keys
from orchestration.channel_drop._spectrogram_routing import plan_spectrogram_drop
from orchestration.tab_cache import build_tab_cache_hit_line


@dataclasses.dataclass(frozen=True)
class DropOutcome:
    """What a drop accepted: ``accepted`` channels are being served on the
    tab -- or opened in a tab of their own --, ``added`` says one of them is a
    channel the graph did not hold, so what a Save writes has changed; a
    recompute of a held channel changes nothing a Save writes (#1058). True
    once anything was accepted."""

    accepted: int = 0
    added: bool = False

    def __bool__(self) -> bool:
        return self.accepted > 0


@dataclasses.dataclass(frozen=True)
class _Run:
    """What the lanes of one drop share.

    A descriptor the plan marked a recompute (``RECOMPUTE_KEY``) is a channel
    the graph already holds: it obeys the ribbon, never what the dock would
    fit a new channel to, and its curves replace the held ones in place (ADR
    §1.239, §1.324, #1058). ``what`` names what the drop draws in its job label
    (``_job_label``), None for "N channels".
    """

    target: DropTarget
    pending_drops: PendingDrops
    workers: Any
    what: str | None = None
    # The tab's Graph recipe: what a lane takes to serve joins it at once (dock §1.413).
    graph_recipe: GraphRecipe | None = None
    # Files already refused in this drop: it may run as several tasks, and a
    # file gets one error all the same.
    refused_paths: set = dataclasses.field(default_factory=set)
    # The channels (``drop_key``) new to the graph a lane took to serve.
    added: set = dataclasses.field(default_factory=set)

    @staticmethod
    def is_recompute(descriptor: Mapping) -> bool:
        """Whether ``descriptor`` recomputes a channel the graph holds."""
        return is_recompute(descriptor)

    @staticmethod
    def is_restore(descriptor: Mapping) -> bool:
        """Whether ``descriptor`` gives a reopened tab its saved channel back: it
        carries the recipe it was saved with (``RECIPE_KEY``), which it
        computes with, or -- saved before recipes were -- its saved place
        (``PLACE_KEY``). It changes nothing a Save writes (#1062)."""
        return bool(descriptor.get(RECIPE_KEY)) or PLACE_KEY in descriptor

    def resolve(self, descriptors) -> list[DroppedChannel]:
        """The pooled channels ``descriptors`` name; the rest refused in the log."""
        return resolve_dropped_channels(descriptors, self.target.run_lookup, self.target.log,
                                        refused_paths=self.refused_paths)


@dataclasses.dataclass(frozen=True)
class _Landing:
    """One curve a background lane brought back, as the run lands it.

    ``result`` is the ``LiveResult`` it came in -- None for a raw time
    channel, which is drawn and nothing else; ``draw`` draws it on the target
    and says False when it did not land (``DropTarget.draw_spectrogram``).
    """

    descriptor: dict
    channel_name: str
    result: Any
    draw: Callable[[], Any]


def run_channel_drop(target: DropTarget, descriptors: Iterable[dict], *,
                     pending_drops: PendingDrops, workers,
                     what: str | None = None, graph_recipe: GraphRecipe | None = None) -> DropOutcome:
    """Serve a drop on ``target``; what it accepted, true once anything was.

    ``pending_drops`` is the dock's record of drops in flight; ``workers`` is
    ``orchestration.live_compute`` -- its background functions and its
    cache-hit line builders (same floor, so the caller hands it in).
    ``what`` names what the drop draws, e.g. "Selection 'X'", in the job
    label the run composes from the tab's Analysis kind.

    ``graph_recipe`` is the tab's Graph recipe: every channel a lane takes to
    serve joins it the moment the drop is accepted, before anything lands,
    so a Save meanwhile writes it; one new to it whose compute fails or is
    cancelled before it ever landed leaves it again (dock §1.413 b.5), one it
    held before stays, missing (b.4).

    A channel the graph already holds is a recompute, whoever asks for it --
    Refresh, Refresh Last N, Auto Refresh or a drop of it again: it obeys the
    ribbon, its curves stay until the newer ones replace them in place, and
    only the newest compute of a channel lands (#1058).

    Accepted is not "drawn": the background lanes land their curves later, in
    their success callback on the GUI thread (``_land``). A channel that fails
    is logged and does not stop its siblings; a failed recompute leaves the
    channel's curves as they were.
    """
    facts = target.facts
    plan = plan_channel_drop(
        descriptors, facts, facts.plotted_keys,
        pending_drops.keys(),
        lambda: _ribbon_config(target).orders_to_extract,
        _result_content_orders(_Run(target, pending_drops, workers)),
    )
    if plan.is_empty:
        return DropOutcome()
    run = _Run(target, pending_drops, workers, what=what, graph_recipe=graph_recipe)
    routing = plan.routing

    if plan.count > 1:
        target.log(f"SYSTEM: Processing {plan.count} dropped channels in the background.")

    accepted = 0
    # Imported results opened in a tab of their own: that tab is new to a Save.
    opened_count = 0

    if routing.imported:
        # An Imported result is read, never computed: it joins a graph that shows its kind
        # and opens a tab of its own anywhere else.
        shown_here = [desc for desc in routing.imported if facts.is_graph
                      and resolve_imported_analysis_kind(desc.get("block_kind")) == facts.analysis_kind]
        elsewhere = [desc for desc in routing.imported if desc not in shown_here]
        if shown_here:
            accepted += _run_read(run, _IMPORTED, shown_here)
        opened = run.resolve(elsewhere)
        if opened:
            target.open_imported_channels(opened)
        accepted += len(opened)
        opened_count = len(opened)

    for group in plan.result_content_groups:
        accepted += _run_orders(run, _RESULT_CONTENT, group.descriptors, group.orders)

    for group in plan.order_groups:
        accepted += _run_orders(run, _ORDER_TRACKING, group.descriptors, group.orders)

    if routing.overall_level:
        accepted += _run_overall_level(run, routing.overall_level)

    for lane, lane_descriptors in ((_TIME, routing.time), (_SPECTRUM, routing.spectrum)):
        if lane_descriptors:
            # Accepted for processing -- the curves land later, in the task's success callback.
            accepted += _run_read(run, lane, lane_descriptors)

    if routing.spectrogram:
        accepted += _run_spectrogram(run, routing.spectrogram)

    if accepted > 0:
        target.refresh_tab_label()
    return DropOutcome(accepted, added=opened_count > 0 or bool(run.added))


def _job_label(run: _Run, count: int) -> str:
    """The one name of a drop's job: the tab's Analysis kind -- "Load" on a
    time tab, which only reads -- and what the drop draws, or how many
    channels the task serves. Every lane of one drop names its job alike, so
    a Selection dropped on a Spectrum tab is a Spectrum job (#1060)."""
    kind = run.target.facts.analysis_kind
    name = "Load" if kind == ANALYSIS_TIME else resolve_analysis_kind(kind).display_name
    return f"{name} — {run.what or f'{count} channels'}"


def _run_claimed(run: _Run, descriptors, worker, *args, render, **run_kwargs) -> None:
    """The one claim-run-release skeleton of every background drop lane.

    Claims the Pending drop, runs ``worker(*args)`` through ``target.run_task``
    under the drop's job label, one progress unit per channel, and releases
    the claim in the success, the error and the cancel callback, so a lane
    cannot forget a release. A Cancelled task draws nothing and logs
    nothing: its channels may simply be dropped again (#1097). The worker returns ``(rendered, log_lines)`` -- a row
    per channel that landed, a log line per one that failed;
    ``render(rendered)`` lands it on the GUI thread. A row short of
    ``descriptors`` is a channel that failed: the task failed in part.

    The task names its channels (``_channel_order_keys``), so it takes its place in
    each one's order of computes: a channel a newer task computes too is
    superseded here -- its row is not landed, and its failure is none of the
    tab's (#1058). A new drop of a channel the graph no longer holds is the
    newest compute of the whole channel while a recompute of it is in flight,
    so that recompute cannot land over its curves (#1068).
    """
    target = run.target
    channels = _task_channels(run, descriptors)
    run.pending_drops.claim(descriptors)
    run.added.update(drop_key(desc) for desc in descriptors
                     if not run.is_recompute(desc) and not run.is_restore(desc))
    # A channel the Graph recipe did not hold before this drop is new to the tab.
    fresh = frozenset()
    if run.graph_recipe is not None:
        served = [desc for desc in descriptors if not run.is_recompute(desc)]
        fresh = frozenset(drop_key(desc) for desc in served
                          if not run.graph_recipe.holds(build_recipe_channel(desc)))
        run.graph_recipe.add_channels(build_recipe_channel(desc) for desc in served)

    def _current(desc, superseded) -> bool:
        return superseded.isdisjoint(_channel_order_keys(desc))

    def _on_success(payload, superseded):
        run.pending_drops.release(descriptors)
        rendered, log_lines = payload
        for line in log_lines:
            target.log(line)
        landed = {drop_key(row[0]) for row in rendered}
        if any(drop_key(desc) not in landed and _current(desc, superseded) for desc in descriptors):
            target.note_failure()
        render([row for row in rendered if _current(row[0], superseded)])
        _settle_recipe(run, descriptors, fresh, _COMPUTE_FAILED)

    def _on_error(message, superseded):
        run.pending_drops.release(descriptors)
        if any(_current(desc, superseded) for desc in descriptors):
            target.log(f"ERROR: Dropped channel processing failed: {message}")
        _settle_recipe(run, descriptors, fresh, _COMPUTE_FAILED)

    def _on_cancelled():
        run.pending_drops.release(descriptors)
        _settle_recipe(run, descriptors, fresh, "loading cancelled")

    target.run_task(worker, *args, on_success=_on_success, on_error=_on_error,
                    on_cancelled=_on_cancelled,
                    channels=channels,
                    job_label=_job_label(run, len(descriptors)), progress_units=len(descriptors),
                    **run_kwargs)


# Why a channel whose task ended without it landing is missing (its legend row).
_COMPUTE_FAILED = "could not be read or computed (see the log)"


def _settle_recipe(run: _Run, descriptors, fresh: frozenset, reason: str) -> None:
    """The task of ``descriptors`` has ended: a channel it served that the tab
    does not hold and no other task computes never landed -- it failed or was
    cancelled. One new to the tab (``fresh``) leaves the Graph recipe (dock
    §1.413 b.5); one the recipe held before -- a reopened tab's, one whose
    file came back -- stays, missing for ``reason`` (b.4)."""
    recipe = run.graph_recipe
    if recipe is None:
        return
    held = run.target.held_channels()
    computing = run.pending_drops.computing_channels()
    failed = {key for key in {drop_key(desc) for desc in descriptors if not run.is_recompute(desc)}
              if key not in held and key not in computing}
    recipe.discard_channels(failed & fresh)
    recipe.mark_missing(failed - fresh, reason)


def _task_channels(run: _Run, descriptors) -> frozenset:
    """What a task of ``descriptors`` computes in its channels' order of
    computes: each one's ``_channel_order_keys``, and the whole channel for a
    new drop of one the graph no longer holds while a recompute of it is in
    flight -- that recompute is older, whatever orders each asks for (#1068)."""
    recomputing = run.pending_drops.recomputing() - run.target.facts.held_channels
    return frozenset(key for desc in descriptors for key in _channel_order_keys(desc)) | {
        drop_key(desc) for desc in descriptors
        if not run.is_recompute(desc) and drop_key(desc) in recomputing}


def _channel_order_keys(descriptor: Mapping) -> set[tuple]:
    """Under what ``descriptor`` takes its place in its channel's order of
    computes (channel-drop §1.325 point 4). A recompute replaces the whole channel,
    so it is the channel (``drop_key``) whatever orders it asks for -- a
    newer recompute asking for fewer orders still supersedes it. A new
    channel claims what it computes (``drop_keys``): a companion's orders, so
    it never supersedes a recompute of its channel nor is superseded by one."""
    return {drop_key(descriptor)} if _Run.is_recompute(descriptor) else drop_keys(descriptor)


def _by_recipe(run: _Run, channels) -> list[tuple[dict | None, bool, list[DroppedChannel]]]:
    """``channels`` split by the saved recipe their descriptors carry
    (``RECIPE_KEY``) and by whether they recompute a channel the graph holds,
    in drop order: ``(recipe, recompute, channels)``. A drop of new channels
    carries no recipe and stays one group.

    One task serves one config, so restored channels saved with different
    recipes are computed in as many tasks, and a recompute obeys
    the ribbon where a new channel fits the dock (#1058).
    """
    groups: dict[tuple, tuple[dict | None, bool, list[DroppedChannel]]] = {}
    for channel in channels:
        recipe = channel.descriptor.get(RECIPE_KEY) or None
        recompute = run.is_recompute(channel.descriptor)
        key = (None if recipe is None else json.dumps(recipe, sort_keys=True, default=str), recompute)
        groups.setdefault(key, (recipe, recompute, []))[2].append(channel)
    return list(groups.values())


def _ribbon_config(target: DropTarget):
    """The ribbon's config of the tab's Analysis kind."""
    return target.ribbon_config(target.facts.analysis_kind)


def _drop_config(target: DropTarget, inputs: DropInputs, recompute: bool, *,
                 fits_result_sets: bool = False):
    """The config a group without a saved recipe computes with
    (``resolve_drop_config``); ``fits_result_sets`` on the result-content lane."""
    kind = target.facts.analysis_kind
    return resolve_drop_config(
        kind, target.ribbon_config(kind), inputs, recompute=recompute,
        parameter_sets=target.parameter_sets() if fits_result_sets else None)


def _config_of(target: DropTarget, recipe, channels, read_drop_config):
    """``(config, restore)`` of one group: the config is ``read_drop_config()``
    for a new drop, the saved recipe over the ribbon for restored channels;
    ``restore`` is what restored channels bring to the worker -- their Tab
    cache files and the recipe line -- None for a drop of new channels
   ."""
    resolved = target.restored_config(recipe) if recipe is not None else None
    config = read_drop_config() if resolved is None else resolved.config
    restored = resolved is not None or any(channel.descriptor.get(TAB_CACHE_KEY) for channel in channels)
    return config, (target.drop_restore(resolved) if restored else None)


def _with_restore(worker, restore):
    """``worker`` handed what restored channels bring along; as it is for a new drop."""
    return worker if restore is None else functools.partial(worker, restore=restore)


def _land(run: _Run, landings: Iterable[_Landing], *, what: str = "FFT settings") -> None:
    """The one landing sequence of every background lane, on the GUI thread:
    per curve the result-set cache-hit line, the draw -- in place of the
    held curves for a recompute, at its saved place for a reopened tab's
    channel --, the Tab cache hit line and the keep; the whole drop as one
    draw; then the title.

    The title is refreshed here because the run's own end-of-drop refresh ran
    before the curves it was waiting on existed.
    """
    target, workers = run.target, run.workers
    analysis_name = resolve_analysis_kind(target.facts.analysis_kind).display_name
    with target.drawing():
        for landing in landings:
            result = landing.result
            subject = workers.build_curve_subject(analysis_name, landing.channel_name)
            if result is not None and result.from_cache:
                target.log(workers.build_cache_hit_line(subject, result.result_set_label, what=what))
            if run.is_recompute(landing.descriptor):
                # The channel's curves stayed on screen until now; these take their places (#1058).
                # A channel the user removed meanwhile does not come back (#1068).
                with target.replacing(landing.descriptor) as held:
                    drawn = landing.draw() if held else False
            elif PLACE_KEY in landing.descriptor:
                # A reopened tab's channel: at its saved place, in its saved pens (#1062).
                with target.placing(landing.descriptor):
                    drawn = landing.draw()
            else:
                drawn = landing.draw()
            if result is None or drawn is False:
                continue    # read only, or a recompute of a channel the tab no longer holds
            if result.from_tab_cache:
                target.log(build_tab_cache_hit_line(subject))
            target.keep(landing.descriptor, result)
    target.refresh_tab_label()


def _land_as_read(run: _Run, channels, rendered) -> None:
    """Each block drawn as it was read -- a time signal or an Imported result;
    nothing was computed, so nothing is kept."""
    target = run.target
    _land(run, [
        _Landing(desc, desc["channel_name"], None,
                 functools.partial(target.draw_time_curve, desc, data_block))
        for desc, data_block, _spectrum_result in rendered
    ])


def _land_spectra(run: _Run, channels, rendered) -> None:
    """Each spectrum made -- or found in a cache -- drawn and kept."""
    target = run.target
    _land(run, [
        _Landing(desc, desc["channel_name"], spectrum_result,
                 functools.partial(target.draw_spectrum_curve, desc, spectrum_result.blocks[0]))
        for desc, _data_block, spectrum_result in rendered
    ])


def _land_orders(run: _Run, rendered) -> None:
    target = run.target
    _land(run, [
        _Landing(desc, ch_name, result,
                 functools.partial(target.draw_order_curves, desc, ch_name, result.blocks))
        for desc, ch_name, result in rendered
    ])


def _land_overall_level(run: _Run, rendered) -> None:
    _land(run, [
        _Landing(desc, ch_name, result,
                 functools.partial(_draw_overall_level, run.target, result.blocks[0]))
        for desc, ch_name, result in rendered
    ], what="settings")


def _draw_overall_level(target: DropTarget, block) -> None:
    """One Overall Level curve, said once per curve added when the dock's
    curves integrate a different band and when its F max
    was clipped to the file's Nyquist (point 9)."""
    model = target.plot_model()
    if model is not None and model.traces and overall_level_band_differs_from_dock(model, block):
        target.log("WORKSPACE: Overall Level curves on this dock integrate different bands.")
    clipped = resolve_clipped_f_stop(block)
    if clipped is not None:
        requested, effective = clipped
        target.log(f"WORKSPACE: Overall Level F max clipped from {requested:g} Hz "
                   f"to {effective:g} Hz (file's Nyquist).")
    target.draw_overall_level_curve(block)


def _spectrum_drop_config(run: _Run, recompute: bool):
    return _drop_config(run.target, run.target.drop_inputs(), recompute)


@dataclasses.dataclass(frozen=True)
class _ReadLane:
    """What tells the read lanes -- Imported, Time and Spectrum -- apart; everything else they share in ``_run_read``. Each reads its channels
    in a background task (``read_simple_drops``).

    ``read_config(run, recompute)`` is the FFT config of the Spectrum lane,
    read on the GUI thread once per group (``_by_recipe``); None for a lane
    that only reads, which
    neither splits by recipe nor asks the cache. ``land(run, channels,
    rendered)`` lands what the task brings back.
    """

    read_config: Callable[[_Run, bool], Any] | None
    land: Callable[[_Run, Mapping, Any], None]


_IMPORTED = _ReadLane(read_config=None, land=_land_as_read)
_TIME = _ReadLane(read_config=None, land=_land_as_read)
_SPECTRUM = _ReadLane(read_config=_spectrum_drop_config, land=_land_spectra)


def _run_read(run: _Run, lane: _ReadLane, descriptors) -> int:
    """One task for the channels of a read lane -- one per saved recipe on the
    Spectrum lane; how many channels the pool holds and are served."""
    channels = run.resolve(descriptors)
    if not channels:
        return 0
    if lane.read_config is None:
        _run_read_group(run, lane, channels, None)
        return len(channels)
    for recipe, recompute, group in _by_recipe(run, channels):
        # Read on the GUI thread, before the worker starts: the worker must not reach the shell.
        config, restore = _config_of(
            run.target, recipe, group, functools.partial(lane.read_config, run, recompute))
        _run_read_group(run, lane, group, config, restore)
    return len(channels)


def _run_read_group(run: _Run, lane: _ReadLane, channels, config, restore=None) -> None:
    _run_claimed(
        run, [c.descriptor for c in channels], _with_restore(run.workers.read_simple_drops, restore),
        [(c.descriptor, c.run_index, c.channel_meta) for c in channels], config,
        run.target.cache_finder() if config is not None else None,
        render=functools.partial(lane.land, run, {drop_key(c.descriptor): c for c in channels}),
    )


@dataclasses.dataclass(frozen=True)
class _TrackedLane:
    """What tells the tracked lanes -- Order Tracking, Result content and Overall
    Level --
    apart; everything else they share in ``_run_tracked``.

    ``fits_result_sets`` says the lane's new channels fit the dock's result
    sets (``resolve_drop_config``); ``against_time(config)`` says the lane needs no tacho; ``analysis_kind``
    is the kind whose one refusal (``tacho_missing_message``) a file without
    one gets -- the line opening a tab of that kind says, too;
    ``worker(workers, inputs)`` is the background function; ``land`` lands
    what it brings back.
    """

    fits_result_sets: bool
    against_time: Callable[[Any], bool]
    analysis_kind: str
    worker: Callable[[Any, Any], Callable]
    land: Callable[[_Run, Any], None]


_ORDER_TRACKING = _TrackedLane(
    fits_result_sets=False,
    against_time=lambda config: False,
    analysis_kind=ANALYSIS_ORDERS,
    worker=lambda workers, inputs: functools.partial(
        workers.run_order_drops, with_overall_level=inputs.with_overall_level),
    land=_land_orders,
)

_OVERALL_LEVEL = _TrackedLane(
    fits_result_sets=False,
    against_time=lambda config: config.tracking_mode == "time",
    analysis_kind=ANALYSIS_OVERALL_LEVEL,
    worker=lambda workers, inputs: workers.run_overall_level_drops,
    land=_land_overall_level,
)


# A dock holding result sets: a new channel fits the dock -- a recompute
# obeys the ribbon; the Overall Level switch holds
# as on every lane.
_RESULT_CONTENT = dataclasses.replace(_ORDER_TRACKING, fits_result_sets=True)


def _result_content_orders(run: _Run) -> Callable[[Mapping, bool], Any]:
    """The orders a channel on the result-content lane asks for: of the config
    it will compute with, its saved recipe's when it carries one -- whose order
    list is the ribbon's, as a recipe names only its own order (ADR §1.204
    point 5). A recompute -- the plan tells it -- asks for the ribbon's
    (#1058). The plan reads each config once, and only when the lane is
    taken."""
    target = run.target
    read_config = functools.cache(lambda recompute: _drop_config(
        target, target.drop_inputs(), recompute, fits_result_sets=_RESULT_CONTENT.fits_result_sets))

    def read_orders(descriptor: Mapping, recompute: bool):
        recipe = descriptor.get(RECIPE_KEY)
        if recipe:
            return target.restored_config(recipe).config.orders_to_extract
        return read_config(recompute).orders_to_extract

    return read_orders


def _run_orders(run: _Run, lane: _TrackedLane, descriptors, orders) -> int:
    """Order cuts of one group of channels; how many channels are served."""
    return _run_tracked(
        run, lane, descriptors,
        lambda config: dataclasses.replace(config, orders_to_extract=list(orders)))


def _run_overall_level(run: _Run, descriptors) -> int:
    """Overall Level of one drop; how many channels are served."""
    return _run_tracked(run, _OVERALL_LEVEL, descriptors)


def _run_tracked(run: _Run, lane: _TrackedLane, descriptors,
                 for_group: Callable[[Any], Any] = lambda config: config) -> int:
    """One task per saved recipe on a tracked lane; how many channels have a
    tacho (or need none) and are served. ``for_group`` finishes the config
    of each group."""
    channels = run.resolve(descriptors)
    if not channels:
        return 0
    served = 0
    for recipe, recompute, group in _by_recipe(run, channels):
        inputs = run.target.drop_inputs()
        config, restore = _config_of(run.target, recipe, group, functools.partial(
            _drop_config, run.target, inputs, recompute, fits_result_sets=lane.fits_result_sets))
        served += _run_tracked_group(run, lane, group, for_group(config), inputs, restore)
    return served


def _refuse_without_tacho(run: _Run, analysis_kind: str, channel: DroppedChannel) -> None:
    """The one refusal of a file without a tacho, once per file and drop."""
    path = channel.descriptor["file_path"]
    if path not in run.refused_paths:
        run.refused_paths.add(path)
        run.target.log(resolve_analysis_kind(analysis_kind).tacho_missing_message.format(
            file_name=channel.descriptor["file_name"]))


def _run_tracked_group(run: _Run, lane: _TrackedLane, channels, config, inputs, restore) -> int:
    """Tacho is resolved once per source file; a file without one
    is refused once per drop with its Analysis kind's line. A
    file whose tacho the tab already read is neither searched nor read again."""
    target = run.target
    if not lane.against_time(config):
        channels, refused = resolve_tacho_per_file(channels)
        for channel in refused:
            _refuse_without_tacho(run, lane.analysis_kind, channel)
    prepared = [(c.descriptor, c.descriptor["channel_name"], c.run_index, c.channel_meta, c.tacho_meta)
                for c in channels]
    if not prepared:
        return 0

    _run_claimed(
        run, [c.descriptor for c in channels], _with_restore(lane.worker(run.workers, inputs), restore),
        prepared, target.cache_finder(), config, inputs.tracking_scratch,
        render=functools.partial(lane.land, run),
    )
    return len(prepared)


def _run_spectrogram(run: _Run, descriptors) -> int:
    """The channels dropped on a spectrogram, each read and computed in one
    task -- one per saved recipe (#1063); how many channels are served.

    ``plan_spectrogram_drop`` decides which: the channels it holds computed
    again, every new one, a dropped tacho riding on the channel it tracks.
    A channel is tracked against its file's own tacho, found and held as on
    every tracked lane, or against the tacho the user dropped onto it; a file without one is refused once in rpm mode.
    """
    target = run.target
    channels = run.resolve(descriptors)
    if not channels:
        return 0
    inputs = target.drop_inputs()
    kind = resolve_analysis_kind(target.facts.analysis_kind)
    plan = plan_spectrogram_drop(
        [(channel.descriptor, is_tacho_channel(channel.channel_meta)) for channel in channels],
        inputs.held, inputs.shown, kind_name=kind.display_name)
    for line in plan.messages:
        target.log(line)
    served = 0
    for recipe, recompute, group in _by_recipe(run, run.resolve(plan.computes)):
        config, restore = _config_of(target, recipe, group, functools.partial(
            _drop_config, target, inputs, recompute))
        rows = _spectrogram_rows(run, group, config, inputs)
        if not rows:
            continue
        _run_claimed(
            run, [row[0] for row in rows], _with_restore(run.workers.run_spectrogram_drops, restore),
            rows, target.cache_finder(), config, inputs.tracking_scratch,
            render=functools.partial(_land_spectrogram, run, plan.of_held),
        )
        served += len(rows)
    return served


def _spectrogram_rows(run: _Run, channels, config, inputs: DropInputs) -> list[tuple]:
    """The worker rows of ``channels`` (``run_spectrogram_drops``) in their
    order, each with its tacho: the one the user dropped onto it -- as the tab
    holds it, when it does -- or its file's own, resolved once per file in
    rpm mode; a channel of a file without one is refused."""
    target = run.target
    dropped_tacho, own = {}, []
    for channel in channels:
        desc = channel.descriptor
        tacho = desc.get(TACHO_KEY)
        if not tacho:
            own.append(channel)
            continue
        tacho_meta = find_dropped_channel(channel.run_index, tacho["channel_name"], tacho["channel_index"])
        if tacho_meta is None:
            target.log(f"WARN: Tacho '{tacho['channel_name']}' is not on '{desc['file_name']}'; "
                       f"'{desc['channel_name']}' is tracked against the file's own tacho.")
            own.append(dataclasses.replace(
                channel, descriptor={key: value for key, value in desc.items() if key != TACHO_KEY}))
            continue
        dropped_tacho[drop_key(desc)] = dataclasses.replace(channel, tacho_meta=tacho_meta)
    if config.tracking_mode != "time":
        own, refused = resolve_tacho_per_file(own)
        for channel in refused:
            _refuse_without_tacho(run, ANALYSIS_SPECTROGRAM, channel)
    served = {drop_key(channel.descriptor): channel for channel in own} | dropped_tacho
    rows = []
    for key in (drop_key(channel.descriptor) for channel in channels):
        channel = served.get(key)
        if channel is None:
            continue
        held = (inputs.held_tacho_blocks.get((key, int(channel.tacho_meta.index)))
                if key in dropped_tacho else None)
        rows.append((channel.descriptor, channel.descriptor["channel_name"], channel.run_index,
                     channel.channel_meta, channel.tacho_meta, held))
    return rows


def _land_spectrogram(run: _Run, of_held: frozenset, rendered) -> None:
    """Each spectrogram computed -- or found in a cache -- landed and kept; a
    compute of a channel the spectrogram held lands only while it still does."""
    target = run.target
    _land(run, [
        _Landing(desc, ch_name, result, functools.partial(
            target.draw_spectrogram, desc, result.blocks[0], result.tacho_block,
            only_if_held=drop_key(desc) in of_held, location=result.location))
        for desc, ch_name, result in rendered
    ])
