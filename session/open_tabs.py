# =====================================================================
# FILE: session/open_tabs.py
# =====================================================================
"""
The recipe for one open analytical dock and its session persistence data.

Deliberately not a serialised ``PlotModel``: ``Trace.y``/``y_raw`` are numpy
arrays computed from disk. ``TabSpec`` carries what a fresh drop already
carries -- which source and channel each curve came from, and the
``compute_spec`` it should be recomputed with -- plus the name of the curve's
Tab cache file, where the arrays themselves live. The recipe is
the fallback when that file is missing or unreadable.

Lives in ``session`` (R01: what is currently open and how it changes over time).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Set, Tuple, Union

from core.channel_drop import PENS_KEY, RECIPE_KEY, SHOWN_KEY, TAB_CACHE_KEY, TACHO_KEY
from core.evaluation import EvaluationConfig
from core.legend_config import LegendConfig
from core.models import ChannelMetadata, MeasurementRunIndex
from io_modules.measurement_files import canonical_path
from selection.channel_identity import ChannelKey, ChannelRecord, build_channel_key
from session.trace_resolution import DeadLink, build_source_lookup, find_channel_by_name, resolve_trace
from session.source_location import SourceLocation


@dataclass
class TraceSpec:
    """
    One channel of a tab: its identity + recipe -- enough for a channel drop to
    compute it again, not enough to draw it -- its Tab cache file and the pens
    of its curves. ``source_id`` is the file's ``SourceEntry`` id, never a
    path: a reopen finds the file through the project's ``SourceLocation``
    wherever its data root now sits, so moving the whole project folder or a
    Locate keeps the tab (S14-1).
    """

    source_id: str
    channel_name: str
    compute_spec: Optional[Dict[str, Any]] = None
    # The curve's Tab cache file, relative to the project's `cache/tabs/`
    #. None -- also a project saved before the Tab cache --
    # means no file: a restore computes the curve from `compute_spec`.
    tab_cache_file: Optional[str] = None
    # The pens of the channel's curves (`view_models.plot.build_pen_records`):
    # a reopened tab draws each curve in its colour (#1062). None -- also a
    # project saved before -- means the next free ones.
    pens: Optional[List[Dict[str, Any]]] = None
    # The tacho the user dropped onto a spectrogram's channel, by its name in
    # the channel's own file: a reopen tracks the channel against it again
    # (#1063). None -- also a project saved before -- means the file's own.
    tacho_channel: Optional[str] = None
    # The tab shows this channel's spectrogram, its Shown spectrogram: a
    # reopen shows it again (dock §1.380 b.2). False -- also a project saved
    # before #1200 -- for every other channel.
    shown: bool = False

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "source_id": self.source_id,
            "channel_name": self.channel_name,
            "compute_spec": self.compute_spec,
        }
        if self.tab_cache_file:
            data["tab_cache_file"] = self.tab_cache_file
        if self.pens is not None:
            data["pens"] = [dict(pen) for pen in self.pens]
        if self.tacho_channel:
            data["tacho_channel"] = self.tacho_channel
        if self.shown:
            data["shown"] = True
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TraceSpec":
        pens = data.get("pens")
        return cls(
            source_id=str(data.get("source_id", "")),
            channel_name=str(data.get("channel_name", "")),
            compute_spec=data.get("compute_spec"),
            tab_cache_file=(str(data["tab_cache_file"]) if data.get("tab_cache_file") else None),
            pens=[dict(pen) for pen in pens if isinstance(pen, Mapping)] if isinstance(pens, list) else None,
            tacho_channel=(str(data["tacho_channel"]) if data.get("tacho_channel") else None),
            shown=data.get("shown") is True,
        )


def _as_evaluation_config(value: Any) -> EvaluationConfig:
    """A tab's evaluation config from a saved dict or a live one; anything else is the default."""
    if isinstance(value, dict):
        return EvaluationConfig.from_dict(value)
    if isinstance(value, EvaluationConfig):
        return value
    return EvaluationConfig()


