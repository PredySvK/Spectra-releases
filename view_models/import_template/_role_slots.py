"""
Step 3 of the import wizard as one module (#1040, ADR import-template §1.317): the
roles, the own cuts of the chips, the chips of the newest current preview, the
selected channel and the first guess of the roles.

The GUI speaks of a chip only as it is shown: a `ShownChip` is a channel, a
text source and the chip's place in that channel's text -- never counted from
the end. RoleSlots turns it into the ref a role stores (anchored at the start
or the end, `resolve_chip_anchor`), matches it against a role in that
channel's own text (the one chip identity of io_modules) and flips it, so no
caller needs to know the order of those steps. A slot chip is named by its
place in its slot.

What step 3 draws comes back as plain values: `resolve_view()` (the slots, the
warning, the channel preview of every channel and the texts of the selected
channel), `resolve_sheet_texts(path, sheet)` (the header cells of the open
preview tab), `resolve_text(channel, key)` (a clicked text), and
`offer_field` / `offer_cuts` for the two dialogs, which hand back only the
user's choice.

A change is told to the listener (`listen`) with one of the ROLES_* kinds: the
template changed, the chips must be split again, only the drawing changed, or
a command was refused (with why). Pure Python and cheap enough for the GUI
thread; the chips are split on the worker with the preview (§1.309). A click
made while a new preview is being read is read on the chips that were shown.
"""

from dataclasses import dataclass, replace
from typing import Callable, Dict, Optional, Sequence, Tuple

from core.import_template import (
    SOURCE_FILE_NAME, SOURCE_FOLDER, SOURCE_HEADER, SOURCE_SHEET, ROLE_FIELDS, ROLE_NAME, ROLE_ORDER,
    ROLE_SAMPLE_RATE, ChipCut, ChipCuts, ChipRef, ImportTemplate, MetadataField,
)
from io_modules.import_template import (
    resolve_axis_text, resolve_chip_label, resolve_source_cell, resolve_text_source_label,
)
from view_models.import_template._channel_preview import ChannelLine, ChannelPreview, build_channel_preview
from view_models.import_template._chip_cuts import (
    CutOffer, SourceCuts, build_cut_offers, build_word_cut_offer, resolve_chip_values, resolve_cut_label,
    resolve_cut_pieces, resolve_default_offer,
)
from view_models.import_template._sample_chips import (
    CHIP_SAME, ChannelTexts, FieldOffer, SampleChips, SampleRoles, build_field_offer, resolve_axis_in_name_count,
    resolve_channel_roles, resolve_chip_anchor, resolve_chip_kinds, resolve_name_joins, resolve_role_ref,
    resolve_role_suggestion,
)

SourceKey = Tuple[str, int]

# What a listener is told changed.
ROLES_CHANGED = "changed"      # the roles changed the template
ROLES_CUT = "cut"              # a chip's own cuts changed: the chips are split again
ROLES_SELECTED = "selected"    # another channel is selected: only the drawing changes
ROLES_REFUSED = "refused"      # a command was refused; the second argument says why

# A chip the same everywhere in a single sample: one value, not proof that it never changes.
CHIP_ONE_VALUE = "one_value"

# The slot chip menu's entry that counts a chip from the other end of its text.
COUNT_FROM_START = "Count from the start"
COUNT_FROM_END = "Count from the end"

_OUTER_SOURCES = (SOURCE_SHEET, SOURCE_FILE_NAME, SOURCE_FOLDER)


@dataclass(frozen=True)
class RoleContext:
    """What step 3 needs of the other steps: the template as it stands, the slots it offers, one sample or more."""

    template: ImportTemplate
    kinds: Tuple[str, ...]
    is_single_sample: bool = False


@dataclass(frozen=True)
class ShownChip:
    """A chip as the preview shows it: a channel, a text source and its place in that channel's chips (from 0)."""

    channel: int
    key: SourceKey
    index: int


@dataclass(frozen=True)
class ChipView:
    """
    One chip of a shown text: where it is in the text, its delimiter chip
    (from the start; a piece's whole chip), the roles it holds in this channel
    and how it changes across the samples (CHIP_* or CHIP_ONE_VALUE; blank
    when not known).
    """

    shown: ShownChip
    text: str
    start: int
    end: int
    chip: int
    kinds: Tuple[str, ...]
    change: str


