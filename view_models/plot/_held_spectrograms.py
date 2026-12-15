"""
The spectrograms a graph holds (dock §1.378 b.3, b.5, b.6): which ones, in
content order, which of them is the Shown spectrogram, the model drawn from
its values, and the Axis frame it sets. One responsibility: keep that list and
its one Shown spectrogram right through every step a spectrogram takes --
land, show, read its values, locate, hold a set's, adopt, merge, drop, move.

It knows nothing of the curves and reports nothing: ``GraphContent`` holds it,
hands it the Trace filter's verdict (``lets_through``), the display settings
and a reopened tab's saved place as arguments, and decides from what it
answers what to report and whether the curves follow a moved Axis frame.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from core.item_location import ItemLocation

from ._axis_frame import AxisFrame, resolve_axis_frame
from ._display_settings import DisplaySettings
from ._moved_run import MovedRuns
from ._plot_model import SpectrogramModel
from ._plot_model_builder import build_spectrogram_model
from ._spectrogram import (
    Spectrogram, build_moved_spectrogram, build_spectrogram_reference, resolve_shown_spectrogram,
)

LetsThrough = Callable[[Spectrogram], bool]


@dataclass(frozen=True)
class SpectrogramListing:
    """The panel's visible Curve names, marked row and presence (§1.380).

    Contains no held objects: a pick resolves the current content order even
    when locating a Tab cache has replaced an item without a change report.
    """

    names: Tuple[str, ...]
    shown_row: int
    visible: bool


def _build_spectrogram_model(block: Any, settings: DisplaySettings) -> SpectrogramModel:
    """The background drawn from ``block``'s values in ``settings``."""
    return build_spectrogram_model(
        block,
        color_scale=settings.color_scale,
        spectrum_format=settings.spectrum_format,
        amplitude_mode=settings.spectrum_amplitude_mode,
        decibel_scale=settings.decibel_scale,
        prefs=settings.prefs,
    )


