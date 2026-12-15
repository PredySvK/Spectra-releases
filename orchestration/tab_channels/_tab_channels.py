"""`TabChannels`: what one graph or spectrogram tab holds of its channels."""

from contextlib import AbstractContextManager, nullcontext
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from core.channel_drop import PENS_KEY, PLACE_KEY, SHOWN_KEY, TACHO_KEY
from core.item_location import TabCacheFile
from io_modules.item_location import read_spectrogram
from orchestration.channel_drop import DropFacts, DropInputs, drop_key, read_plotted_keys
from selection.channel_identity import ChannelKey
from session.open_tabs import GraphRecipe
from view_models.analysis_kinds import ANALYSIS_SPECTROGRAM
from view_models.plot import (
    GraphContent,
    Spectrogram,
    MovedRuns,
    resolve_curve_channel_key,
    resolve_saved_pens,
)
from view_models.trace_filter import resolve_set_curve_same_as


class TabChannels:
    """
    The one owner of what a tab holds of its channels: its `GraphContent` --
    curves and spectrograms alike (dock §1.378). It holds no tacho of a
    file: each compute reads its file's tacho again (channel-drop §1.403).

    `GraphTabChannels` is its one implementation (`build_tab_channels`). The
    Tab cache names of the tab stay with `TabCacheFiles`.
    """

    # ---- the channels --------------------------------------------------
    @property
    def is_empty(self) -> bool:
        raise NotImplementedError

    def user_channel_drop_descriptors(self) -> List[Dict[str, Any]]:
        """The channels the user dropped or opened the tab on, as drop
        descriptors: what a Refresh drops again."""
        raise NotImplementedError

    def channel_records(self):
        """Every channel the tab holds, in legend order, as the capture for a
        Save reads it (`build_channel_trace_specs`)."""
        raise NotImplementedError

    # ---- a moved file --------------------------------------------------
    def apply_moved_runs(self, moved: MovedRuns) -> None:
        """
        Files that moved (`IntegrateResult.moved_runs`): every channel of such
        a file names the run where it sits now; nothing is recomputed (ADR
        project §1.346).
        """
        if not moved:
            return
        self._apply_moved_runs(moved)

    def _apply_moved_runs(self, moved: MovedRuns) -> None:
        raise NotImplementedError

    # ---- a channel drop ------------------------------------------------
    def drop_facts(self, analysis_kind: str) -> DropFacts:
        """What a drop onto the tab routes by (`run_channel_drop`)."""
        raise NotImplementedError

    def drop_inputs(self, *, config_from_trace: bool, with_overall_level: bool,
                    tracking_scratch: Any) -> DropInputs:
        """What a drop reads of the tab, with the ribbon's
        "new curve takes the trace's settings" and Overall Level choices and
        the workspace's tracking scratch."""
        raise NotImplementedError

    def drawing(self) -> AbstractContextManager:
        """Everything drawn inside lands as one draw (#440)."""
        return nullcontext()

    def replacing(self, descriptor: Mapping[str, Any]) -> AbstractContextManager:
        """Everything drawn inside is a newer compute of the channel of
        `descriptor`; it yields whether the tab still holds the channel."""
        raise NotImplementedError

    def placing(self, descriptor: Mapping[str, Any]) -> AbstractContextManager:
        """Everything drawn inside is a reopened tab's channel, at its saved
        place and in its saved pens."""
        return nullcontext()

    def kept_channel(self, channel_key: ChannelKey) -> Tuple[List[Any], Optional[Mapping[str, Any]]]:
        """The blocks the tab holds of the channel and the Curve recipe they
        were computed with -- what its Tab cache file keeps."""
        raise NotImplementedError