@dataclass(frozen=True)
class TextView:
    """One channel's text of a source and its chips."""

    channel: int
    key: SourceKey
    text: str
    chips: Tuple[ChipView, ...]

    @property
    def marks(self) -> Tuple[Tuple[int, int, Tuple[str, ...]], ...]:
        """(start, end, role kinds) of the chips with a role, as the preview marks them."""
        return tuple((chip.start, chip.end, chip.kinds) for chip in self.chips if chip.kinds)


@dataclass(frozen=True)
class SlotChip:
    """
    A chip in a slot, in the selected channel: its text ("∅" when the channel
    has none), where it is from, how it changes, whether it directly follows
    the name chip before it (the text between stays), and the label of the
    menu entry that counts it from the other end (blank: not offered).
    """

    index: int
    text: str
    where: str
    change: str
    joined: bool = False
    flip: str = ""


@dataclass(frozen=True)
class FieldChip:
    """A metadata field in its slot and its value in the selected channel ("" when it has none)."""

    index: int
    field: MetadataField
    value: str
    where: str
    change: str
    flip: str = ""


@dataclass(frozen=True)
class SlotView:
    """One slot of a role: its chips, or for the metadata slot its fields."""

    kind: str
    chips: Tuple[SlotChip, ...] = ()
    fields: Tuple[FieldChip, ...] = ()


@dataclass(frozen=True)
class RolesView:
    """
    Everything step 3 draws for the selected channel: the slots it offers (in
    order), the channel and its name (with the axis) or why it does not fit,
    the axis as the name ends with it, the one order for all, how many of the
    channels would have the axis in the name twice, the Channel preview and the
    selected channel's sheet / file / folder texts.
    """

    kinds: Tuple[str, ...]
    slots: Tuple[SlotView, ...]
    selected: int
    channel: ChannelTexts
    channel_count: int
    name: str
    name_problem: str
    axis: str
    fixed_order: float
    axis_in_name: int
    channel_preview: ChannelPreview
    outer_texts: Tuple[TextView, ...]

    def resolve_slot(self, kind: str) -> SlotView:
        return next(slot for slot in self.slots if slot.kind == kind)


@dataclass(frozen=True)
class CellText:
    """
    A header cell of the open tab: its row and column in the sheet (from 0, as
    the reader names them) and the channel's text in it, which starts where the
    cell's text starts (a heading cell only goes on with its "(unit)").
    """

    row: int
    column: int
    text: TextView


@dataclass(frozen=True)
class SheetTexts:
    """
    Step 3 on one tab: the header cells with their texts, which channel each
    data column is, the header cells above the heading row that span an X/Y
    pair's two columns, and the tab's first channel (-1: none).
    """

    cells: Tuple[CellText, ...] = ()
    channel_at: Tuple[Tuple[int, int], ...] = ()
    spans: Tuple[Tuple[int, int], ...] = ()
    first_channel: int = -1


@dataclass(frozen=True)
class FieldAsk:
    """What the field dialog is given: the chip the field takes, the offer made of its values, the field edited (or None)."""

    ref: ChipRef
    offer: FieldOffer
    existing: Optional[MetadataField] = None


@dataclass(frozen=True)
class CutAsk:
    """
    What "Split a chip…" is given: the delimiter chip (from the start) of a
    source as one channel has it, its value in every sample and its own cuts
    now. Its methods are the editor's offers and its live check.
    """

    channel: int
    key: SourceKey
    chip: int
    values: Tuple[str, ...]
    cuts: Tuple[ChipCut, ...] = ()

    def resolve_offers(self, at: int) -> Tuple[CutOffer, ...]:
        """The cuts a click between the characters `at - 1` and `at` of the first value offers."""
        return build_cut_offers(self.values, at)

    def resolve_word_offer(self, start: int, end: int) -> Optional[CutOffer]:
        """The cut a double click on the word `start`:`end` of the first value offers."""
        return build_word_cut_offer(self.values, start, end)

    @staticmethod
    def resolve_default_offer(offers: Sequence[CutOffer]) -> Optional[CutOffer]:
        return resolve_default_offer(offers)

    @staticmethod
    def resolve_pieces(value: str, cuts: Sequence[ChipCut]) -> Tuple[Tuple[str, ...], str]:
        """The pieces `cuts` make of one value, and why a cut does not fit it (blank when all do)."""
        return resolve_cut_pieces(value, cuts) if cuts else ((value,), "")

    @staticmethod
    def resolve_cut_label(cut: ChipCut) -> str:
        return resolve_cut_label(cut)