class HeldSpectrograms:
    """The spectrograms one graph holds and its Shown spectrogram."""

    def __init__(self) -> None:
        # The spectrograms held, in content order, and the Shown one among them
        # (by identity), with the model drawn from its values (dock §1.378 b.3).
        self._items: List[Spectrogram] = []
        self._shown: Optional[Spectrogram] = None
        self._image: Optional[SpectrogramModel] = None
        # The spectrograms the Trace filter let through at the last report --
        # what the spectrogram list shows. Kept, not recomputed: the mask
        # reads the live Filter selection, so by the time it is applied again
        # it already judges by the new checks.
        self._listed: Tuple[Spectrogram, ...] = ()
        # The Axis frame the last Shown spectrogram with values set; it stays while
        # a newly Shown one is read (dock §1.386, #1299). None: the curves set it.
        self._read_axis_frame: Optional[AxisFrame] = None
        # The Axis frame changed since ``take_axis_frame_moved`` last asked.
        self._axis_frame_moved = False

    # ------------------------------------------------------------------ reads

    @property
    def items(self) -> Tuple[Spectrogram, ...]:
        """Every spectrogram held, in content order, hidden ones too."""
        return tuple(self._items)

    @property
    def shown(self) -> Optional[Spectrogram]:
        """The Shown spectrogram, always one the Trace filter lets through."""
        return self._shown

    @property
    def model(self) -> Optional[SpectrogramModel]:
        """The Shown spectrogram's values in the display settings last given; None without values."""
        return self._image

    @property
    def listed(self) -> Tuple[Spectrogram, ...]:
        """What the spectrogram list showed at the last report."""
        return self._listed

    def holds(self, spectrogram: Spectrogram) -> bool:
        """Whether ``spectrogram`` itself (by identity) is held."""
        return any(held is spectrogram for held in self._items)

    def axis_frame(self) -> Optional[AxisFrame]:
        """The Axis frame the Shown spectrogram sets: its axes once its values
        are read, else the one a spectrogram read before set; None when the
        curves set it (dock §1.386, #1299)."""
        if self._shown is None:
            return None
        if self._image is not None:
            return resolve_axis_frame(None, self._shown.block)
        return self._read_axis_frame

    def take_axis_frame_moved(self) -> bool:
        """Whether the Axis frame moved since the last ask; asking forgets it."""
        moved, self._axis_frame_moved = self._axis_frame_moved, False
        return moved

    def visible(self, lets_through: LetsThrough) -> List[Spectrogram]:
        """The spectrograms the Trace filter lets through, in content order."""
        return [held for held in self._items if lets_through(held)]

    def listing(self, names: Sequence[str], lets_through: LetsThrough) -> SpectrogramListing:
        """The panel presentation from the Curve ``names`` of every held one."""
        rows = [(held, name) for held, name in zip(self._items, names, strict=True) if lets_through(held)]
        return SpectrogramListing(
            names=tuple(name for _, name in rows),
            shown_row=next((row for row, (held, _) in enumerate(rows) if held is self._shown), -1),
            visible=len(self._items) > 1,
        )

    def user_spectrograms(self) -> List[Spectrogram]:
        """The spectrograms of channels the user dropped, Adopted ones too."""
        return [held for held in self._items if not held.is_set_only]

    # ----------------------------------------------------------------- writes

    def remember_listed(self, lets_through: LetsThrough) -> None:
        """A report went out: the list shows what the filter lets through now."""
        self._listed = tuple(self.visible(lets_through))

    def clear(self) -> None:
        """Hold no spectrogram; the curves set the Axis frame again."""
        self._items, self._shown, self._image = [], None, None
        self._read_axis_frame = None

    def land(self, landed: Spectrogram, settings: DisplaySettings, lets_through: LetsThrough, *,
             only_if_held: bool = False, place: Optional[int] = None, saved_shown: Optional[bool] = None,
             places: Optional[Dict[tuple, int]] = None) -> Optional[Spectrogram]:
        """``GraphContent.land_spectrogram`` on the list: the one held, or None
        when ``only_if_held`` and its channel is no longer held. ``place`` is an
        open ``placing`` block's, ``places`` the saved place of every channel
        placed so far. Raises before anything changed when the image cannot show it."""
        spectrograms = list(self._items)
        index = next((i for i, held in enumerate(spectrograms)
                      if not held.is_set_only and held.key == landed.key), None)
        if index is None and only_if_held:
            return None
        model = _build_spectrogram_model(landed.block, settings) if landed.holds_values else None
        shown = self._shown
        if index is not None and spectrograms[index].adopted:
            given_up = replace(spectrograms[index], descriptor={}, tacho_block=None, adopted=False)
            shown = given_up if spectrograms[index] is shown else shown
            spectrograms[index] = given_up
            index = None
        replaced = spectrograms[index] if index is not None else None
        # Hidden by the filter it waits as a reference, unless it stands for the one shown.
        waits = not lets_through(landed) and (replaced is None or replaced is not shown)
        if waits:
            landed = build_spectrogram_reference(landed)
        if replaced is not None:
            spectrograms[index] = landed
        elif place is not None:
            # A reopened tab's channel: at its saved place, shown when the tab
            # was saved showing it -- or, saved before that was recorded, when
            # no channel saved after it has landed yet (the last saved). One
            # saved not shown is shown while nothing is yet, with the values it
            # came with, so none are read only to be dropped when the saved one lands.
            index = self._placed_index(landed.key, spectrograms, place, places)
            spectrograms.insert(index, landed)
            waits = waits or (not saved_shown and shown is not None if saved_shown is not None
                              else index < len(spectrograms) - 1)
            if waits:
                spectrograms[index] = landed = build_spectrogram_reference(landed)
        else:
            spectrograms.append(landed)
        self._items, self._shown = spectrograms, shown
        self.show(shown if waits else landed, settings, lets_through, None if waits else model)
        return landed

    def show(self, wanted: Optional[Spectrogram], settings: DisplaySettings, lets_through: LetsThrough,
             model: Optional[SpectrogramModel] = None) -> None:
        """Show ``wanted`` when the Trace filter lets it through, else the first
        spectrogram it does (``resolve_shown_spectrogram``). The one shown
        before drops its values when its location gives them back
        (results §1.379 b.1); ``model`` is ``wanted``'s, already built."""
        shown = resolve_shown_spectrogram(self._items, wanted, lets_through)
        before = self._shown
        axis_frame_before = self.axis_frame()
        if before is not None and before is not shown:
            self._items = [build_spectrogram_reference(held) if held is before else held for held in self._items]
        if shown is None or shown is not before or self._image is None or model is not None:
            if shown is None or not shown.holds_values:
                model = None
            elif model is None or shown is not wanted:
                model = _build_spectrogram_model(shown.block, settings)
            self._image = model
        self._shown = shown
        self._follow_axis_frame(axis_frame_before)

    def land_values(self, spectrogram: Spectrogram, block: Any, settings: DisplaySettings) -> bool:
        """``GraphContent.land_spectrogram_values`` on the list. True when taken."""
        if spectrogram is not self._shown or spectrogram.holds_values:
            return False
        axis_frame_before = self.axis_frame()
        shown = replace(spectrogram, block=block)
        self._items = [shown if held is spectrogram else held for held in self._items]
        self._shown = shown
        self._image = _build_spectrogram_model(block, settings)
        self._follow_axis_frame(axis_frame_before)
        return True

    def locate(self, block: Any, location: ItemLocation) -> bool:
        """``GraphContent.locate_spectrogram`` on the list; nothing to report."""
        index = next((i for i, held in enumerate(self._items)
                      if held.block is block and held.location is None), None)
        if index is None:
            return False
        held = self._items[index]
        located = replace(held, location=location)
        if held is not self._shown:
            located = build_spectrogram_reference(located)
        self._items = [*self._items[:index], located, *self._items[index + 1:]]
        # The list reported last is the same list, so it takes the located one
        # too -- else it keeps the values alive while the tab is open (#1241).
        self._listed = tuple(located if item is held else item for item in self._listed)
        if held is self._shown:
            self._shown = located
        return True

    def hold(self, spectrograms: Sequence[Spectrogram], settings: DisplaySettings,
             lets_through: LetsThrough) -> None:
        """Hold ``spectrograms`` after the ones held; the Shown one stays."""
        self._items = [*self._items, *spectrograms]
        self.show(self._shown, settings, lets_through)

    def rebuild_image(self, settings: DisplaySettings) -> bool:
        """The Shown spectrogram's model again in ``settings``; True when there was one to rebuild."""
        if self._shown is None or not self._shown.holds_values:
            return False
        self._image = _build_spectrogram_model(self._shown.block, settings)
        return True

    def apply_moved_runs(self, moved: MovedRuns) -> bool:
        """The channel, block, dropped tacho and location's source of each one
        of a moved file, and the shown image's block; the image stays. True when one changed."""
        pairs = [(held, build_moved_spectrogram(held, moved)) for held in self._items]
        if all(new is old for old, new in pairs):
            return False
        self._items = [new for _, new in pairs]
        self._shown = next((new for old, new in pairs if old is self._shown), None)
        if self._image is not None and self._shown is not None:
            self._image = replace(self._image, block=self._shown.block)
        return True

    def drop_result_sets(self, ref_ids: Set[str], settings: DisplaySettings, lets_through: LetsThrough) -> bool:
        """Drop every spectrogram only ``ref_ids`` hold; an Adopted one stays as
        the user's. True when the list changed."""
        pairs = []
        for held in self._items:
            if held.result_set_id not in ref_ids:
                pairs.append((held, held))
            elif held.adopted:
                pairs.append((held, replace(held, result_set_id="", adopted=False)))
        return self._restamp(pairs, settings, lets_through)

    def adopt(self, adopting: Iterable[Spectrogram], result_set_id: str, settings: DisplaySettings,
              lets_through: LetsThrough) -> bool:
        """Each of ``adopting``, a spectrogram of the user's, is held by
        ``result_set_id`` too from now on: an Adopted spectrogram. True when the list changed."""
        ids = {id(spectrogram) for spectrogram in adopting}
        return self._restamp([(held, replace(held, result_set_id=result_set_id, adopted=True)
                               if id(held) in ids else held) for held in self._items],
                             settings, lets_through)

    def merge(self, landed: Any, set_spectrogram: Any, settings: DisplaySettings,
              lets_through: LetsThrough) -> bool:
        """The set's spectrogram takes the channel of ``landed``, and its values
        while it has none; ``landed`` leaves, and the adopted one is shown when
        ``landed`` was. True when it merged -- the list changed then."""
        if (not isinstance(landed, Spectrogram) or not isinstance(set_spectrogram, Spectrogram)
                or not self.holds(set_spectrogram)):
            return False
        adopted = replace(set_spectrogram, descriptor=landed.descriptor, tacho_block=landed.tacho_block,
                          adopted=True)
        if landed.holds_values and not adopted.holds_values:
            adopted = replace(adopted, block=landed.block)
        self._restamp([(held, adopted if held is set_spectrogram else held)
                       for held in self._items if held is not landed],
                      settings, lets_through, shown=adopted if landed is self._shown else None)
        return True

    # --------------------------------------------------------------- internal

    def _restamp(self, pairs: Sequence[Tuple[Spectrogram, Spectrogram]], settings: DisplaySettings,
                 lets_through: LetsThrough, shown: Optional[Spectrogram] = None) -> bool:
        """Hold the new spectrogram of every (held, new) pair, in their order;
        a held one with no pair leaves. The Shown spectrogram follows its new
        stamp, or is ``shown``; one that left is followed by the first the
        Trace filter lets through. False when nothing changed."""
        if len(pairs) == len(self._items) and all(
                old is new for old, new in pairs) and (shown is None or shown is self._shown):
            return False
        self._items = [new for _, new in pairs]
        self._shown = next((new for old, new in pairs if old is self._shown), None)
        self.show(shown if shown is not None else self._shown, settings, lets_through)
        return True

    def _placed_index(self, key: tuple, spectrograms: Sequence[Spectrogram], place: int,
                      places: Optional[Dict[tuple, int]]) -> int:
        """Where a spectrogram of the channel ``key`` placed at ``place`` goes:
        before the first spectrogram placed later."""
        places = {} if places is None else places
        places[key] = place
        return next((index for index, held in enumerate(spectrograms)
                     if not held.is_set_only and places.get(held.key, -1) > place), len(spectrograms))

    def _follow_axis_frame(self, before: Optional[AxisFrame]) -> None:
        """After the Shown spectrogram or its values changed: remember the Axis
        frame one with values set, and whether the frame moved from ``before``.
        A spectrogram's frame never equals the curves' (``by_spectrogram``), so
        a move needs no look at the curves."""
        if self._shown is None:
            self._read_axis_frame = None
        elif self._image is not None:
            self._read_axis_frame = resolve_axis_frame(None, self._shown.block)
        if self.axis_frame() != before:
            self._axis_frame_moved = True