@dataclass
class TabSpec:
    """
    One open dock's recipe: a reopen turns it into an empty tab and drops its
    channels on it, the way a tab is opened (#1062, #1063).

    ``analysis_kind`` matches the dock's own ``analysis_kind`` ("time" |
    "spectrum" | "orders" | "overall_level" | "spectrogram"). ``traces`` are
    the tab's channels in legend order, a spectrogram's too (it holds them as
    a list with its Analysis kind's limit). No separate tacho ``TraceSpec``:
    a channel's tacho is found in its own file as the drop finds it; only one
    the user dropped onto a spectrogram's channel is saved, with that channel
    (``TraceSpec.tacho_channel``).
    """

    analysis_kind: str = "time"
    # The graph's channels in legend order, each resolved the same way on
    # reopen; a spectrogram's too.
    traces: List[TraceSpec] = field(default_factory=list)
    # The dock's own id, handed back to the rebuilt dock on reopen so a custom
    # Local filter card's `owner_dock_id` still names it (ARCHITECTURE_DECISIONS
    # §1.94, issue #65). None for a duplicate `build_restore_plan` refuses -- the dock then gets a
    # fresh id, and any card still naming the old one is pruned as orphaned.
    dock_id: Optional[str] = None
    # This dock's own Local-scope filter content, one entry per profile id
    # that has ever been checked against it (session.trace_filter.
    # FilterSelectionStore.export_local_selections_for_dock/import_local_selections_for_dock) --
    # keyed by profile id, not dock id: the recipe and its local filter travel
    # together on the same TabSpec, and a project saved before `dock_id`
    # persisted still carries its local filter this way
    # (the filter-mask plan T5). Global
    # selections and profile identities persist separately, under
    # gui.handlers.filter_routing.FILTER_STATE_KEY.
    filter_selections: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # Result-set ids read onto this dock via `gui.handlers.result_content.
    # ResultContentHandler.load_into_dock` --
    # `GraphResultSets.loaded_ids`, captured so a dock's h5 content
    # survives a save/reopen the same way its dropped channels already do.
    # Just ids, not the curves themselves: same "recipe, not a cache" rule
    # this file's own docstring states for `traces`, and re-reading is the
    # one path `ResultContentHandler.load_into_dock` already has.
    loaded_result_set_ids: List[str] = field(default_factory=list)
    # The Shown spectrogram when only one of those result sets holds it
    # (`GraphResultSets.shown_set_spectrogram`: the set, measurement and channel of its
    # shard); one the user dropped is saved on its channel (`TraceSpec.shown`).
    shown_set_spectrogram: Optional[Dict[str, Any]] = None
    # This dock's evaluation configuration:
    # evaluation algorithm name, parameters, and whether to respect the trace filter.
    # Single values are not persisted; they are recomputed on demand.
    evaluation_config: EvaluationConfig = field(default_factory=EvaluationConfig)
    custom_label: Optional[str] = None
    # This graph's Legend Settings (plot §1.296), a spectrogram graph's too
    # (#1200): None -- no saved choice -- means the Default the app keeps for
    # every new graph.
    legend_config: Optional[LegendConfig] = None
    # The user said "Don't show again" to Auto Refresh's slow-recompute
    # question on this graph (#1054); a new graph asks again.
    auto_refresh_quiet: bool = False

    def __post_init__(self) -> None:
        self.evaluation_config = _as_evaluation_config(self.evaluation_config)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "analysis_kind": self.analysis_kind,
            "traces": [t.to_dict() for t in self.traces],
            "dock_id": self.dock_id,
            "filter_selections": {k: dict(v) for k, v in self.filter_selections.items()},
            "loaded_result_set_ids": list(self.loaded_result_set_ids),
            "shown_set_spectrogram": (dict(self.shown_set_spectrogram)
                                      if self.shown_set_spectrogram is not None else None),
            "evaluation_config": self.evaluation_config.to_dict(),
            "custom_label": self.custom_label,
            "legend_config": self.legend_config.to_dict() if self.legend_config is not None else None,
            "auto_refresh_quiet": self.auto_refresh_quiet,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "TabSpec":
        return cls(
            analysis_kind=str(data.get("analysis_kind", "time")),
            traces=[TraceSpec.from_dict(t) for t in data.get("traces", [])],
            dock_id=str(data["dock_id"]) if data.get("dock_id") else None,
            filter_selections={k: dict(v) for k, v in data.get("filter_selections", {}).items()},
            loaded_result_set_ids=[str(rid) for rid in data.get("loaded_result_set_ids", [])],
            shown_set_spectrogram=(dict(data["shown_set_spectrogram"])
                                   if isinstance(data.get("shown_set_spectrogram"), Mapping) else None),
            evaluation_config=_as_evaluation_config(data.get("evaluation_config")),
            custom_label=data.get("custom_label"),
            legend_config=(LegendConfig.from_dict(data["legend_config"])
                           if isinstance(data.get("legend_config"), Mapping) else None),
            auto_refresh_quiet=data.get("auto_refresh_quiet") is True,
        )