def resolve_field_text(field: MetadataField, value) -> str:
    """A field's value as a slot and the channel preview show it: a number with its unit, "" for none."""
    if value is None:
        return ""
    return f"{value:g} {field.unit}".strip() if isinstance(value, float) else str(value)


def _where(ref: ChipRef, heading_row: int) -> str:
    """Where a slot chip is from: a header row by its number on the channel's sheet, else as the reader names it."""
    if ref.source != SOURCE_HEADER:
        source = resolve_text_source_label(ref)
    else:
        source = f"row {heading_row - ref.row_above + 1}" + (" (the heading row)" if ref.row_above == 0 else "")
    return f"from {source}, {resolve_chip_label(ref)}"


def _listener_nobody(_kind: str, _why: str) -> None:
    return None


class RoleSlots:
    """
    "Which chip has which role, and what does that make of every channel?"

    `context()` gives the template as it stands and the slots step 3 offers
    (TemplateWizard owns RoleSlots and builds the template from `roles` and
    `cuts`). Until chips are shown there is nothing to draw and every command
    does nothing.
    """

    def __init__(self, context: Callable[[], RoleContext]):
        self._context = context
        self._roles: Optional[SampleRoles] = None
        self._cuts: SourceCuts = ()
        self._chips = SampleChips()
        self._selected = 0
        self._chosen = False
        self._listener: Callable[[str, str], None] = _listener_nobody
        self._preview_cache: Optional[Tuple[ImportTemplate, SampleChips, ChannelPreview]] = None

    # ---- what the template is made of --------------------------------------------------

    @property
    def roles(self) -> Optional[SampleRoles]:
        """The roles; None until the first guess (or a loaded template)."""
        return self._roles

    @property
    def cuts(self) -> SourceCuts:
        """The own cuts of the chips, per source."""
        return self._cuts

    @property
    def chips(self) -> SampleChips:
        """The chips of the newest current preview: the ones the slots and the clicks are read on."""
        return self._chips

    @property
    def selected(self) -> int:
        return self._selected

    def listen(self, listener: Callable[[str, str], None]) -> None:
        """`listener(kind, why)` is told every change (ROLES_*); `why` is the refusal, blank otherwise."""
        self._listener = listener

    def load(self, roles: SampleRoles, cuts: SourceCuts) -> None:
        """The roles and cuts of a template opened for editing: chosen, so they are not guessed over."""
        self._roles, self._cuts, self._chosen = roles, tuple(cuts), True

    def reset(self) -> None:
        """Other header rows or another column layout: other chips, so the cuts go and the roles are guessed again."""
        self._cuts, self._chosen = (), False

    def show_chips(self, chips: SampleChips) -> bool:
        """
        The chips of a current preview. Until the user changed a role they are
        guessed from how these chips change; whether the roles changed.
        """
        self._chips = chips
        self._selected = min(max(self._selected, 0), max(len(chips.channels) - 1, 0))
        if self._chosen or not chips.channels:
            return False
        kinds = self._context().kinds
        roles = resolve_role_suggestion(chips, ROLE_ORDER in kinds, ROLE_SAMPLE_RATE in kinds)
        if self._roles is not None:
            roles = replace(roles, fixed_order=self._roles.fixed_order)
        changed, self._roles = roles != self._roles, roles
        return changed

    # ---- the user's commands -------------------------------------------------------------------

    def select(self, channel: int) -> None:
        """Selects a channel: the slots show its chips."""
        if 0 <= channel < len(self._chips.channels) and channel != self._selected:
            self._selected = channel
            self._listener(ROLES_SELECTED, "")

    def take_role(self, kind: str, shown: ShownChip) -> None:
        """
        Gives a shown chip a role (ROLE_NAME, ROLE_AXIS, ROLE_ORDER, ROLE_SAMPLE_RATE), counted from
        whichever end of its text reads better; its other roles stay. A field needs its name: `offer_field`.
        """
        if kind == ROLE_FIELDS:
            raise ValueError("A metadata field needs its name: offer_field, then set_field.")
        ref = self._ref(shown)
        if ref is None or self._roles is None:
            return
        if kind == ROLE_NAME and resolve_role_ref(self._chips, self._roles, kind, shown.channel, ref) is not None:
            return      # already a part of the name
        anchored = resolve_chip_anchor(self._chips, kind, ref, shown.channel)
        self._change(lambda roles: roles.with_role(kind, anchored, self._chips))

    def drop_role(self, kind: str, shown: ShownChip) -> None:
        """Takes one role off a shown chip (the metadata role: every field of it); its other roles stay."""
        ref = self._ref(shown)
        own = resolve_role_ref(self._chips, self._roles, kind, shown.channel, ref) \
            if ref is not None and self._roles is not None else None
        if own is not None:
            self._change(lambda roles: roles.without_role(kind, own))

    def drop_slot_chip(self, kind: str, index: int) -> None:
        """Takes the chip `index` of a slot out of it (a field of the metadata slot: that field)."""
        if kind == ROLE_FIELDS:
            field = self._slot_field(index)
            if field is not None:
                self._change(lambda roles: roles.without_field(field.field))
            return
        ref = self._slot_ref(kind, index)
        if ref is not None:
            self._change(lambda roles: roles.without_role(kind, ref))

    def flip_slot_chip(self, kind: str, index: int) -> None:
        """The slot chip `index` counted from the other end of its text, as the selected channel has it."""
        ref = self._slot_ref(kind, index)
        flipped = self._chips.resolve_flipped(ref, self._selected) if ref is not None else None
        if flipped is not None:
            self._change(lambda roles: roles.with_ref_replaced(kind, ref, flipped))

    def move_name_chip(self, index: int, to: int) -> None:
        """Moves name chip `index` to the place `to`: every channel's name changes, and the template keeps the order."""
        if self._roles is not None:
            self._change(lambda roles: roles.with_name_moved(index, to))

    def fix_order(self, text: str) -> str:
        """One order for every channel as typed (blank: none), used while no chip is the order; why not, blank when made."""
        try:
            order = float(text.replace(",", ".")) if text.strip() else 0.0
        except ValueError:
            return self._refuse(f"'{text}' is not a number.")
        if self._roles is not None and max(0.0, order) != self._roles.fixed_order:
            self._change(lambda roles: replace(roles, fixed_order=max(0.0, order)))
        return ""

    def offer_field(self, shown: ShownChip) -> Optional[FieldAsk]:
        """What the field dialog offers for a new field from a shown chip (counted from whichever end reads better)."""
        ref = self._ref(shown)
        if ref is None:
            return None
        anchored = resolve_chip_anchor(self._chips, ROLE_FIELDS, ref, shown.channel)
        return FieldAsk(anchored, build_field_offer(self._chips, anchored))

    def offer_slot_field(self, index: int) -> Optional[FieldAsk]:
        """What the field dialog offers to edit the field `index` of the metadata slot."""
        field = self._slot_field(index)
        if field is None:
            return None
        return FieldAsk(field.chip, build_field_offer(self._chips, field.chip), field)

    def set_field(self, field: MetadataField) -> str:
        """
        A metadata field from a chip (a field of the same name from the same chip is edited). Why it is
        refused, blank when it is added: a field has one source only, and an order cut has its
        order from the Order slot, not from a field "Order" (§1.234).
        """
        name = field.field.strip()
        if not name:
            return self._refuse("Give the field a name.")
        if ROLE_ORDER in self._context().kinds and name.casefold() == "order":
            return self._refuse("An order cut takes its order from the Order slot, not from a field 'Order'.")
        roles = self._roles if self._roles is not None else SampleRoles()
        other = next((found for found in roles.fields if found.field.casefold() == name.casefold()
                      and found.chip != field.chip), None)
        if other is not None:
            return self._refuse(f"The field '{other.field}' already takes its value from "
                                f"{resolve_text_source_label(other.chip)} ({resolve_chip_label(other.chip)}): "
                                f"a field has one source. Take that one off first.")
        self._change(lambda current: current.with_field(replace(field, field=name)))
        return ""

    def offer_cuts(self, shown: ShownChip) -> Optional[CutAsk]:
        """What "Split a chip…" is given for the delimiter chip a shown chip is (or is a piece of)."""
        found = self._chips.resolve_chips(shown.channel, shown.key).chips
        if not 0 <= shown.index < len(found):
            return None
        return self._cut_ask(shown.channel, shown.key, found[shown.index].chip)

    def offer_slot_cuts(self, kind: str, index: int) -> Optional[CutAsk]:
        """What "Split a chip…" is given for the slot chip `index`, as the selected channel has it."""
        ref = self._slot_ref(kind, index)
        position = self._chips.resolve_position(ref, self._selected) if ref is not None else None
        return self._cut_ask(self._selected, ref.source_key, position) if position is not None else None

    def set_cuts(self, ask: CutAsk, cuts: Sequence[ChipCut]) -> None:
        """
        The own cuts of the chip `ask` names (none: uncut). Its pieces are other chips, so every role of
        the chip is taken off -- also one counting from the end, by the text it was split in; the other
        chips keep theirs. The chips are split again.
        """
        others = tuple((found, own) for found, own in self._cuts if (found, own.chip) != (ask.key, ask.chip))
        self._cuts = others + (((ask.key, ChipCuts(ask.chip, tuple(cuts))),) if cuts else ())
        if self._roles is not None:
            self._roles = self._roles.without_chip(ask.key, ask.chip,
                                                   self._chips.resolve_chip_count(ask.key, ask.channel))
        self._listener(ROLES_CUT, "")

    # ---- what is drawn -----------------------------------------------------------------------

    def resolve_view(self) -> Optional[RolesView]:
        """What step 3 draws for the selected channel; None until there are roles and chips."""
        chips, roles = self._chips, self._roles
        if roles is None or not chips.channels:
            return None
        context = self._context()
        selected = self._selected
        channel = chips.channels[selected]
        result = resolve_channel_roles(context.template, chips, selected)
        values = dict(result.metadata)
        slots = []
        for kind in context.kinds:
            if kind == ROLE_FIELDS:
                slots.append(SlotView(kind, fields=tuple(
                    FieldChip(index, field, resolve_field_text(field, values.get(field.field)),
                              _where(field.chip, channel.heading_row), self._change_of(field.chip),
                              self._flip_label(field.chip))
                    for index, field in enumerate(roles.fields))))
                continue
            joins = resolve_name_joins(chips, roles, selected) if kind == ROLE_NAME else ()
            slots.append(SlotView(kind, chips=tuple(
                SlotChip(index, self._chip_text(ref), _where(ref, channel.heading_row), self._change_of(ref),
                         joined=bool(index and joins[index - 1]), flip=self._flip_label(ref))
                for index, ref in enumerate(roles.resolve_refs(kind)))))
        outer = tuple(self.resolve_text(selected, (source, 0)) for source in _OUTER_SOURCES
                      if channel.resolve_text((source, 0)) is not None and chips.resolve_source((source, 0)) is not None)
        return RolesView(
            kinds=context.kinds, slots=tuple(slots), selected=selected, channel=channel,
            channel_count=len(chips.channels), name=result.name, name_problem=result.problem,
            axis=resolve_axis_text(self._chip_text(roles.axis)) if roles.axis is not None else "",
            fixed_order=roles.fixed_order, axis_in_name=resolve_axis_in_name_count(chips, roles),
            channel_preview=self._channel_preview(context), outer_texts=outer)

    def resolve_text(self, channel: int, key: SourceKey) -> TextView:
        """One channel's text of a source with its chips, the roles they hold there and how they change."""
        chips, roles = self._chips, self._roles if self._roles is not None else SampleRoles()
        text = chips.channels[channel].resolve_text(key) if 0 <= channel < len(chips.channels) else None
        views = []
        for index, found in enumerate(chips.resolve_chips(channel, key).chips):
            ref = ChipRef(key[0], key[1], found.chip, found.piece)
            views.append(ChipView(ShownChip(channel, key, index), found.text, found.start, found.end, found.chip,
                                  resolve_chip_kinds(chips, roles, channel, ref), self._change_of(ref)))
        return TextView(channel, key, text or "", tuple(views))

    def resolve_sheet_texts(self, path: str, sheet: str) -> SheetTexts:
        """The header cells of one tab with their texts, which channel each data column is, and the X/Y pair spans."""
        cells, channel_at, spans, first = [], {}, [], -1
        for number, channel in enumerate(self._chips.channels):
            if (channel.path, channel.sheet) != (path, sheet):
                continue
            first = number if first < 0 else first
            for column in (channel.x_column, channel.y_column):
                if column >= 0:
                    channel_at.setdefault(column, number)
            for key, _text in channel.texts:     # the channel's texts hold only the header rows the sheet has
                cell = resolve_source_cell(ChipRef(*key), channel.heading_row, channel.header_column,
                                           channel.y_column)
                if cell is not None:
                    cells.append(CellText(cell[0], cell[1], self.resolve_text(number, key)))
            if (channel.x_column >= 0 and channel.header_column == channel.x_column
                    and channel.y_column == channel.x_column + 1):
                spans.extend((row, channel.x_column) for row in range(channel.heading_row))
        return SheetTexts(tuple(cells), tuple(channel_at.items()), tuple(dict.fromkeys(spans)), first)

    # ---- inside -----------------------------------------------------------------------------------

    def _change(self, change: Callable[[SampleRoles], SampleRoles]) -> None:
        self._roles = change(self._roles if self._roles is not None else SampleRoles())
        self._chosen = True
        self._listener(ROLES_CHANGED, "")

    def _refuse(self, why: str) -> str:
        self._listener(ROLES_REFUSED, why)
        return why

    def _ref(self, shown: ShownChip) -> Optional[ChipRef]:
        """The ref, counted from the start, of a shown chip; None when the channel's text has no such chip."""
        found = self._chips.resolve_chips(shown.channel, shown.key).chips
        if not 0 <= shown.index < len(found):
            return None
        chip = found[shown.index]
        return ChipRef(shown.key[0], shown.key[1], chip.chip, chip.piece)

    def _slot_ref(self, kind: str, index: int) -> Optional[ChipRef]:
        if self._roles is None:
            return None
        if kind == ROLE_FIELDS:
            field = self._slot_field(index)
            return field.chip if field is not None else None
        refs = self._roles.resolve_refs(kind)
        return refs[index] if 0 <= index < len(refs) else None

    def _slot_field(self, index: int) -> Optional[MetadataField]:
        fields = self._roles.fields if self._roles is not None else ()
        return fields[index] if 0 <= index < len(fields) else None

    def _chip_text(self, ref: ChipRef) -> str:
        text_chips = self._chips.resolve_chips(self._selected, ref.source_key)
        index = text_chips.resolve_index(ref)
        return text_chips.chips[index].text if index is not None else "∅"

    def _change_of(self, ref: ChipRef) -> str:
        change = self._chips.resolve_change(ref)
        if change is None:
            return ""
        return CHIP_ONE_VALUE if change.change == CHIP_SAME and self._context().is_single_sample else change.change

    def _flip_label(self, ref: ChipRef) -> str:
        if ref.piece or not self._chips.is_counted_from_either_end(ref.source_key):
            return ""
        return COUNT_FROM_START if ref.chip < 0 else COUNT_FROM_END

    def _cut_ask(self, channel: int, key: SourceKey, chip: int) -> Optional[CutAsk]:
        texts = [found.resolve_text(key) for found in self._chips.channels]
        values = resolve_chip_values(self._chips.sources, texts, key, chip)
        if not values:
            return None
        own = next((found.cuts for source, found in self._cuts if source == key and found.chip == chip), ())
        return CutAsk(channel, key, chip, values, own)

    def _channel_preview(self, context: RoleContext) -> ChannelPreview:
        """What the roles make of every channel; kept while the template and the chips are the same."""
        template, chips = context.template, self._chips
        if self._preview_cache is not None and self._preview_cache[0] == template and self._preview_cache[1] is chips:
            return self._preview_cache[2]
        rated = ROLE_SAMPLE_RATE in context.kinds
        fields = template.metadata_fields
        lines = []
        for number, channel in enumerate(chips.channels):
            result = resolve_channel_roles(template, chips, number)
            values: Dict[str, object] = dict(result.metadata)
            own = (((result.sample_rate_text,) if rated else ())
                   + tuple(resolve_field_text(field, values.get(field.field)) for field in fields))
            lines.append(ChannelLine(channel.path, channel.sheet, result.name, result.order, own, result.problem,
                                     channel.x_column, channel.y_column))
        own_labels = (("Sample rate",) if rated else ()) + tuple(field.field for field in fields)
        table = build_channel_preview(template, own_labels, lines)
        self._preview_cache = (template, chips, table)
        return table
