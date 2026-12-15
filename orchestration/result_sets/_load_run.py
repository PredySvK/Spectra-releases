"""Runs a confirmed Load Result Sets plan: one background read per result set,
landed onto one dock's result sets in plan order."""

from __future__ import annotations

import dataclasses
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Set

from core.jobs import JobState, job_step
from io_modules.item_location import ResultSetItem, read_result_set_items
from view_models.plot import GraphResultSets, ResultSetLanding, build_stored_spectrogram
from view_models.trace_filter import resolve_stored_curves_already_held

from orchestration.dock_tasks import PURPOSE_RESULT_SETS, DockTasks
from orchestration.result_sets._load_plan import ResultSetLoadPlan


def resolve_stored_item(item: ResultSetItem, path_by_source_id: Mapping[str, str]) -> ResultSetItem:
    """
    An item ``read_result_set_items`` read, as it goes onto a graph: with
    ``source_path``, the current path of its measurement (``ResultSetItem.meta``).
    """
    return dataclasses.replace(item, source_path=path_by_source_id.get(item.source_id))


def apply_result_set_items(result_sets: GraphResultSets, result_set_id: str,
                           items: Sequence[ResultSetItem], source_location: Any,
                           draw_curve: Callable[[ResultSetItem], None],
                           request: Any = None) -> Optional[ResultSetLanding]:
    """
    The items of the Result set ``result_set_id`` land on the graph whose
    ``result_sets`` these are, as one change (#440): its curves drawn by
    ``draw_curve``, its spectrograms held by the graph as references
    (``build_stored_spectrogram``); an item the graph already shows live
    is adopted into the set, not drawn twice (#116). None when the set is
    no longer pending for ``request`` -- the user unticked it meanwhile, or
    asked for it anew (AS09) -- and nothing lands.
    ``source_location`` is the session's: where each measurement sits now.
    """
    stored = [resolve_stored_item(item, source_location.paths_by_entry_id) for item in items]
    with result_sets.coalesce_changes():
        landing = result_sets.land(
            result_set_id, [item for item in stored if not item.is_spectrogram],
            lambda stored, held: resolve_stored_curves_already_held(
                stored, held, source_location.entries_by_path),
            [build_stored_spectrogram(item) for item in stored if item.is_spectrogram],
            by=request,
        )
        if landing is not None:
            for curve in landing.to_draw:
                draw_curve(curve)
    return landing


def run_result_set_load(
    plan: ResultSetLoadPlan,
    session: Any,
    dock_tasks: DockTasks,
    *,
    dock_id: str,
    result_sets: GraphResultSets,
    draw_curve: Callable[[ResultSetItem], None],
    on_message: Callable[[str], None],
) -> Optional[int]:
    """Read ``plan``'s result sets onto the open tab ``dock_id``, whose
    ``GraphResultSets`` is ``result_sets``; the job id, or None when the plan
    reads nothing or the tab is not open.

    The load is a request of the tab's (``DockTasks.open_request``): once
    the tab closes nothing of it is called, so ``result_sets`` and
    ``draw_curve`` are only ever reached while the tab is up (NEW-4). The
    sets are pending for this request: unticked meanwhile, or asked for by
    a newer request, a set lands nothing of this one's (AS09).
    ``draw_curve`` draws one finished curve (its ``source_path`` already
    filled in) on that dock; the dock's Graph content holds the
    spectrograms (``apply_result_set_items``); nothing else here touches
    the dock.

    The sets count as pending from the moment the job is submitted
    (``GraphResultSets.request``) until they land, fail or are cancelled (ADR
    §1.194). One job, one step per set, run as a dock task of the dock
    (``PURPOSE_RESULT_SETS``): the dock is not settled until the job has
    landed, a failed read makes its settled report a failed one, closing the
    dock stops the job, and a second load queues behind the first instead of
    superseding it (§1.31, #1057). Steps that report out
    of order (``max_parallel`` > 1) are buffered and landed in plan order, so
    pens and legend order follow the plan (#375). A failed read abandons its
    set; a job that ends any other way than DONE abandons every set still
    pending (#375, #381). A curve the dock already shows live is adopted into
    the set, not drawn twice (#116); each set lands as one change (#440).

    The over-limit question is the caller's, asked before this is called --
    ``plan`` is the confirmed one.
    """
    read_plan = list(plan.read_plan)
    if not read_plan:
        return None
    label = f"Load Result Sets - {len(read_plan)} set(s)"
    request = dock_tasks.open_request(dock_id, label)
    if request is None:
        return None
    result_sets.request((item.result_set_id for item in read_plan), by=request)

    totals = {"curves": 0, "spectrograms": 0, "channels": 0, "adopted": 0}
    next_index = 0
    buffered: Dict[int, Any] = {}
    failed: Set[int] = set()

    def _land(step_index: int, payload) -> None:
        items, matched_channel_count, warnings = payload
        result_set_id = read_plan[step_index].result_set_id
        for message in warnings:
            on_message(f"WARNING: {message}")

        landing = apply_result_set_items(result_sets, result_set_id, items,
                                         session.source_location, draw_curve, request)
        if landing is None:
            return
        totals["adopted"] += landing.adopted
        spectrograms = sum(1 for item in items if item.is_spectrogram)
        totals["curves"] += len(items) - spectrograms
        totals["spectrograms"] += spectrograms
        totals["channels"] += matched_channel_count

    def _drain_ready() -> None:
        nonlocal next_index
        while next_index in buffered or next_index in failed:
            if next_index in buffered:
                _land(next_index, buffered.pop(next_index))
            else:
                failed.remove(next_index)
            next_index += 1

    def _on_step(payload, index) -> None:
        buffered[index] = payload
        _drain_ready()

    def _on_error(message, index) -> None:
        on_message(f"ERROR: Load Result Sets failed: {message}")
        result_sets.abandon([read_plan[index].result_set_id], by=request)
        failed.add(index)
        _drain_ready()

    def _on_done(record) -> None:
        if getattr(record, "state", JobState.DONE) is not JobState.DONE:
            result_sets.abandon([item.result_set_id for item in read_plan], by=request)
        already_shown = (
            f" {totals['adopted']} already shown as a live curve, not drawn twice."
            if totals["adopted"] else ""
        )
        spectrograms = (f" {totals['spectrograms']} spectrogram(s),"
                        if totals["spectrograms"] else "")
        on_message(
            f"SYSTEM: Load Result Sets -- {totals['curves']} curve(s),{spectrograms} "
            f"{totals['channels']} channel match(es).{already_shown}"
        )

    return dock_tasks.run_job(
        dock_id, label,
        [job_step(item.label, read_result_set_items, [item], None) for item in read_plan],
        purpose=PURPOSE_RESULT_SETS, lane="batch",
        on_step=_on_step, on_error=_on_error, on_done=_on_done, request=request,
    )
