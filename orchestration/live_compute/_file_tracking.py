"""Each source file's own tacho block and TrackingPlan bag inside one worker call."""

import dataclasses
from typing import Callable, Mapping, Optional

from orchestration.live_compute._live_result import LiveResult, run_live_compute
from orchestration.tacho_interpolation import is_tacho_interpolation_line
from signal_processing.result_blocks import TrackingScratch


class FileTracking:
    """
    The per-file tracking context one batch worker carries across its channels.

    A dropped or overlaid batch routinely spans several files. Tracking file B's
    vibration against file A's speed profile is silently wrong rather than an
    error (compute_order_cuts only checks sample count, which files from one
    test campaign share), so the tacho is read once PER FILE and never lent to
    another. The TrackingPlan bag is per file for the same reason: its channels
    build one TrackingPlan between them (#99), and another file builds its own.

    Lives for one worker call only, so it keeps every file it met -- unlike
    the cross-job bag a live view keeps, which holds only the latest.
    `held_tachos` (file path -> tacho block) are the tachos the tab already
    read: a file among them is not read for one again. `shared_scratch` is
    that cross-job bag: the first file the call meets computes with it, so a
    Refresh of a tab on one file reuses the TrackingPlan of its last compute.
    """

    def __init__(self, held_tachos: Optional[Mapping] = None,
                 shared_scratch: Optional[TrackingScratch] = None):
        self._tacho_by_path: dict = dict(held_tachos or {})
        self._tracking_by_path: dict = {}
        self._shared_scratch = shared_scratch
        self._said: set = set()

    def run(self, request, finder: Optional[Callable] = None):
        """
        `run_live_compute` for one channel of this batch: its file's tacho, once
        read, is handed to the next channel of that file, and every channel of
        a file computes with that file's TrackingScratch. A hit reads nothing,
        so the tacho is read by the first miss of a file, not up front.
        """
        file_path = request.run_index.file_path
        tacho_block = self._tacho_by_path.get(file_path)
        if tacho_block is not None and request.tacho_block is None:
            request = dataclasses.replace(request, tacho_block=tacho_block)
        tracking = self._tracking_by_path.get(file_path)
        if tracking is None:
            first = not self._tracking_by_path and self._shared_scratch is not None
            tracking = self._shared_scratch if first else TrackingScratch()
            self._tracking_by_path[file_path] = tracking
        result = run_live_compute(request, finder, tracking)
        if isinstance(result, LiveResult):
            result = self._say_tacho_interpolation_once(result)
        if isinstance(result, LiveResult) and result.tacho_block is not None:
            self._tacho_by_path[file_path] = result.tacho_block
        return result

    def _say_tacho_interpolation_once(self, result):
        """Keeps a Tacho interpolation line once per file and rate; the channels after the first repeat it."""
        kept = tuple(
            line for line in result.notices
            if not (is_tacho_interpolation_line(line) and line in self._said)
        )
        self._said.update(line for line in kept if is_tacho_interpolation_line(line))
        return dataclasses.replace(result, notices=kept)
