"""A curve of a file that moved, re-pointed at the run of where it sits now (S63-1).

``moved`` maps the canonical path a file left to the pool's run of the path it
went to (``IntegrateResult.moved_runs``). Only where the numbers came from
changes -- the file's path and name; the numbers, the channel and the recipe
stay, as a Tab cache read keeps its numbers.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping, Optional

from core.models import MeasurementRunIndex
from io_modules.measurement_files import canonical_path

from ._plot_model import Trace

MovedRuns = Mapping[str, MeasurementRunIndex]


def resolve_moved_run(file_path: Any, moved: MovedRuns) -> Optional[MeasurementRunIndex]:
    """The run a file at ``file_path`` moved to; None when it did not move."""
    return moved.get(canonical_path(str(file_path))) if file_path else None


def build_moved_address(address: Mapping[str, Any], run: MeasurementRunIndex) -> dict:
    """A drop descriptor or curve meta naming ``run``'s file instead."""
    return {**address, "file_path": run.file_path, "file_name": run.file_name}


def build_moved_block(block: Any, run: MeasurementRunIndex) -> Any:
    """``block`` with its ``SourceRef`` naming ``run``'s file; a block without one as it is."""
    source = getattr(block, "source", None)
    if source is None:
        return block
    return replace(block, source=replace(source, file_path=run.file_path, file_name=run.file_name))


def build_moved_trace(trace: Trace, moved: MovedRuns) -> Trace:
    """``trace`` naming the file it moved to, or ``trace`` itself when its file
    did not move. A result set's own curve names no file (``source_path``) and
    stays."""
    run = resolve_moved_run((trace.meta_ref or {}).get("file_path"), moved)
    if run is None:
        return trace
    return replace(trace, meta_ref=build_moved_address(trace.meta_ref, run), file_name=run.file_name,
                   block=build_moved_block(trace.block, run) if trace.block is not None else None)
