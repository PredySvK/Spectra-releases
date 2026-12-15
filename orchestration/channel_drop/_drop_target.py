"""The seam of a channel drop: what the GUI lends one drop run (Qt-free)."""

from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Protocol

from selection.parameter_sets import ParameterSet

from orchestration.channel_drop._routing import DropFacts


@dataclass(frozen=True)
class DropInputs:
    """What a drop reads about its tab besides the ribbon config, taken on
    the GUI thread -- one shape for every Analysis kind; a field the kind
    does not use stays at its default.

    ``config_from_trace`` is the "new curve takes the trace's settings"
    choice and ``first_*`` the compute spec and display settings of the
    first curve in the graph, None and "" while it holds none
    (``resolve_drop_config``, ADR §1.324). ``with_overall_level`` is the
    ribbon's Overall Level switch of an order cut.

    ``tracking_scratch`` is the workspace's cross-job TrackingPlan bag
    (``FileTracking``), None for a fresh one.

    ``held`` are the descriptors of the spectrograms the user dropped or
    opened the graph on (``GraphContent.spectrograms``, #1063) and
    ``held_tacho_blocks`` the tachos the user dropped onto them, as they
    were read, by ``(drop_key of the channel, tacho channel index)``: a
    recompute of the channel against that tacho reads it no more.
    ``shown`` is the descriptor of the Shown spectrogram when it is one of
    ``held`` -- the channel a tacho dropped on its own rides on -- else None.
    """

    config_from_trace: bool = False
    first_compute_spec: Mapping[str, Any] | None = None
    first_spectrum_format: str = ""
    first_amplitude_mode: str = ""
    with_overall_level: bool = False
    tracking_scratch: Any = None
    held: tuple[Mapping[str, Any], ...] = ()
    held_tacho_blocks: Mapping[tuple, Any] = field(default_factory=dict)
    shown: Mapping[str, Any] | None = None


class DropTarget(Protocol):
    """What ``run_channel_drop`` needs from the place a drop lands.

    The GUI implements it over one dock; a test implements it with a fake.
    Everything the run reads about the dock or the shell is a method here,
    so nothing in the run probes attributes it cannot see. The ``draw_*``
    methods only draw; what is logged around a draw and what is kept is the
    run's.
    """

    facts: DropFacts

    def log(self, message: str) -> None: ...

    def run_lookup(self, file_path: str) -> Any:
        """The pooled run of ``file_path``, or the ``DeadLink`` saying the pool
        does not hold it (``DataPool.run_lookup``): what every dropped channel
        is resolved against."""

    def run_task(self, worker: Callable, *args, on_success: Callable, on_error: Callable,
                 on_cancelled: Callable, channels: frozenset, **run_kwargs) -> None:
        """Run ``worker(*args)`` as a curve task of the dock computing
        ``channels`` (``DockTasks.run_channels``): the callbacks get, after the payload
        or the message, which of those channels a newer task computes too;
        ``on_cancelled()`` is called when the user cancelled the task."""

    def held_channels(self) -> frozenset:
        """The channels (``drop_key``) the tab holds now -- not when the drop
        was planned (``facts``)."""

    def note_failure(self) -> None:
        """A task of this drop landed, but a channel of it failed: the dock's
        next settled report says something failed (``DockTasks.note_failure``).
        Called from the task's success callback."""

    def open_imported_channels(self, channels: Iterable[Any]) -> None:
        """Open the pooled ``DroppedChannel``s of Imported results this dock
        does not show in a tab of their own."""

    def ribbon_config(self, analysis_kind: str) -> Any:
        """The ribbon's config of ``analysis_kind`` -- the settings its
        Analysis mode names in the register (``AnalysisMode.settings_name``)
        --, None for a kind without settings of its own."""

    def drop_inputs(self) -> DropInputs:
        """What the drop reads about the tab besides the ribbon config."""

    def restored_config(self, recipe: Mapping[str, Any]) -> Any:
        """The ``live_compute.RestoreConfig`` restored channels saved with
        ``recipe`` compute with: the recipe laid over ``ribbon_config`` of this
        dock's kind -- never the "new curve takes the trace's settings"
        choice."""

    def drop_restore(self, resolved: Any) -> Any:
        """What one drop task of restored channels hands its worker
        (``live_compute.DropRestore``): where their Tab cache files are and
        ``resolved`` (None without a recipe), said once per channel that is
        computed after all."""

    def cache_finder(self) -> Callable | None:
        """The worker-thread result-set lookup (`ProjectSession.cache_finder`),
        None when the cache is switched off."""

    def parameter_sets(self) -> list[ParameterSet]:
        """The dock's Parameter Sets, its result sets still queued included:
        the channels re-dropped after a Refresh or a reopen arrive before their
        dock's sets land (#427)."""

    def drawing(self) -> AbstractContextManager:
        """Everything drawn inside lands on the dock as one draw (#440)."""

    def replacing(self, descriptor: dict) -> AbstractContextManager:
        """Everything drawn inside is a newer compute of the channel of
        ``descriptor``, which the graph held: it replaces that channel's
        curves in place (``GraphContent.replacing_channel``, #1058). It yields
        whether the graph still holds the channel; one the user removed
        meanwhile is not drawn (#1068)."""
        ...

    def placing(self, descriptor: dict) -> AbstractContextManager:
        """Everything drawn inside is a reopened tab's channel ``descriptor``:
        it lands at the saved place and in the saved pens the descriptor
        carries (``PLACE_KEY``, ``PENS_KEY``; ``GraphContent.placing``, #1062)."""
        ...

    def draw_time_curve(self, descriptor: dict, block) -> None: ...

    def draw_spectrum_curve(self, descriptor: dict, block) -> None: ...

    def draw_order_curves(self, descriptor: dict, channel_name: str, blocks) -> None:
        """The order cuts of one channel -- and its Overall Level and Residual,
        which carry no order number -- each as a curve."""

    def draw_overall_level_curve(self, block) -> None: ...

    def plot_model(self) -> Any:
        """The dock's ``PlotModel`` as drawn so far, None while it holds no curve."""

    def keep(self, descriptor: dict, result) -> None:
        """Keep the drawn ``result`` of ``descriptor`` in the dock's Tab cache
       ."""

    def draw_spectrogram(self, descriptor: dict, block, tacho_block, *, only_if_held: bool,
                         location=None) -> bool:
        """The spectrogram ``block`` of the channel ``descriptor`` names lands on
        the dock (``GraphContent.land_spectrogram``), with ``tacho_block`` --
        the tacho it was tracked against -- held when the user dropped it;
        False when it did not land: ``only_if_held`` and the channel is no
        longer held. A spectrogram found in a result set is a ``BlockHeader``
        and ``location`` where its values are read (#1198)."""

    def refresh_tab_label(self) -> None: ...
