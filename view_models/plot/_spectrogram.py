"""
A Spectrogram, the second shape of Graph item beside the Curve (CONTEXT.md
"Graph item", dock §1.378 b.2), and the rule which one of a graph's
spectrograms is its Shown spectrogram (b.5, b.6).

A spectrogram holds its block with values only while it is shown, or while
nothing else can give the values back -- a live compute whose Tab cache file
has not landed (results §1.379 b.1, b.3). Otherwise it holds the block's
header and the Item location the values are read from again. Its identity
fields carry the names a ``Trace`` carries, so the Trace filter, adoption and
Evaluation read either shape through ``identity_for_item``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Union

from core.channel_drop import TACHO_KEY
from core.data_block import BlockHeader, NVHDataBlock, build_block_header
from core.item_location import ItemLocation, MeasurementChannel
from core.legend_config import LegendConfig
from core.units import UnitPreferences, convert_signal_to_global_unit
from io_modules.item_location import ResultSetItem
from selection.channel_identity import ChannelKey, build_channel_key

from ._legend_settings import base_display_unit, build_legend_text
from ._moved_run import MovedRuns, build_moved_address, build_moved_block, resolve_moved_run
from ._plot_model_builder import build_compute_spec

# A spectrogram's block: with values, or only its header (results §1.379).
SpectrogramBlock = Union[NVHDataBlock, BlockHeader]


@dataclass(frozen=True, eq=False)
class Spectrogram:
    """One spectrogram a graph holds; two are the same one only when they are
    one object -- a graph tells its items apart by identity, as it does curves.

    ``block`` is the canonical block with values, or only its header;
    ``location`` is where its values are read again (None for a live compute
    whose Tab cache file has not landed). ``descriptor`` is the channel
    address the user dropped it as (``build_channel_address``, a dropped tacho
    under ``TACHO_KEY``), empty for a spectrogram only a result set holds;
    ``tacho_block`` the dropped tacho as read. ``result_set_id`` and
    ``adopted`` mean what they mean on a ``Trace`` (§1.241); ``source_path``
    is, for one a result set holds, its measurement's path where it sits now
    -- the block keeps the origin it was stored with (#1193)."""

    block: SpectrogramBlock
    location: Optional[ItemLocation] = None
    descriptor: Mapping[str, Any] = field(default_factory=dict)
    tacho_block: Any = None
    result_set_id: str = ""
    adopted: bool = False
    source_path: str = ""
    # The Curve recipe its block was computed with, as a Trace
    # carries it; read off the block, which with or without values says the same.
    compute_spec: Optional[Dict[str, Any]] = field(init=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "compute_spec", build_compute_spec(self.block))

    # -- the fields identity_for_item reads, under a Trace's names

    @property
    def channel_name(self) -> str:
        return str(self.descriptor.get("channel_name") or self.block.source.channel_name)

    @property
    def channel_type(self) -> str:
        return self.block.channel_type

    @property
    def file_name(self) -> str:
        return str(self.descriptor.get("file_name") or self.block.source.file_name)

    @property
    def x_quantity(self) -> str:
        return self.block.axes[0].quantity if self.block.axes else ""

    @property
    def meta_ref(self) -> Dict[str, Any]:
        """Its measurement and channel index: the dropped channel's address, or
        for one only a set holds its measurement under ``source_path`` (where it
        sits now, else its block's source) -- ``file_path`` says a channel is
        plotted (§1.98)."""
        if self.descriptor:
            return {key: value for key, value in self.descriptor.items() if key != TACHO_KEY}
        source = self.block.source
        meta: Dict[str, Any] = {}
        source_path = self.source_path or source.file_path
        if source_path:
            meta["source_path"] = source_path
        if source.channel_index >= 0:
            meta["channel_index"] = source.channel_index
        return meta

    # -- what it is

    @property
    def holds_values(self) -> bool:
        return isinstance(self.block, NVHDataBlock)

    @property
    def is_set_only(self) -> bool:
        """Whether only a result set holds it: no channel of the user's."""
        return bool(self.result_set_id) and not self.adopted

    @property
    def key(self) -> ChannelKey:
        """The channel it was dropped as (``build_channel_key``)."""
        return build_channel_key(self.descriptor.get("file_path", ""), self.descriptor.get("channel_index", 0))


def build_stored_spectrogram(item: ResultSetItem) -> Spectrogram:
    """The spectrogram a Result set read gave (``read_result_set_items``),
    as its set holds it on a graph: a reference to its shard, until it is
    shown (results §1.379 b.4)."""
    return Spectrogram(item.block, item.location, result_set_id=item.result_set_id,
                       source_path=item.source_path or "")


def build_spectrogram_legend(spectrogram: Spectrogram, prefs: UnitPreferences, legend_config: LegendConfig,
                             curve_metadata: Optional[Mapping[str, Any]] = None) -> str:
    """The Curve name of ``spectrogram``: the one legend rule a curve is named
    by (``build_legend_text``), so the spectrogram list, the title and Legend
    Settings read it as a curve's (dock §1.378 b.8). Its Unit part is the
    physical unit its values are shown in under ``prefs`` -- read off the
    header, so a spectrogram held as a reference is named without its values."""
    block = spectrogram.block
    _, unit = convert_signal_to_global_unit(None, base_display_unit(block.value_unit), block.channel_type, prefs)
    return build_legend_text(spectrogram.file_name, spectrogram.channel_name, unit, dict(spectrogram.meta_ref),
                             block, legend_config, curve_metadata)


def build_spectrogram_reference(spectrogram: Spectrogram) -> Spectrogram:
    """``spectrogram`` without its values when its location gives them back;
    as it is otherwise (results §1.379 b.3)."""
    if not spectrogram.holds_values or spectrogram.location is None:
        return spectrogram
    return replace(spectrogram, block=build_block_header(spectrogram.block))


def resolve_shown_spectrogram(spectrograms: Sequence[Spectrogram], shown: Optional[Spectrogram],
                              lets_through: Callable[[Spectrogram], bool]) -> Optional[Spectrogram]:
    """Which of ``spectrograms`` is shown: ``shown`` while it is held and the
    Trace filter lets it through, else the first one it lets through in
    content order, else none (dock §1.378 b.6). The user's earlier pick is
    not remembered, so widening the filter never brings it back by itself."""
    if shown is not None and any(held is shown for held in spectrograms) and lets_through(shown):
        return shown
    return next((held for held in spectrograms if lets_through(held)), None)


def build_moved_spectrogram(spectrogram: Spectrogram, moved: MovedRuns) -> Spectrogram:
    """``spectrogram`` naming the run its measurement moved to (S63-1): its
    channel, its block, the tacho the user dropped and the source its
    location's read stamps; itself when its file did not move."""
    run = resolve_moved_run(spectrogram.descriptor.get("file_path") or spectrogram.block.source.file_path, moved)
    if run is None:
        return spectrogram
    location = spectrogram.location
    block = build_moved_block(spectrogram.block, run)
    if location is not None and not isinstance(location, MeasurementChannel):
        location = replace(location, source=block.source)
    tacho = spectrogram.tacho_block
    return replace(
        spectrogram, block=block, location=location,
        descriptor=build_moved_address(spectrogram.descriptor, run) if spectrogram.descriptor else {},
        tacho_block=build_moved_block(tacho, run) if tacho is not None else None)
