"""Pure planning for loading cached result-set curves into a dock."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Collection, Dict, Iterable, List, Optional, Tuple

from core.block_kinds import KIND_ORDER_CUT, KINDS, is_map_kind
from core.channel_types import CHANNEL_TYPE_GENERAL_DYNAMIC
from io_modules.project_store import project_folder
from io_modules.result_cache import (
    ReadPlanChannel,
    ReadPlanItem,
    ReadPlanSource,
    build_filed_channels,
    find_missing_result_set_files,
)
from selection.source_facets import sources_for_result_sets
from view_models.analysis_kinds import resolve_analysis_kind, resolve_result_set_kinds


@dataclass(frozen=True)
class ResultSetLoadPlan:
    """All decisions made before the GUI submits a result-set read job."""

    read_plan: Tuple[ReadPlanItem, ...] = ()
    estimated_curves: int = 0
    over_limit: bool = False
    messages: Tuple[str, ...] = ()


def _resolve_curves_per_channel(ref: Any) -> int:
    """Estimate how many curves reader will yield per channel for this result set."""
    if is_map_kind(ref.kind):
        # A spectrogram is held as a reference: only the Shown one is in memory.
        return 0
    if ref.kind == KIND_ORDER_CUT:
        orders = (getattr(ref, "params", None) or {}).get("orders_to_extract")
        if isinstance(orders, Collection) and not isinstance(orders, (str, bytes)):
            return len(orders)
    return 1


def _read_plan_source(source: Any) -> ReadPlanSource:
    """Every channel the project records for one measurement, as the reader
    goes looking for it."""
    filed = build_filed_channels(source.channels)
    return ReadPlanSource(
        source_id=source.id,
        relpath=source.relpath,
        channels=tuple(
            ReadPlanChannel(
                label=label,
                filed=filed[label],
                channel_type=(facts or {}).get("type", CHANNEL_TYPE_GENERAL_DYNAMIC),
            )
            for label, facts in source.channels.items()
        ),
    )


def plan_result_set_read(project: Any, folder: str, ref: Any) -> Optional[ReadPlanItem]:
    """
    What reading the Result set ``ref`` of ``project`` reads: its file under
    the Project folder ``folder`` and every channel the project records for
    each of its measurements; None when the project has none of them. Of any
    kind -- Load Result Sets plans the ones the graph takes, the Agent's
    evaluate any kind too. Whether the file is there is not looked at.
    """
    sources = sources_for_result_sets(project, [ref.id])
    if not sources:
        return None
    return ReadPlanItem(
        result_set_id=ref.id,
        label=ref.label,
        file_path=os.path.join(folder, ref.file),
        sources=tuple(_read_plan_source(source) for source in sources),
    )


def resolve_result_set_files(project: Any, project_path: str | None, ref_ids: Iterable[str]) -> Dict[str, str]:
    """Where the file of each Result set of ``ref_ids`` the project knows sits
    (ref id -> path under the Project folder); a set it does not know is left
    out. Whether the file is there is not looked at."""
    folder = project_folder(project_path) if project_path else ""
    wanted = set(ref_ids)
    return {ref.id: os.path.join(folder, ref.file) for ref in project.result_sets if ref.id in wanted}


def plan_result_set_load(
    project: Any,
    project_path: str | None,
    ref_ids: Iterable[str],
    already_loaded: Iterable[str],
    curve_limit: int,
    analysis_kind: Optional[str] = None,
) -> ResultSetLoadPlan:
    """Plan loading new, readable result sets of the kinds a graph of
    ``analysis_kind`` takes (``resolve_result_set_kinds``); None plans every
    kind, for a graph that holds whatever it is given (the Agent's export).

    No cache contents are read.  The estimate is the number of matching
    channels multiplied by the expected curves per channel (e.g. order
    count for order cuts), plus one Shown spectrogram when spectrograms
    are planned -- the others are references, never in memory together.
    """
    loaded = set(already_loaded or ())
    new_ids = [ref_id for ref_id in ref_ids if ref_id not in loaded]
    if not new_ids:
        return ResultSetLoadPlan()
    refs = [result_set for result_set in project.result_sets if result_set.id in new_ids]

    messages: List[str] = []
    taken = KINDS.keys() if analysis_kind is None else resolve_result_set_kinds(analysis_kind)
    comparable = [ref for ref in refs if ref.kind in taken]
    skipped_kinds = {ref.kind for ref in refs if ref.kind not in taken}
    if skipped_kinds:
        graph = (f"a {resolve_analysis_kind(analysis_kind).display_name} graph" if analysis_kind
                 else "this graph")
        messages.append(
            f"WARNING: Load Result Sets -- {graph} does not take these results; "
            f"skipping kind(s): {', '.join(sorted(skipped_kinds))}."
        )

    folder = project_folder(project_path) if project_path else ""
    missing = find_missing_result_set_files(
        resolve_result_set_files(project, project_path, [ref.id for ref in comparable]).values())

    read_plan: List[ReadPlanItem] = []
    planned_refs: List[Any] = []
    estimate = 0
    for ref in comparable:
        item = plan_result_set_read(project, folder, ref)
        if item is None:
            continue
        if item.file_path in missing:
            messages.append(
                f"WARNING: Load Result Sets skipped '{ref.label}' -- "
                "its result-cache file is missing on disk."
            )
            continue

        channel_count = sum(len(source.channels) for source in item.sources)
        estimate += channel_count * _resolve_curves_per_channel(ref)
        read_plan.append(item)
        planned_refs.append(ref)

    if any(is_map_kind(item_ref.kind) for item_ref in planned_refs):
        estimate += 1
    if not read_plan:
        messages.append("SYSTEM: Load Result Sets -- nothing to read.")

    return ResultSetLoadPlan(
        read_plan=tuple(read_plan),
        estimated_curves=estimate,
        over_limit=bool(read_plan) and estimate > curve_limit,
        messages=tuple(messages),
    )
