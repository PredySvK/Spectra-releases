# =====================================================================
# FILE: gui/workspace/channel_drop.py
# =====================================================================
"""
Stateless Service Action handling the routing of dropped channels onto workspace docks.
Strictly decoupled from direct Data I/O. Uses DTO configurations to decouple from UI.
Coordinates between the Presentation layer (Docks) and the Pipeline layer (DataAccessor, DSP Core).
All internal documentation strings and variable labels are standardly written in English.
"""

from contextlib import nullcontext
import numpy as np

from core.block_kinds import PARAM_ORDER
from core.channel_drop import PENS_KEY, PLACE_KEY, TACHO_KEY
from selection.parameter_sets import build_parameter_sets
from view_models.analysis_kinds import (
    resolve_analysis_kind,
    resolve_analysis_mode_of_kind,
)
from orchestration import live_compute
from orchestration.live_compute import resolve_cache_finder, resolve_restore_config
from orchestration.channel_drop import (
    DropFacts,
    DropInputs,
    DropOutcome,
    drop_key,
    read_plotted_keys,
    run_channel_drop,
)
from orchestration.trace_filter import build_identity_context
from view_models.plot import resolve_curve_channel_key, resolve_saved_pens
from view_models.trace_filter import resolve_set_curve_same_as
from gui.handlers.dock_tab_label import update_dock_tab_label


def execute_channel_drop_processing(
    dock_instance, raw_descriptors: list, app_context, *,
    workspace, what=None,
) -> DropOutcome:
    """
    Main routing execution entry point triggered by UI dock drop signals.
    Returns what the drop accepted (`DropOutcome`): true once anything was,
    `added` when a channel the graph did not hold is among it.

    The order of the lanes, the claim-run-release skeleton, the landing of
    every result and the error policy live in
    `orchestration.channel_drop.run_channel_drop`; this wraps the dock in the
    `DropTarget` it runs against, which only draws.

    `workspace` is passed in rather than read off the window (#242): it is the
    Workspace whose `dock_tasks` every background path goes through. It is required, so a
    caller that forgot it fails at the call instead of with an AttributeError
    deep inside a dispatcher.
    """
    target = _build_drop_target(dock_instance, app_context, workspace)
    return run_channel_drop(
        target, raw_descriptors, pending_drops=dock_instance.pending_drops,
        workers=live_compute, what=what)


def _build_drop_target(dock, app_context, workspace):
    """The `DropTarget` of ``dock``: a graph's curves or a spectrogram's channels."""
    from gui.workspace.graph_dock import GraphDock

    if isinstance(dock, GraphDock):
        return _GraphDropTarget(dock, app_context, workspace)
    return _SpectrogramDropTarget(dock, app_context, workspace)


class _DockDropTarget:
    """One dock and the shell around it, as the `DropTarget` a drop run needs;
    what differs between a graph and a spectrogram is in their subclasses."""

    def __init__(self, dock, app_context, workspace):
        self._dock = dock
        self._context = app_context
        self._workspace = workspace
        self.facts = self._read_facts()

    def _read_facts(self) -> DropFacts:
        raise NotImplementedError

    def log(self, message):
        self._context.log(message)

    def run_task(self, worker, *args, on_success, on_error, on_cancelled, channels, **run_kwargs):
        self._workspace.dock_tasks.run_channels(
            self._dock.dock_id, worker, *args, channels=channels,
            on_success=on_success, on_error=on_error, on_cancelled=on_cancelled, **run_kwargs)

    def note_failure(self):
        self._workspace.dock_tasks.note_failure(self._dock.dock_id)

    def run_lookup(self, file_path):
        return self._context.pool.run_lookup(file_path)

    def open_imported_channels(self, channels):
        self._workspace.open_channels_tab([channel.row for channel in channels])

    def ribbon_config(self, analysis_kind):
        """The ribbon's config of ``analysis_kind``: the settings its Analysis
        mode names in the register; None for a kind without settings."""
        settings_name = resolve_analysis_mode_of_kind(analysis_kind).settings_name
        return getattr(self._context, settings_name) if settings_name else None

    def drop_inputs(self):
        """The tab's facts a drop reads: the first curve in the
        graph, if it has one, or the channels a spectrogram holds; the tachos
        the tab holds and the "new curve takes the trace's settings" and
        Overall Level choices."""
        context = self._context
        first = self._first_curve()
        held, held_tacho_blocks = self._held_channels()
        return DropInputs(
            config_from_trace=getattr(context, "new_curve_config_from_trace", False),
            first_compute_spec=first.compute_spec if first is not None else None,
            first_spectrum_format=first.spectrum_format if first is not None else "",
            first_amplitude_mode=first.amplitude_mode if first is not None else "",
            with_overall_level=getattr(context, "order_tracking_overall_level", False),
            held_tachos=dict(self._dock.held_tachos),
            tracking_scratch=self._workspace.tracking_scratch,
            held=held,
            held_tacho_blocks=held_tacho_blocks,
        )

    def _first_curve(self):
        return None

    def _held_channels(self):
        return (), {}

    def restored_config(self, recipe):
        """The config a restored channel computes with: its Curve recipe; the
        ribbon's config of the tab's kind fills in only the display fields and
        an order tab's order list."""
        return resolve_restore_config(recipe, self.ribbon_config(self.facts.analysis_kind))

    def drop_restore(self, resolved):
        project_path = getattr(getattr(self._context, "project_session", None), "path", None)
        return live_compute.DropRestore(
            project_path=project_path,
            subject=resolve_analysis_kind(self.facts.analysis_kind).display_name,
            resolved=resolved,
        )

    def cache_finder(self):
        """The worker-thread cache lookup, or None when the ribbon switched the cache off."""
        return resolve_cache_finder(getattr(self._context, "project_session", None),
                                    getattr(self._context, "use_result_cache_lookup", True))

    def hold_tacho(self, tacho_block):
        self._dock.held_tachos[tacho_block.source.file_path] = tacho_block

    def keep(self, descriptor, result):
        blocks, recipe = self._kept_channel(drop_key(descriptor))
        self._workspace.tab_cache_files.keep_channel(
            self._dock.dock_id, descriptor, blocks, recipe, result)

    def _kept_channel(self, channel_key):
        """The blocks the tab holds of that channel and the Curve recipe they
        were computed with, for its Tab cache file."""
        raise NotImplementedError

    def refresh_tab_label(self):
        update_dock_tab_label(self._dock)