@dataclass(frozen=True)
class SavedChannelKey:
    """The key of a Graph recipe's channel missing since reopen: it has no
    address yet -- no file path and channel index the Data Pool holds --, so
    it is told apart by its saved file (``SourceEntry`` id) and channel name.
    Never equal to a ``ChannelKey``: no landed curve and no Tab cache file is
    keyed by it."""

    source_id: str
    channel_name: str


# What tells a Graph recipe's channel from every other one (`RecipeChannel.key`).
RecipeChannelKey = Union[ChannelKey, SavedChannelKey]


@dataclass(frozen=True)
class RecipeChannel(ChannelRecord):
    """
    One channel of a Graph recipe, as the user decided it (dock §1.413): a
    ``ChannelRecord`` -- its address, the recipe it is computed with, its
    curves' pens, the tacho the user dropped onto it, whether it is the Shown
    spectrogram -- and its Tab cache file. Each detail is None (False for
    ``shown``) until known: a channel just dropped has none of them yet.
    Read by ``orchestration.open_tabs.build_channel_trace_specs`` as any
    ``ChannelRecord`` is.

    ``missing`` is why the channel cannot be shown now -- its file is not in
    the Data Pool, or its read or compute failed (dock §1.413 b.4); None
    while it lands or has landed. ``saved`` is the channel as the file saved
    it when the Data Pool held no such channel on reopen: it has no address
    yet (``file_path`` is where its file would sit, ``channel_index`` -1),
    is told apart by that saved identity and a Save writes it back as it
    came.
    """

    tab_cache_file: Optional[str] = None
    missing: Optional[str] = None
    saved: Optional[TraceSpec] = None

    @property
    def key(self) -> RecipeChannelKey:
        """What tells the channel from every other one of the recipe: its
        ``address``; a ``saved`` channel's ``SavedChannelKey``."""
        if self.saved is not None:
            return SavedChannelKey(self.saved.source_id, self.saved.channel_name)
        return self.address


def build_unresolved_recipe_channel(trace: TraceSpec, file_path: str, reason: str) -> RecipeChannel:
    """The Graph recipe's channel for a saved ``trace`` the Data Pool holds no
    channel for on reopen (``file_path`` is where its file would sit, "" when
    unknown): missing for ``reason``, written back as it was saved."""
    return RecipeChannel(file_path=file_path, channel_index=-1, channel_name=trace.channel_name,
                         compute_spec=trace.compute_spec,
                         pens=[dict(pen) for pen in trace.pens] if trace.pens is not None else None,
                         shown=trace.shown, tab_cache_file=trace.tab_cache_file, missing=reason, saved=trace)


def build_recipe_channel(descriptor: Mapping[str, Any]) -> RecipeChannel:
    """The Graph recipe's channel a drop ``descriptor`` names, with what it
    carries of a saved channel (recipe, pens, tacho, Shown, Tab cache file)."""
    pens = descriptor.get(PENS_KEY)
    tacho = descriptor.get(TACHO_KEY)
    return RecipeChannel(
        file_path=str(descriptor["file_path"]),
        channel_index=int(descriptor["channel_index"]),
        channel_name=str(descriptor.get("channel_name", "")),
        compute_spec=descriptor.get(RECIPE_KEY) or None,
        pens=[dict(pen) for pen in pens] if pens is not None else None,
        tacho=dict(tacho) if tacho else None,
        shown=descriptor.get(SHOWN_KEY) is True,
        tab_cache_file=(str(descriptor[TAB_CACHE_KEY]) if descriptor.get(TAB_CACHE_KEY) else None),
    )


