"""`TabCacheFiles`: the Tab cache file of every channel of an open tab -- its name and its write."""

import dataclasses
from typing import Any, Callable, Dict, Iterable, Mapping, Optional, Sequence, Tuple

from core.channel_drop import TAB_CACHE_KEY
from io_modules.tab_cache import build_tab_cache_name, write_tab_cache_file
from orchestration.tab_cache._held_writes import HeldTabCacheWrite, HeldTabCacheWrites
from orchestration.tab_cache._tab_cache_plan import (
    TabCacheWrite,
    plan_tab_cache_write,
    resolve_tab_cache_read_path,
)
from selection.channel_identity import build_channel_key
from session.tab_cache import build_referenced_tab_cache_names
from view_models.plot import MovedRuns, resolve_moved_run


@dataclasses.dataclass(frozen=True)
class TabCacheCurve:
    """
    "This channel of this tab": the tab's `dock_id` plus the channel's
    `channel_key` (`build_channel_key` of its file and channel index). One key
    for a channel's Tab cache file name and for its held write.
    """
    dock_id: str
    channel_key: Tuple[str, int]


class TabCacheFiles:
    """
    The one home of the Tab cache lifecycle of the open tabs' curves.

    Names: a name is stored the moment its write starts (so a Save made
    meanwhile already names it), kept when a curve is shown from its file,
    and taken by the capture of the open tabs for a Save.

    Writes: with a project folder a curve's file is planned and written on a
    dock task at once; an Untitled project has no folder, so the write is
    held (a newer result of the same curve replaces it) until the first
    Save, which writes only the curves the saved project names. A failed
    write forgets the name unless a newer write replaced it, marks the
    project as changed when the saved project names the file, and logs a
    warning. Closing a tab drops its names and held writes.

    Ports: `start_write(dock_id, fn, *args, on_success, on_error)` runs `fn`
    as a dock task of purpose Tab cache (`on_success` None: no result
    wanted); `writes_in_flight()` counts those not landed yet; `project_path()` is None while Untitled; `saved_open_tabs()` is the
    saved project's open tabs (None without a session);
    `mark_view_changed()`; `log(text)`; `is_open(dock_id)` tells a closed
    tab; `write_file(path, blocks, recipe)` is the file write itself.
    """

    def __init__(self, *, start_write: Callable, writes_in_flight: Callable[[], int],
                 project_path: Callable[[], Optional[str]],
                 saved_open_tabs: Callable[[], Optional[Iterable[dict]]],
                 mark_view_changed: Callable[[], None], log: Callable[[str], None],
                 is_open: Callable[[str], bool],
                 write_file: Callable = write_tab_cache_file):
        self._names: Dict[TabCacheCurve, str] = {}
        self._held = HeldTabCacheWrites()
        self._start_write = start_write
        self._writes_in_flight = writes_in_flight
        self._project_path = project_path
        self._saved_open_tabs = saved_open_tabs
        self._mark_view_changed = mark_view_changed
        self._log = log
        self._is_open = is_open
        self._write_file = write_file

    def name(self, curve: TabCacheCurve) -> Optional[str]:
        """The name of `curve`'s Tab cache file; None when it has none."""
        return self._names.get(curve)

    def store(self, curve: TabCacheCurve, name: Optional[str]) -> None:
        """`curve` names `name` from now on, replacing an older name; None forgets it."""
        if name:
            self._names[curve] = name
        else:
            self._names.pop(curve, None)

    def forget(self, curve: TabCacheCurve, name: str) -> None:
        """`curve` stops naming `name` -- a file that was not written -- unless
        a newer name has replaced it meanwhile."""
        if self._names.get(curve) == name:
            del self._names[curve]

    def keep(self, curve: TabCacheCurve, *, channel_name: str, blocks, recipe: Optional[dict],
             from_tab_cache: bool = False, saved_name: Optional[str] = None,
             on_located: Optional[Callable[[str], None]] = None) -> None:
        """
        `curve` landed a result. Shown from its Tab cache file, it keeps
        `saved_name` and writes nothing; otherwise the result is written (or
        held while Untitled) and its name is stored at once. `saved_name` is
        also the name a restored curve saved but whose file could not be
        read: the write takes it over. `on_located(path)` is told the file
        the result can be read from again once it is there -- at once when
        shown from it, when the write landed otherwise; never when it fails.
        """
        if from_tab_cache:
            self.store(curve, saved_name)
            path = resolve_tab_cache_read_path(self._project_path(), saved_name)
            if on_located is not None and path is not None:
                on_located(path)
            return
        write = plan_tab_cache_write(
            self._project_path(), curve.dock_id, channel_name, saved_name=saved_name)
        # An Untitled project names the file in the shape a written one has,
        # so the first Save already names it.
        name = write.name if write is not None else build_tab_cache_name(curve.dock_id, channel_name)
        held = HeldTabCacheWrite(
            dock_id=curve.dock_id, name=name, channel_name=channel_name, blocks=tuple(blocks),
            recipe=recipe, on_failed=lambda failed: self.forget(curve, failed), on_written=on_located)
        self.store(curve, name)
        if write is None:
            self._held.hold(curve, held)
        else:
            self._start(write, held)

    def write_held(self) -> None:
        """After a Save: what the project held while it was Untitled goes to
        disk now -- only the curves the saved project names, and not those of
        a tab that was closed."""
        project_path = self._project_path()
        if not project_path or not len(self._held):
            return
        names = build_referenced_tab_cache_names(self._saved_open_tabs() or ())
        for held in self._held.take(names):
            if not self._is_open(held.dock_id):
                continue
            write = plan_tab_cache_write(
                project_path, held.dock_id, held.channel_name, saved_name=held.name)
            if write is not None:
                self._start(write, held)

    def has_writes_in_flight(self) -> bool:
        """Whether a Tab cache write has not landed yet."""
        return bool(self._writes_in_flight())

    def keep_channel(self, dock_id: str, descriptor: Mapping[str, Any], blocks: Sequence[Any],
                     recipe: Optional[Mapping[str, Any]], result,
                     on_located: Optional[Callable[[str], None]] = None) -> None:
        """
        A channel dropped on the tab and computed from its measurement -- a
        result-set hit of curves too, so the tab outlives that set -- goes into
        the Tab cache; a restored one shown from its file keeps that file's name (ADR
        §1.178). `blocks` are what the tab holds of that channel now it landed
        and `recipe` the Curve recipe they were computed with (the first
        curve's); a channel has one file, so
        a later drop that only added orders writes all of them, or reopening
        would lose the earlier ones. A curve from a loaded result
        set never comes here and keeps being read from its set. Like every new
        result it is a new file -- a recompute never overwrites the one a
        saved project names (#730) -- but for a reopened tab's channel whose
        file could not be read, which takes the saved name over
        (`plan_tab_cache_write`). `on_located` is as in `keep`.

        A spectrogram found in a result set lands without its values (its
        `result.location`) and writes nothing: the set gives them back, and a
        later drop finds it there again; once the set is gone the Shown read
        fails and the channel is computed anew (#1198).
        """
        curve = TabCacheCurve(dock_id, build_channel_key(descriptor["file_path"], descriptor["channel_index"]))
        if result.location is not None:
            self.store(curve, None)
            return
        self.keep(
            curve,
            channel_name=descriptor.get("channel_name", ""),
            blocks=[block for block in blocks if block is not None] or result.blocks,
            recipe=recipe,
            from_tab_cache=result.from_tab_cache,
            saved_name=descriptor.get(TAB_CACHE_KEY),
            on_located=on_located)

    def apply_moved_runs(self, moved: MovedRuns) -> None:
        """A channel of a file that moved keeps its Tab cache file under the
        path of the run it moved to -- the one its curves name now (S63-1);
        otherwise the next Save would find no file for it and drop it."""
        for curve in list(self._names):
            path, channel_index = curve.channel_key
            run = resolve_moved_run(path, moved)
            if run is not None:
                moved_curve = TabCacheCurve(curve.dock_id, build_channel_key(run.file_path, channel_index))
                self._names[moved_curve] = self._names.pop(curve)

    def dropped_channel_names(self, dock_id: str) -> Dict[Tuple[str, int], str]:
        """The Tab cache file names of the channels dropped on the tab, by channel key."""
        return {curve.channel_key: name for curve, name in self._names.items()
                if curve.dock_id == dock_id}

    def close_tab(self, dock_id: str) -> None:
        """Forgets every name and held write of a tab that was closed."""
        self._held.discard_dock(dock_id)
        for curve in [curve for curve in self._names if curve.dock_id == dock_id]:
            del self._names[curve]

    def _start(self, write: TabCacheWrite, held: HeldTabCacheWrite) -> None:
        self._start_write(
            held.dock_id, self._write_file, write.path, held.blocks, held.recipe,
            on_success=None if held.on_written is None else (lambda _result: held.on_written(write.path)),
            on_error=lambda message: self._write_failed(
                held.channel_name, write.name, message, held.on_failed))

    def _write_failed(self, channel_name: str, name: str, message: str,
                      on_failed: Callable[[str], None]) -> None:
        """The curve stops naming the file that was not written; when a Save
        already named it, the saved project is now behind and is marked so --
        the next Save drops the name instead of keeping a missing file."""
        on_failed(name)
        if name in build_referenced_tab_cache_names(self._saved_open_tabs() or ()):
            self._mark_view_changed()
        self._log(
            f"WARNING: tab cache for {channel_name} not written "
            f"({message}); the tab will be computed again when the project is reopened.")