class GraphTabChannels(TabChannels):
    """A graph tab: its channels are the curves and spectrograms of its
    `GraphContent`, which also holds its result sets (`GraphContent.result_sets`)."""

    def __init__(self, content: GraphContent, graph_recipe: Optional[GraphRecipe] = None) -> None:
        self._content = content
        # The tab's Graph recipe: a moved file moves its channels too (dock §1.413).
        self._graph_recipe = graph_recipe
        # The Shown spectrogram whose values are being read, if any.
        self._reading: Optional[Spectrogram] = None

    @property
    def content(self) -> GraphContent:
        return self._content

    @property
    def is_empty(self) -> bool:
        return self._content.is_empty

    def user_channel_drop_descriptors(self) -> List[Dict[str, Any]]:
        return self._content.user_channel_drop_descriptors()

    def channel_records(self):
        return self._content.channel_records()

    def _apply_moved_runs(self, moved: MovedRuns) -> None:
        self._content.apply_moved_runs(moved)
        if self._graph_recipe is not None:
            self._graph_recipe.apply_moved_files(moved)

    def drop_facts(self, analysis_kind: str) -> DropFacts:
        content = self._content
        if analysis_kind == ANALYSIS_SPECTROGRAM:
            return DropFacts(is_graph=False, is_spec=True, analysis_kind=analysis_kind,
                             is_result_content_dock=False, held_channels=content.user_channel_keys())
        return DropFacts(
            True, False, analysis_kind,
            # A graph holding h5 result-set curves is served by
            # its own lane of the run: a new channel fits what it shows.
            content.result_sets.holds_any,
            plotted_keys=frozenset(read_plotted_keys(content.descriptors(), self._traces())),
            held_channels=content.user_channel_keys(),
        )

    def drop_inputs(self, *, config_from_trace: bool, with_overall_level: bool,
                    tracking_scratch: Any) -> DropInputs:
        traces = self._traces()
        first = traces[0] if traces else None
        # The spectrograms the user dropped and the tachos the user dropped
        # onto them, by (drop_key, tacho channel index) (#1063).
        spectrograms = [held for held in self._content.spectrograms if not held.is_set_only]
        shown = self._content.shown_spectrogram
        return DropInputs(
            config_from_trace=config_from_trace,
            first_compute_spec=first.compute_spec if first is not None else None,
            first_spectrum_format=first.spectrum_format if first is not None else "",
            first_amplitude_mode=first.amplitude_mode if first is not None else "",
            with_overall_level=with_overall_level,
            tracking_scratch=tracking_scratch,
            held=tuple(dict(held.descriptor) for held in spectrograms),
            held_tacho_blocks={
                (held.key, int(held.descriptor[TACHO_KEY]["channel_index"])): held.tacho_block
                for held in spectrograms if held.tacho_block is not None},
            shown=dict(shown.descriptor) if shown is not None and not shown.is_set_only else None,
        )

    def drawing(self) -> AbstractContextManager:
        return self._content.coalesce_changes()

    def replacing(self, descriptor: Mapping[str, Any]) -> AbstractContextManager:
        return self._content.replacing_channel(drop_key(descriptor))

    def placing(self, descriptor: Mapping[str, Any]) -> AbstractContextManager:
        return self._content.placing(descriptor[PLACE_KEY], resolve_saved_pens(descriptor.get(PENS_KEY)),
                                     descriptor.get(SHOWN_KEY))

    def kept_channel(self, channel_key: ChannelKey) -> Tuple[List[Any], Optional[Mapping[str, Any]]]:
        # The curves of the channel the user dropped or opened the tab on, an
        # Adopted curve too.
        curves = [trace for trace in self._traces()
                  if not trace.is_set_only and resolve_curve_channel_key(trace) == channel_key]
        if curves:
            return [curve.block for curve in curves], curves[0].compute_spec
        held = next((held for held in self._content.spectrograms
                     if not held.is_set_only and held.key == channel_key), None)
        return ([held.block], held.compute_spec) if held is not None else ([], None)

    def locate_kept(self, blocks: Sequence[Any], path: str) -> None:
        """The Tab cache file at `path` keeping `blocks` (`kept_channel`) is
        written: a spectrogram computed live among them is read from it
        again (results §1.379 b.3), stamped with its block's measurement.
        Curves keep their values."""
        for block in blocks:
            self._content.locate_spectrogram(block, TabCacheFile(path, source=block.source))

    def run_shown_spectrogram_read(self, run_read: Callable, redrop: Callable[[List[Dict[str, Any]]], Any],
                                   log: Callable[[str], None]) -> None:
        """
        The Shown spectrogram holds no values (results §1.379 b.1): they are
        read from its location -- `run_read(read_spectrogram, location, on_success=,
        on_error=, on_cancelled=)` runs the read in the background -- and land
        while it is still the one shown. A read already under way for it is not
        started again; one the user cancelled is, the next time it is asked for. A read that fails or finds nothing computes a channel of the
        user's again (`redrop([descriptor])`, a recompute of a held channel);
        one only a result set holds is logged.
        """
        shown = self._content.shown_spectrogram
        if shown is None or shown.holds_values or shown is self._reading or shown.location is None:
            return
        self._reading = shown

        def landed(block) -> None:
            self._read_done(shown)
            self._content.land_spectrogram_values(shown, block)

        def failed(message: str) -> None:
            self._read_done(shown)
            if self._content.shown_spectrogram is not shown:
                return
            if shown.is_set_only:
                log(f"WARNING: spectrogram {shown.channel_name} could not be read ({message}).")
                return
            log(f"SYSTEM: spectrogram {shown.channel_name} could not be read ({message}); computing it again.")
            redrop([dict(shown.descriptor)])

        run_read(read_spectrogram, shown.location, on_success=landed, on_error=failed,
                 on_cancelled=lambda: self._read_done(shown))

    def _read_done(self, spectrogram: Spectrogram) -> None:
        if self._reading is spectrogram:
            self._reading = None

    def merge_landed_curve(self, landed, sources_by_path: Callable[[], Dict[str, Any]]) -> None:
        """A curve that just landed merges into the curve a result set on the
        tab already holds of it, if one does (#923). `sources_by_path()` --
        the project's sources by path -- is asked only when the tab holds a set."""
        content = self._content
        if not content.result_sets.holds_any:
            return
        content.merge_into_held_set(landed, resolve_set_curve_same_as(
            landed, list(self._traces()), sources_by_path()))

    def _traces(self) -> Sequence[Any]:
        model = self._content.model
        return model.traces if model is not None else []


def build_tab_channels(content: GraphContent, graph_recipe: Optional[GraphRecipe] = None) -> GraphTabChannels:
    """The `TabChannels` of a tab holding `content` -- its curves and
    spectrograms alike -- and deciding `graph_recipe`."""
    return GraphTabChannels(content, graph_recipe)
