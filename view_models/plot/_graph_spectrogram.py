"""
The one owner of the spectrogram a single graph holds -- ``GraphCurves``'
counterpart for a dock whose content is a 2D map rather than a curve list.

A ``GraphSpectrogram`` holds the channels the user dropped or opened it on, a
list with the limit of the Analysis kind (``capacity``, today 1), and keeps the
``SpectrogramModel`` a dock draws, built from the canonical block of its first
channel. It reads its channels the way ``GraphCurves`` does
(``user_channel_keys``, ``user_channel_drop_descriptors``, ``channel_records``),
so a Save, a Refresh and "what the graph holds" are one code for both kinds of
graph (#1063). Landing a channel, showing a block and rebuilding it in other
display settings all end in exactly one ``on_change`` call, so the dock draws
what changed and never builds the model itself.

Settings arrive as one ``DisplaySettings``, as in ``GraphCurves``; which
ribbon config they come from is ``resolve_display_settings``' question.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Tuple

from core.channel_drop import TACHO_KEY, build_channel_address
from selection.channel_identity import ChannelKey, build_channel_key

from ._channel_record import ChannelRecord
from ._display_settings import DisplaySettings
from ._graph_curves import _weak_listener
from ._moved_run import MovedRuns, build_moved_address, build_moved_block, resolve_moved_run
from ._plot_model import SpectrogramModel
from ._plot_model_builder import build_compute_spec, build_spectrogram_model


@dataclass(frozen=True)
class SpectrogramChannel:
    """One channel a spectrogram holds: the ``descriptor`` it is dropped again
    with (``build_channel_address``: its address and, when the user dropped a
    tacho onto it, ``TACHO_KEY``), the canonical ``block`` computed from it and
    the dropped tacho as read (``tacho_block``; None for the file's own, which
    the dock holds by file), so a recompute reads no tacho again."""

    descriptor: Dict[str, Any] = field(default_factory=dict)
    block: Any = None
    tacho_block: Any = None

    @property
    def key(self) -> ChannelKey:
        return build_channel_key(self.descriptor.get("file_path", ""), self.descriptor.get("channel_index", 0))

    @property
    def recipe(self) -> Optional[Dict[str, Any]]:
        """The Curve recipe the block was computed with."""
        return build_compute_spec(self.block) if self.block is not None else None


class GraphSpectrogram:
    """The channels one spectrogram holds, the image it shows, and every change to them."""

    def __init__(self, on_change: Optional[Callable[[SpectrogramModel], None]] = None, *,
                 capacity: Optional[int] = 1) -> None:
        self._on_change = _weak_listener(on_change)
        self._capacity = capacity
        self._channels: List[SpectrogramChannel] = []
        self._current: Optional[SpectrogramModel] = None

    # ------------------------------------------------------------------ reads

    @property
    def model(self) -> Optional[SpectrogramModel]:
        """The snapshot the dock draws; None until the first block lands."""
        return self._current

    @property
    def block(self) -> Optional[Any]:
        """The canonical block the current model is built from."""
        return self._current.block if self._current is not None else None

    @property
    def channels(self) -> Tuple[SpectrogramChannel, ...]:
        """The channels held, oldest first; the first is the one shown."""
        return tuple(self._channels)

    @property
    def is_empty(self) -> bool:
        return not self._channels

    def user_channel_keys(self) -> FrozenSet[ChannelKey]:
        """The ``build_channel_key`` of every channel held: what a drop of the
        same channel recomputes in place (#1058)."""
        return frozenset(channel.key for channel in self._channels)

    def user_channel_drop_descriptors(self) -> List[Dict[str, Any]]:
        """The descriptor every channel held is dropped again with, its tacho included."""
        return [dict(channel.descriptor) for channel in self._channels]

    def channel_records(self) -> List[ChannelRecord]:
        """Every channel held as a Save writes it, in order."""
        return [ChannelRecord(
            file_path=str(channel.descriptor.get("file_path", "")),
            channel_index=int(channel.descriptor.get("channel_index", 0)),
            channel_name=str(channel.descriptor.get("channel_name", "")),
            compute_spec=channel.recipe,
            tacho=dict(channel.descriptor[TACHO_KEY]) if channel.descriptor.get(TACHO_KEY) else None,
        ) for channel in self._channels]

    # ----------------------------------------------------------------- writes

    def land_channel(self, descriptor: Dict[str, Any], block: Any,
                     settings: DisplaySettings = DisplaySettings(), *,
                     tacho_block: Any = None, only_if_held: bool = False) -> bool:
        """The computed ``block`` of the channel ``descriptor`` names; True when it landed.

        A channel held already is replaced in its place; a new one joins at the
        end and the oldest go once the spectrogram holds more than its
        ``capacity`` -- at the limit of 1 a new channel replaces the one shown.
        ``only_if_held`` is a compute of a channel held when it started (a
        recompute): one the spectrogram no longer holds does not come back.
        ``tacho_block`` is kept only with a tacho the user dropped (``TACHO_KEY``).
        A block the image cannot show (an uneven rpm axis) raises before
        anything changed.
        """
        address = build_channel_address(descriptor)
        channel = SpectrogramChannel(address, block, tacho_block if address.get(TACHO_KEY) else None)
        channels = list(self._channels)
        held = next((index for index, held in enumerate(channels) if held.key == channel.key), None)
        if held is not None:
            channels[held] = channel
        elif only_if_held:
            return False
        else:
            channels.append(channel)
            if self._capacity is not None:
                del channels[:-self._capacity]
        model = _build_model(channels[0].block, settings)
        self._channels = channels
        self._replace(model)
        return True

    def show_block(self, block: Any, settings: DisplaySettings = DisplaySettings()) -> None:
        """Show ``block`` instead of whatever was shown, in ``settings`` (its
        spectrum format, amplitude, dB, colour scale and global units)."""
        self._replace(_build_model(block, settings))

    def rebuild_display(self, settings: DisplaySettings) -> None:
        """The shown block again in other display settings -- no STFT re-run."""
        if self.block is not None:
            self.show_block(self.block, settings)

    def apply_moved_runs(self, moved: MovedRuns) -> bool:
        """Every channel of a file that moved names the run it moved to, its
        block and dropped tacho too; the image stays. True when one changed."""
        channels = [_moved_channel(channel, moved) for channel in self._channels]
        if all(new is old for new, old in zip(channels, self._channels, strict=True)):
            return False
        self._channels = channels
        current = self._current
        source = getattr(current.block, "source", None) if current is not None else None
        run = resolve_moved_run(getattr(source, "file_path", ""), moved)
        if run is not None:
            self._replace(replace(current, block=build_moved_block(current.block, run)))
        return True

    def _replace(self, model: SpectrogramModel) -> None:
        self._current = model
        if self._on_change is not None:
            self._on_change(model)


def _moved_channel(channel: SpectrogramChannel, moved: MovedRuns) -> SpectrogramChannel:
    run = resolve_moved_run(channel.descriptor.get("file_path"), moved)
    if run is None:
        return channel
    tacho = channel.tacho_block
    return SpectrogramChannel(build_moved_address(channel.descriptor, run), build_moved_block(channel.block, run),
                              build_moved_block(tacho, run) if tacho is not None else None)


def _build_model(block: Any, settings: DisplaySettings) -> SpectrogramModel:
    return build_spectrogram_model(
        block,
        color_scale=settings.color_scale,
        spectrum_format=settings.spectrum_format,
        amplitude_mode=settings.spectrum_amplitude_mode,
        decibel_scale=settings.decibel_scale,
        prefs=settings.prefs,
    )