class GraphRecipe:
    """
    What one open tab holds as the user decided it: its channels in legend
    order and its result sets (dock §1.413). It changes the moment the user
    decides -- a drop accepted, a set checked or unchecked --, not when a
    curve lands; a Save writes it and nothing else (``build_tab_spec``). A
    reopened tab is a tab whose Graph recipe came from the file.

    What landed only fills in the details of a channel it already holds --
    the recipe it was computed with, its pens, whether it is shown -- and the
    legend order of the channels that landed (``apply_landed``); it never adds
    one. A channel of a new drop whose compute failed or was cancelled
    before it ever landed leaves it (``discard_channels``, dock §1.413 b.5),
    and so does a newly checked result set whose read failed
    (``settle_result_sets``). One the tab held before -- it came from the
    file, or had landed -- stays, missing, until the user removes it or its
    file comes back (dock §1.413 b.4): what is missing is the recipe minus
    what landed or still lands (``missing_channels``, ``missing_result_sets``).

    Each decision -- every method but ``apply_landed`` -- tells the watchers
    (``watch_changes``) once it is made, so what the tab shows as missing
    follows it (#1295).
    """

    def __init__(self) -> None:
        self._watchers: List[Callable[[], None]] = []
        self._channels: List[RecipeChannel] = []
        self._result_set_ids: List[str] = []
        # Sets checked on the tab that have not landed yet: one whose read
        # fails leaves again, it was never on the tab.
        self._fresh_sets: Set[str] = set()
        # Sets a settle found neither loaded nor being read: missing. One not
        # read yet (a reopened tab reads its sets after its channels) is not.
        self._unread_sets: Set[str] = set()

    def watch_changes(self, watcher: Callable[[], None]) -> None:
        """``watcher`` is called after every decision the recipe takes in --
        not after a landing, which changes no decision."""
        self._watchers.append(watcher)

    def _changed(self) -> None:
        for watcher in list(self._watchers):
            watcher()

    @property
    def is_empty(self) -> bool:
        """Whether the tab holds neither a channel nor a result set."""
        return not self._channels and not self._result_set_ids

    # ---- channels --------------------------------------------------------
    @property
    def channels(self) -> Tuple[RecipeChannel, ...]:
        """The channels in legend order."""
        return tuple(self._channels)

    def channel_records(self) -> List[RecipeChannel]:
        """The channels in legend order, as a Save writes them."""
        return list(self._channels)

    def holds_channel(self, key: RecipeChannelKey) -> bool:
        """Whether the channel ``key`` is one the tab holds."""
        return any(channel.key == key for channel in self._channels)

    def holds(self, channel: RecipeChannel) -> bool:
        """Whether the tab holds ``channel`` -- by its key, or as the channel
        missing since reopen that names the same file and channel."""
        return self.holds_channel(channel.key) or self._saved_as(channel) is not None

    def _saved_as(self, channel: RecipeChannel) -> Optional[RecipeChannelKey]:
        if not channel.file_path or channel.saved is not None:
            return None
        path = canonical_path(channel.file_path)
        for held in self._channels:
            if (held.saved is not None and held.file_path and held.channel_name == channel.channel_name
                    and canonical_path(held.file_path) == path):
                return held.key
        return None

    def add_channels(self, channels: Iterable[RecipeChannel]) -> None:
        """Channels the user decided the tab holds, after those it holds; one
        it already holds stays as it is. One it holds as missing since reopen
        (`holds`) is this channel now, at its place."""
        for channel in channels:
            if self.holds_channel(channel.key):
                continue
            saved_key = self._saved_as(channel)
            if saved_key is not None:
                self._replace(saved_key, channel)
            else:
                self._channels.append(channel)
        self._changed()

    def discard_channels(self, keys: Iterable[RecipeChannelKey]) -> None:
        """The channels ``keys`` leave the tab."""
        gone = set(keys)
        self._channels = [channel for channel in self._channels if channel.key not in gone]
        self._changed()

    def mark_missing(self, keys: Iterable[RecipeChannelKey], reason: str) -> None:
        """The channels ``keys`` cannot be shown now, for ``reason``."""
        gone = set(keys)
        self._channels = [dataclasses.replace(channel, missing=reason) if channel.key in gone else channel
                          for channel in self._channels]
        self._changed()

    def missing_channels(self, accounted: Iterable[RecipeChannelKey]) -> List[RecipeChannel]:
        """The channels, in legend order, that have neither landed nor are being
        computed (``accounted``): what the tab shows as missing."""
        accounted = set(accounted)
        return [channel for channel in self._channels if channel.key not in accounted]

    def replace_channel(self, key: RecipeChannelKey, channel: RecipeChannel) -> None:
        """The channel ``key`` is ``channel`` now, at its place: a saved channel
        found again in the Data Pool, or one whose file came back."""
        self._replace(key, channel)
        self._changed()

    def _replace(self, key: RecipeChannelKey, channel: RecipeChannel) -> None:
        self._channels = [channel if held.key == key else held for held in self._channels]

    def apply_moved_files(self, moved: Mapping[str, Any]) -> None:
        """Files that moved (``IntegrateResult.moved_runs``: the canonical path
        a file left -> the run where it sits now): each channel of such a file
        names the file where it sits now."""
        def _moved_to(channel: RecipeChannel) -> RecipeChannel:
            run = moved.get(canonical_path(channel.file_path)) if channel.file_path else None
            return channel if run is None else dataclasses.replace(channel, file_path=str(run.file_path))
        self._channels = [_moved_to(channel) for channel in self._channels]
        self._changed()

    def apply_landed(self, records: Iterable[Any]) -> None:
        """What the tab holds now (``GraphContent.channel_records``, legend
        order): each channel of the recipe among ``records`` takes its
        landed details, and the landed ones take their legend order among the
        places they hold. A landed channel's Tab cache file is named by
        ``TabCacheFiles`` from then on (its landing kept it there), so the
        name it was saved with leaves the recipe: a write that failed must
        not save it again. A record of a channel the recipe does not hold is
        not added."""
        landed = {}
        for record in records:
            key = build_channel_key(record.file_path, record.channel_index)
            if self.holds_channel(key) and key not in landed:
                landed[key] = record
        if not landed:
            return
        by_key = {channel.key: channel for channel in self._channels}
        in_order = iter([dataclasses.replace(
            by_key[key], channel_name=record.channel_name, compute_spec=record.compute_spec,
            pens=list(record.pens) if record.pens is not None else None,
            tacho=dict(record.tacho) if record.tacho else None, shown=bool(record.shown),
            tab_cache_file=None, missing=None, saved=None,
        ) for key, record in landed.items()])
        self._channels = [next(in_order) if channel.key in landed else channel
                          for channel in self._channels]

    # ---- result sets -----------------------------------------------------
    @property
    def result_set_ids(self) -> Tuple[str, ...]:
        """The result sets the tab holds, in the order they were checked."""
        return tuple(self._result_set_ids)

    def add_result_sets(self, ids: Iterable[str], *, fresh: bool = True) -> None:
        """The result sets ``ids`` were checked on the tab; ``fresh=False`` for
        sets it held before (a reopened tab's from the file)."""
        for ref_id in ids:
            if ref_id not in self._result_set_ids:
                self._result_set_ids.append(ref_id)
                if fresh:
                    self._fresh_sets.add(ref_id)
        self._changed()

    def remove_result_sets(self, ids: Iterable[str]) -> None:
        """The result sets ``ids`` were unchecked on the tab."""
        gone = set(ids)
        self._result_set_ids = [ref_id for ref_id in self._result_set_ids if ref_id not in gone]
        self._unread_sets -= gone
        self._fresh_sets -= gone
        self._changed()

    def take_result_sets(self, ids: Iterable[str]) -> Callable[[], None]:
        """The result sets ``ids`` leave the tab as `remove_result_sets` takes
        them; returns what puts the tab's sets back exactly as they were, for
        a decision refused after it was made (a deletion the project refuses)."""
        kept = (list(self._result_set_ids), set(self._fresh_sets), set(self._unread_sets))

        def _put_back() -> None:
            self._result_set_ids, self._fresh_sets, self._unread_sets = (
                list(kept[0]), set(kept[1]), set(kept[2]))
            self._changed()

        self.remove_result_sets(ids)
        return _put_back

    def settle_result_sets(self, loaded: Iterable[str], pending: Iterable[str]) -> None:
        """The tab settled with the result sets ``loaded`` and ``pending`` (being
        read or waiting to be): a newly checked set among the rest failed to
        read and leaves; one the tab held before stays, missing (dock §1.413
        b.4). A loaded set is the tab's own from now on."""
        loaded, pending = set(loaded), set(pending)
        failed = self._fresh_sets - loaded - pending
        self._result_set_ids = [ref_id for ref_id in self._result_set_ids if ref_id not in failed]
        self._fresh_sets &= pending
        self._unread_sets = {ref_id for ref_id in self._result_set_ids
                             if ref_id not in loaded and ref_id not in pending}
        self._changed()

    def missing_result_sets(self, accounted: Iterable[str]) -> List[str]:
        """The result sets the last settle found neither loaded nor being read,
        and that are not now (``accounted``): what the tab shows as missing. A
        set still waiting for its first read is not."""
        accounted = set(accounted)
        return [ref_id for ref_id in self._result_set_ids
                if ref_id in self._unread_sets and ref_id not in accounted]