class _GraphDropTarget(_DockDropTarget):
    """A graph dock: a drop lands curves."""

    def _read_facts(self):
        curves = self._dock.curves
        return DropFacts(
            True, False, self._dock.analysis_kind,
            # A graph holding h5 result-set curves is served by
            # its own lane of the run: a new channel fits what it shows.
            curves.holds_result_content,
            plotted_keys=frozenset(read_plotted_keys(
                curves.descriptors(), curves.model.traces if curves.model else [])),
            held_channels=curves.user_channel_keys(),
        )

    def _first_curve(self):
        model = self._dock.curves.model
        return model.traces[0] if model and model.traces else None

    def parameter_sets(self):
        project = getattr(getattr(self._context, "project_session", None), "project", None)
        if project is None:
            return []
        return build_parameter_sets(project, self._dock.curves.loaded_or_pending_result_set_ids)

    def drawing(self):
        return self._dock.curves.coalesce_changes()

    def replacing(self, descriptor):
        return self._dock.curves.replacing_channel(drop_key(descriptor))

    def placing(self, descriptor):
        return self._dock.curves.placing(descriptor[PLACE_KEY], resolve_saved_pens(descriptor.get(PENS_KEY)))

    def draw_time_curve(self, descriptor, block):
        self._add_curve(block, source_label=_source_label(descriptor),
                        incoming_unit=block.value_unit)

    def draw_spectrum_curve(self, descriptor, block):
        # The block carries its channel's identity, computed or from a cache.
        self._add_curve(block, source_label=_source_label(descriptor),
                        incoming_unit=block.value_unit)

    def draw_order_curves(self, descriptor, channel_name, blocks):
        for block in blocks:
            order = block.provenance.params.get(PARAM_ORDER)
            self._add_curve(block, source_label=f"Order {order} [{channel_name}]",
                            incoming_unit=block.value_unit)

    def draw_overall_level_curve(self, block):
        self._add_curve(block)

    def _add_curve(self, block, **labels):
        """One curve of ``block`` on the dock; ``labels`` are add_curve's own
        (an Overall Level curve is added without any, as it always was). A curve
        a result set already holds on the graph merges into it (#923)."""
        dock = self._dock
        landed = dock.add_curve(
            x=block.primary_axis.values.astype(np.float64),
            y=block.values.astype(np.float64),
            source_meta=block.display_meta(),
            block=block,
            **labels,
        )
        if not dock.curves.holds_result_content:
            return
        identities = build_identity_context(getattr(self._context, "project_session", None))
        dock.curves.merge_into_held_set(landed, resolve_set_curve_same_as(
            landed, dock.curves.model.traces, identities.sources_by_path))

    def plot_model(self):
        return self._dock.curves.model

    def _kept_channel(self, channel_key):
        # The curves of the channel the user dropped or opened the tab on, an
        # Adopted curve too.
        model = self._dock.curves.model
        curves = [trace for trace in (model.traces if model is not None else [])
                  if not trace.is_set_only and resolve_curve_channel_key(trace) == channel_key]
        return [curve.block for curve in curves], curves[0].compute_spec if curves else None


class _SpectrogramDropTarget(_DockDropTarget):
    """A spectrogram dock: a drop lands channels; it holds no curves to
    coalesce, replace or place (#1063)."""

    def _read_facts(self):
        return DropFacts(
            False, True, self._dock.analysis_kind, False,
            plotted_keys=frozenset(),
            held_channels=self._dock.spectrogram.user_channel_keys(),
        )

    def _held_channels(self):
        return _spectrogram_holds(self._dock.spectrogram)

    def drawing(self):
        return nullcontext()

    def replacing(self, descriptor):
        # It lands a recompute only while it holds the channel (``draw_spectrogram``).
        return nullcontext(True)

    def placing(self, descriptor):
        return nullcontext()

    def _kept_channel(self, channel_key):
        # A spectrogram's channels hold their block and recipe as a curve does (#1063).
        channels = [channel for channel in self._dock.spectrogram.channels if channel.key == channel_key]
        return [channel.block for channel in channels], channels[0].recipe if channels else None

    def draw_spectrogram(self, descriptor, block, tacho_block, *, only_if_held):
        return self._dock.land_channel(descriptor, block, tacho_block, only_if_held=only_if_held)


def _spectrogram_holds(spectrogram):
    """The descriptors of the channels ``spectrogram`` holds and the tachos the
    user dropped onto them, by ``(drop_key, tacho channel index)`` (#1063)."""
    held_tacho_blocks = {
        (channel.key, int(channel.descriptor[TACHO_KEY]["channel_index"])): channel.tacho_block
        for channel in spectrogram.channels if channel.tacho_block is not None}
    return tuple(spectrogram.user_channel_drop_descriptors()), held_tacho_blocks


def _source_label(descriptor):
    return f"[{descriptor['file_name']}] {descriptor['channel_name']}"
