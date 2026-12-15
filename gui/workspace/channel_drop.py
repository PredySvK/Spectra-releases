# =====================================================================
# FILE: gui/workspace/channel_drop.py
# =====================================================================
"""
Stateless Service Action handling the routing of dropped channels onto workspace docks.
Strictly decoupled from direct Data I/O. Uses DTO configurations to decouple from UI.
Coordinates between the Presentation layer (Docks) and the Pipeline layer (DataAccessor, DSP Core).
All internal documentation strings and variable labels are standardly written in English.
"""

import functools

import numpy as np

from core.block_kinds import PARAM_ORDER
from selection.parameter_sets import build_parameter_sets
from view_models.analysis_kinds import (
    resolve_analysis_kind,
    resolve_analysis_mode_of_kind,
)
from orchestration import live_compute
from orchestration.live_compute import resolve_cache_finder, resolve_restore_config
from orchestration.channel_drop import DropOutcome, drop_key, run_channel_drop
from orchestration.trace_filter import build_identity_context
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
    target = _GraphDropTarget(dock_instance, app_context, workspace)
    return run_channel_drop(
        target, raw_descriptors, pending_drops=dock_instance.pending_drops,
        workers=live_compute, what=what, graph_recipe=dock_instance.graph_recipe)


class _GraphDropTarget:
    """One graph dock and the shell around it, as the `DropTarget` a drop run
    needs. What the tab holds and decides is its `TabChannels` (ADR plot
    §1.372); this only draws -- a drop lands curves, or on a spectrogram graph
    channels (#1063). Which of them is the drop run's, by the tab's Analysis kind."""

    def __init__(self, dock, app_context, workspace):
        self._dock = dock
        self._tab = dock.tab_channels
        self._context = app_context
        self._workspace = workspace
        self.facts = self._tab.drop_facts(dock.analysis_kind)

    def log(self, message):
        self._context.log(message)

    def run_task(self, worker, *args, on_success, on_error, on_cancelled, channels, **run_kwargs):
        self._workspace.dock_tasks.run_channels(
            self._dock.dock_id, worker, *args, channels=channels,
            on_success=on_success, on_error=on_error, on_cancelled=on_cancelled, **run_kwargs)

    def held_channels(self):
        """The channels the tab holds now (`DropTarget.held_channels`)."""
        return self._dock.content.user_channel_keys()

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
        """What a drop reads of the tab (`TabChannels.drop_inputs`), with the
        "new curve takes the trace's settings" and Overall Level choices."""
        context = self._context
        return self._tab.drop_inputs(
            config_from_trace=getattr(context, "new_curve_config_from_trace", False),
            with_overall_level=getattr(context, "order_tracking_overall_level", False),
            tracking_scratch=self._workspace.tracking_scratch)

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

    def drawing(self):
        return self._tab.drawing()

    def replacing(self, descriptor):
        return self._tab.replacing(descriptor)

    def placing(self, descriptor):
        return self._tab.placing(descriptor)

    def keep(self, descriptor, result):
        blocks, recipe = self._tab.kept_channel(drop_key(descriptor))
        # Once the file is there, a spectrogram among `blocks` is read from it again.
        self._workspace.tab_cache_files.keep_channel(
            self._dock.dock_id, descriptor, blocks, recipe, result,
            on_located=functools.partial(self._tab.locate_kept, blocks))

    def refresh_tab_label(self):
        update_dock_tab_label(self._dock)

    def parameter_sets(self):
        project = getattr(getattr(self._context, "project_session", None), "project", None)
        if project is None:
            return []
        return build_parameter_sets(project, self._dock.content.result_sets.loaded_or_pending_ids)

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
            x=block.primary_axis.values.astype(np.float64, copy=False),
            y=block.values.astype(np.float64, copy=False),
            source_meta=block.display_meta(),
            block=block,
            **labels,
        )
        self._tab.merge_landed_curve(landed, lambda: build_identity_context(
            getattr(self._context, "project_session", None)).sources_by_path)

    def plot_model(self):
        return self._dock.content.model

    def draw_spectrogram(self, descriptor, block, tacho_block, *, only_if_held, location=None):
        return self._dock.land_channel(descriptor, block, tacho_block, only_if_held=only_if_held,
                                       location=location)


def _source_label(descriptor):
    return f"[{descriptor['file_name']}] {descriptor['channel_name']}"