@dataclass(frozen=True)
class RestoredChannel:
    """A saved channel of a tab resolved to its live pool entries, with its
    ``place`` in the legend (its index among the saved channels), the recipe
    it was saved with -- what its drop computes with --, its Tab cache file,
    which the drop reads first, its curves' pens and the tacho the
    user dropped onto it (``tacho_meta``, None for the file's own). ``shown``
    says whether the tab was saved showing its spectrogram (dock §1.380 b.2);
    None when the tab was saved before that was recorded -- no channel of it
    says so."""

    run_index: MeasurementRunIndex
    channel_meta: ChannelMetadata
    place: int = 0
    compute_spec: Optional[Dict[str, Any]] = None
    tab_cache_file: Optional[str] = None
    pens: Optional[Tuple[Dict[str, Any], ...]] = None
    tacho_meta: Optional[ChannelMetadata] = None
    shown: Optional[bool] = None


@dataclass(frozen=True)
class UnresolvedChannel:
    """A saved channel of a tab the Data Pool holds no channel for: its
    ``place`` in the legend, the saved ``trace``, where its file would sit
    (``file_path``, "" when unknown) and why it is missing."""

    place: int
    trace: TraceSpec
    file_path: str
    reason: str


@dataclass(frozen=True)
class RestoreTab:
    """One parsed tab recipe, the saved channels the Data Pool still holds and
    those it does not (``unresolved``): they stay on the tab, missing (dock
    §1.413 b.4)."""

    spec: TabSpec
    evaluation_config: EvaluationConfig
    channels: Tuple[RestoredChannel, ...] = ()
    unresolved: Tuple[UnresolvedChannel, ...] = ()


