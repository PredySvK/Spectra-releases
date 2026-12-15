"""Each source file's own tacho block and TrackingPlan bag inside one worker call."""

import collections
import dataclasses
from typing import Callable, Iterable, List, Optional, Sequence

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

    Lives for one worker call only. `file_paths` are the files of the channels
    the call will run, one entry per channel: a file's tacho and bag are let go
    once its last channel ran, so a batch holds them for the files it is on, not
    for every file it met (#1241) -- the call runs its channels file by file
    (`order_by_file`). The tacho is not handed on with the results either: the
    view holds no tacho of a file and its next compute reads it again
    (channel-drop §1.403). `shared_scratch` is the cross-job bag a live view keeps: the
    first file the call meets computes with it, so a Refresh of a tab on one
    file reuses the TrackingPlan of its last compute.
    """

    def __init__(self, file_paths: Iterable[str] = (),
                 shared_scratch: Optional[TrackingScratch] = None):
        self._channels_left = collections.Counter(file_paths)
        self._tacho_by_path: dict = {}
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
            tracking, self._shared_scratch = self._shared_scratch or TrackingScratch(), None
            self._tracking_by_path[file_path] = tracking
        result = run_live_compute(request, finder, tracking)
        if isinstance(result, LiveResult):
            if result.tacho_block is not None:
                self._tacho_by_path[file_path] = result.tacho_block
            result = dataclasses.replace(self._say_tacho_interpolation_once(result), tacho_block=None)
        self._let_go_when_done(file_path)
        return result

    def _let_go_when_done(self, file_path: str) -> None:
        """Drops the file's tacho and bag after the last of its channels."""
        if self._channels_left[file_path] <= 0:
            return
        self._channels_left[file_path] -= 1
        if self._channels_left[file_path] == 0:
            self._tacho_by_path.pop(file_path, None)
            self._tracking_by_path.pop(file_path, None)

    def _say_tacho_interpolation_once(self, result):
        """Keeps a Tacho interpolation line once per file and rate; the channels after the first repeat it."""
        kept = tuple(
            line for line in result.notices
            if not (is_tacho_interpolation_line(line) and line in self._said)
        )
        self._said.update(line for line in kept if is_tacho_interpolation_line(line))
        return dataclasses.replace(result, notices=kept)


def order_by_file(file_paths: Sequence[str]) -> List[int]:
    """
    The positions of `file_paths` file by file, in the order the files first
    appear and each file's channels in their own order: the order a batch runs
    its channels in, so `FileTracking` holds one file at a time even when the
    channels come channel by channel across files (a Refresh of a tab the user
    dropped one channel of every file onto, then another).
    """
    first = {}
    for position, path in enumerate(file_paths):
        first.setdefault(path, position)
    return sorted(range(len(file_paths)), key=lambda position: first[file_paths[position]])
