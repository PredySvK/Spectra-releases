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
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from core.evaluation import EvaluationConfig
from core.legend_config import LegendConfig
from core.models import ChannelMetadata, MeasurementRunIndex
from session.data_pool import DeadLink, build_source_lookup, find_channel_by_name, resolve_trace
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
    # `GraphCurves.loaded_result_set_ids`, captured so a dock's h5 content
    # survives a save/reopen the same way its dropped channels already do.
    # Just ids, not the curves themselves: same "recipe, not a cache" rule
    # this file's own docstring states for `traces`, and re-reading is the
    # one path `ResultContentHandler.load_into_dock` already has.
    loaded_result_set_ids: List[str] = field(default_factory=list)
    # This dock's evaluation configuration:
    # evaluation algorithm name, parameters, and whether to respect the trace filter.
    # Single values are not persisted; they are recomputed on demand.
    evaluation_config: EvaluationConfig = field(default_factory=EvaluationConfig)
    custom_label: Optional[str] = None
    # This graph's Legend Settings (plot §1.296): None -- no saved choice, a
    # spectrogram -- means the Default the app keeps for every new graph.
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
            evaluation_config=_as_evaluation_config(data.get("evaluation_config")),
            custom_label=data.get("custom_label"),
            legend_config=(LegendConfig.from_dict(data["legend_config"])
                           if isinstance(data.get("legend_config"), Mapping) else None),
            auto_refresh_quiet=data.get("auto_refresh_quiet") is True,
        )


@dataclass(frozen=True)
class RestoredChannel:
    """A saved channel of a tab resolved to its live pool entries, with its
    ``place`` in the legend (its index among the saved channels), the recipe
    it was saved with -- what its drop computes with --, its Tab cache file,
    which the drop reads first, its curves' pens and the tacho the
    user dropped onto it (``tacho_meta``, None for the file's own)."""

    run_index: MeasurementRunIndex
    channel_meta: ChannelMetadata
    place: int = 0
    compute_spec: Optional[Dict[str, Any]] = None
    tab_cache_file: Optional[str] = None
    pens: Optional[Tuple[Dict[str, Any], ...]] = None
    tacho_meta: Optional[ChannelMetadata] = None


@dataclass(frozen=True)
class RestoreTab:
    """One parsed tab recipe and the saved channels the Data Pool still holds."""

    spec: TabSpec
    evaluation_config: EvaluationConfig
    channels: Tuple[RestoredChannel, ...] = ()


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


def _resolve_channels(spec: TabSpec, source_lookup: Dict[str, Any], location: SourceLocation,
                      index: int, notices: List[str]) -> Tuple[RestoredChannel, ...]:
    """The saved channels of a tab the pool still holds; each one it does not
    is left out with a notice (#1062). A saved tacho the file no longer holds
    is dropped with a notice: the channel is tracked against the file's own."""
    channels: List[RestoredChannel] = []
    for place, trace in enumerate(spec.traces):
        path = location.path_for_entry(trace.source_id) or ""
        resolved = resolve_trace(path, trace.channel_name, source_lookup)
        if isinstance(resolved, DeadLink):
            notices.append(
                f"Channel '{trace.channel_name}' of open-tab record at index {index} "
                f"could not be restored ({resolved.reason}); the tab opens without it."
            )
            continue
        tacho_meta = None
        if trace.tacho_channel:
            tacho_meta = find_channel_by_name(resolved.run_index, trace.tacho_channel)
            if tacho_meta is None:
                notices.append(
                    f"Tacho '{trace.tacho_channel}' of channel '{trace.channel_name}' (open-tab record "
                    f"at index {index}) was not found; the channel is tracked against its file's own tacho.")
        channels.append(RestoredChannel(
            resolved.run_index, resolved.channel_meta, place, trace.compute_spec, trace.tab_cache_file,
            tuple(trace.pens) if trace.pens is not None else None, tacho_meta))
    return tuple(channels)


def build_restore_plan(raw_specs: Any, loaded_runs: List[Any], location: SourceLocation) -> RestorePlan:
    """Parse and resolve saved open-tab recipes without Qt or side effects.

    A channel's file is its ``SourceEntry`` id, which ``location`` turns into
    the file's path on this machine; an id the project does not know, or whose
    root is not found, is a file not loaded.

    Invalid records are skipped independently. A tab -- a spectrogram's too
    (#1063) -- keeps the channels the pool still holds, each one it does not
    left out with a notice; a tab left with no channel and no result set is
    not opened (#1062).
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
            channels = _resolve_channels(spec, source_lookup, location, index, notices)
            if not channels and not spec.loaded_result_set_ids:
                notices.append(f"Open-tab record at index {index} not opened: "
                               f"none of its channels could be restored.")
                continue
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
        tabs.append(RestoreTab(spec, evaluation_config, channels))

    return RestorePlan(tuple(tabs), tuple(notices))