@dataclass(frozen=True)
class RestorePlan:
    """Pure restore result: valid tab recipes plus non-fatal notices."""

    tabs: Tuple[RestoreTab, ...] = ()
    notices: Tuple[str, ...] = ()


def _default_evaluation() -> EvaluationConfig:
    return EvaluationConfig()


def _evaluation_config_for(raw: Mapping[str, Any], spec: TabSpec) -> Tuple[EvaluationConfig, Optional[str]]:
    """Return a safe EvaluationConfig and a notice for malformed saved data.

    `spec.evaluation_config` is already normalised by `TabSpec`; `raw` is read
    only to tell a missing value from a corrupt one for the notice.
    """
    raw_eval = raw.get("evaluation_config")
    if raw_eval is None:
        return _default_evaluation(), None
    if not isinstance(raw_eval, (dict, EvaluationConfig)):
        return _default_evaluation(), "Corrupted evaluation settings in tab state, resetting to default."

    cfg = spec.evaluation_config
    from signal_processing.evaluation.registry import EVALUATIONS

    if cfg.evaluation_name not in EVALUATIONS:
        # Kept, not replaced by Max: saving must not drop it unnoticed; the
        # Evaluation card says this version cannot run it (§1.259 point 3).
        return cfg, (
            f"Unknown evaluation type '{cfg.evaluation_name}' in tab state; "
            "the Evaluation card cannot run it in this version."
        )

    return cfg, None


# Why a saved channel the Data Pool does not hold is missing, as its legend row says.
DEAD_LINK_REASONS = {
    "file_not_loaded": "file not in the Data Pool",
    "channel_not_found": "channel not found in its file",
    "file_unreadable": "file could not be read",
}


def resolve_saved_channel(trace: TraceSpec, place: int, source_lookup: Mapping[str, Any],
                          location: SourceLocation, shown: Optional[bool]) -> Union[RestoredChannel, DeadLink]:
    """The saved channel ``trace`` resolved against the Data Pool now
    (``source_lookup``), at ``place``: its file found through ``location``,
    its channel and its tacho by name; a ``DeadLink`` -- its ``source_id``
    the file's path, "" when unknown -- when the pool holds no such channel.
    A saved tacho the file no longer holds is None: the channel is tracked
    against the file's own. ``shown`` as `RestoredChannel` reads it. The one
    resolution of a saved channel, on reopen and when its file comes back
    (dock §1.413 b.4)."""
    path = location.path_for_entry(trace.source_id) or ""
    resolved = resolve_trace(path, trace.channel_name, source_lookup)
    if isinstance(resolved, DeadLink):
        return resolved
    tacho_meta = (find_channel_by_name(resolved.run_index, trace.tacho_channel)
                  if trace.tacho_channel else None)
    return RestoredChannel(
        resolved.run_index, resolved.channel_meta, place, trace.compute_spec, trace.tab_cache_file,
        tuple(trace.pens) if trace.pens is not None else None, tacho_meta, shown)


def _resolve_channels(spec: TabSpec, source_lookup: Dict[str, Any], location: SourceLocation,
                      index: int, notices: List[str],
                      unresolved: List[UnresolvedChannel]) -> Tuple[RestoredChannel, ...]:
    """The saved channels of a tab the pool still holds; each one it does not
    goes to ``unresolved`` with a notice -- it stays on the tab, missing (dock
    §1.413 b.4). A saved tacho the file no longer holds is dropped with a
    notice: the channel is tracked against the file's own."""
    channels: List[RestoredChannel] = []
    # A tab saved showing a spectrogram says so of each channel, the unresolved one too.
    saved_shown = any(trace.shown for trace in spec.traces)
    for place, trace in enumerate(spec.traces):
        resolved = resolve_saved_channel(trace, place, source_lookup, location,
                                         trace.shown if saved_shown else None)
        if isinstance(resolved, DeadLink):
            notices.append(
                f"Channel '{trace.channel_name}' of open-tab record at index {index} "
                f"could not be restored ({resolved.reason}); it stays on the tab as missing."
            )
            unresolved.append(UnresolvedChannel(
                place, trace, resolved.source_id, DEAD_LINK_REASONS.get(resolved.reason, resolved.reason)))
            continue
        if trace.tacho_channel and resolved.tacho_meta is None:
            notices.append(
                f"Tacho '{trace.tacho_channel}' of channel '{trace.channel_name}' (open-tab record "
                f"at index {index}) was not found; the channel is tracked against its file's own tacho.")
        channels.append(resolved)
    return tuple(channels)


def build_restore_plan(raw_specs: Any, loaded_runs: List[Any], location: SourceLocation) -> RestorePlan:
    """Parse and resolve saved open-tab recipes without Qt or side effects.

    A channel's file is its ``SourceEntry`` id, which ``location`` turns into
    the file's path on this machine; an id the project does not know, or whose
    root is not found, is a file not loaded.

    Invalid records are skipped independently. A tab -- a spectrogram's too
    (#1063) -- resolves the channels the pool still holds; each one it does
    not stays on it as missing, with a notice (dock §1.413 b.4), so a tab
    none of whose channels resolves is opened all the same.
    A ``dock_id`` an earlier record already claimed is cleared, so two
    rebuilt docks never share one id.
    """
    source_lookup = build_source_lookup(loaded_runs)
    tabs: List[RestoreTab] = []
    notices: List[str] = []
    claimed_dock_ids: Set[str] = set()

    for index, raw in enumerate(raw_specs or ()):
        if not isinstance(raw, Mapping):
            notices.append(f"Ignoring corrupted open-tab record at index {index}.")
            continue
        try:
            spec = TabSpec.from_dict(raw)
            if not spec.traces and not spec.loaded_result_set_ids:
                notices.append(f"Ignoring open-tab record at index {index} without a trace.")
                continue
            evaluation_config, notice = _evaluation_config_for(raw, spec)
            unresolved: List[UnresolvedChannel] = []
            channels = _resolve_channels(spec, source_lookup, location, index, notices, unresolved)
        except (AttributeError, TypeError, ValueError, KeyError) as exc:
            notices.append(f"Ignoring corrupted open-tab record at index {index}: {exc}")
            continue
        if notice is not None:
            notices.append(notice)
        if spec.dock_id is not None:
            if spec.dock_id in claimed_dock_ids:
                spec = dataclasses.replace(spec, dock_id=None)
            else:
                claimed_dock_ids.add(spec.dock_id)
        tabs.append(RestoreTab(spec, evaluation_config, channels, tuple(unresolved)))

    return RestorePlan(tuple(tabs), tuple(notices))
