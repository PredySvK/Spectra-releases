"""FilterSelectionStore -- the Qt-free state half of FilterPanel.

FilterPanel is a QWidget, but a chunk of what it holds is pure data with no Qt
in it: the two dicts of checked state (one core.project_model.FilterSelection
shared app-wide per Global card, one per (card, dock) for Local cards), the
Global->None key fold, the §1.56 staleness bookkeeping (which offering a
(card, dock) last saw, whether it has been populated for real -- ADR §1.172),
and carrying all of that across a scope flip atomically. This class owns exactly
that, so the logic can be tested without a QApplication.

It is **stateless about "which card is active"** -- FilterCards below owns
the active card and the focused dock, and callers pass card_id + dock_id on
every call. It keeps its own light Dict[card_id, scope] (kept in sync by
FilterCards on add / scope flip / delete) so the fold does not need the
FilterProfile objects.

Lives in session/trace_filter.py, not core/: Global/Local scoping
and per-dock keying is a session concept, holding the open project's evolving
filter selection state. core/ is pure data without behaviour over collections,
and session/ may import core/ and selection/ but not gui/. Glossary term: **Filter
selection** (CONTEXT.md).

This completes the expand--contract move in ADR §1.39: the two dicts and the
scope map (T1), the JSON (de)serialization and the view_state export/import (T2),
the atomic migrate_scope (T3), and the contract step (T4) that dropped the
panel's 9 _checked_* property pairs for one self._sel window onto
active_selection().

The gui.handlers / gui.workspace persistence callers reach this straight through
the read-only FilterPanel.selection_store property, not through a
forwarding method per call. FilterCards below owns the card list, builds this
store and moves a card's identity, checked values and configuration together
(ADR §1.369 / #177, #1155), so FilterPanel holds none of this component's
Qt-free state.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, replace
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Set, Tuple

from core.filter_card_config import FilterCardConfig, duplicate as duplicate_card_config
from core.project_model import FilterProfile, FilterSelection
from selection.trace_filter import (
    OfferedFacets, PanelRender, ResolvedFacets, resolve_panel_render, write_checks,
    write_ranges,
)
from selection.source_facets import channel_identity_sort_key

SelectionKey = Tuple[str, Optional[str]]


@dataclass(frozen=True)
class SelectionSavePoint:
    """What one (card, dock) held at a moment -- its checks and ranges, and
    the §1.56 offering they were measured against -- so a preview that ran
    real render rounds can be undone (#1090). Built by
    FilterSelectionStore.save_point_for, handed back to its return_to."""
    key: SelectionKey
    selection: FilterSelection
    offered: Optional[OfferedFacets]

# FilterCards.add_profile's owner_dock_id default: "derive it from
# the focused dock" (a fresh custom Local card), as opposed to an explicit
# None passed by a restore of a pre-§1.37 project.
OWNER_FROM_FOCUS = object()

# The two fixed profiles that always exist -- "Global" (global scope) and
# "Local" (local scope), never removable, recreated fresh by FilterCards on
# every startup rather than round-tripped (their identity never changes).
BUILTIN_GLOBAL_ID = "__global__"
BUILTIN_LOCAL_ID = "__local__"


def _signature_to_json(signature: Tuple) -> list:
    """A Parameter Set signature as nested JSON lists -- every tuple in it
    (the pairs, and a list/dict param already flattened to a tuple by
    selection.parameter_sets) becomes a list, and a numpy scalar (a
    compute_spec value can be one) its plain Python value, which json can write."""
    return [_signature_to_json(item) if isinstance(item, tuple)
            else item.item() if hasattr(item, "dtype") else item
            for item in signature]


def _signature_from_json(raw: list) -> Tuple:
    """Inverse of _signature_to_json: every list back to a tuple, so the
    signature is hashable again and compares equal to a freshly built one."""
    return tuple(_signature_from_json(item) if isinstance(item, list) else item for item in raw)


def serialize_selection(selection: FilterSelection) -> dict:
    """One FilterSelection as a JSON-safe dict -- the shape export_global_selections
    / export_local_selections_for_dock persist into a project. Sets are
    sorted so the saved file is stable across runs."""
    return {
        "checked_metadata_values": {
            key: sorted(values) for key, values in selection.checked_metadata_values.items()
        },
        "checked_identity_values": {
            key: sorted(values) for key, values in selection.checked_identity_values.items()
        },
        "checked_channel_identities": [
            list(identity) for identity
            in sorted(selection.checked_channel_identities, key=channel_identity_sort_key)
        ],
        "checked_orders": sorted(selection.checked_orders),
        # Sorted by their JSON text: a signature's values mix str/float/None,
        # which do not order against each other.
        "checked_parameter_set_signatures": sorted(
            (_signature_to_json(signature) for signature in selection.checked_parameter_set_signatures),
            key=json.dumps,
        ),
        "checked_result_kinds": sorted(selection.checked_result_kinds),
        "checked_ranges": dict(selection.checked_ranges),
        "checked_empty_buckets": sorted(selection.checked_empty_buckets),
    }


def deserialize_selection(raw: dict) -> FilterSelection:
    """Inverse of serialize_selection() -- a missing key restores as empty, so a
    partial save still loads."""
    return FilterSelection(
        checked_metadata_values={
            key: set(values) for key, values in raw.get("checked_metadata_values", {}).items()
        },
        checked_identity_values={
            key: set(values) for key, values in raw.get("checked_identity_values", {}).items()
        },
        checked_channel_identities={tuple(identity) for identity in raw.get("checked_channel_identities", [])},
        checked_orders={float(order) for order in raw.get("checked_orders", [])},
        checked_parameter_set_signatures={
            _signature_from_json(signature)
            for signature in raw.get("checked_parameter_set_signatures", [])
        },
        checked_result_kinds=set(raw.get("checked_result_kinds", [])),
        checked_ranges={key: tuple(bounds) for key, bounds in raw.get("checked_ranges", {}).items()},
        checked_empty_buckets=set(raw.get("checked_empty_buckets", [])),
    )


class FilterSelectionStore:
    """Owns the two selection dicts and the card_id -> scope map."""

    def __init__(self) -> None:
        self._global: Dict[str, FilterSelection] = {}
        self._local: Dict[SelectionKey, FilterSelection] = {}
        # Light mirror of each card's scope -- the panel keeps this synced so
        # the Global->None fold below never needs a FilterProfile object.
        self._scope: Dict[str, str] = {}
        # The §1.56 staleness bookkeeping, moved here from FilterPanel (ADR
        # §1.172): what a (card, dock) was last offered for real -- none means
        # it never has, which is what makes the next round its first sight.
        # Keyed by selection_key() -- the same fold as the selections
        # themselves -- so a scope flip carries the selection and its offering
        # together and the Global->None fold exists once.
        self._offered: Dict[SelectionKey, OfferedFacets] = {}
        # Reopened tabs whose channels and result sets are still landing
        #: their rounds, and every Global card's, decide nothing.
        self._landing: Set[str] = set()

    # ---- scope bookkeeping (the panel keeps this in sync) -----------------

    def set_scope(self, card_id: str, scope: str) -> None:
        """Record a card's scope -- called from FilterCards.add_profile."""
        self._scope[card_id] = scope

    def _is_global(self, card_id: str) -> bool:
        return self._scope.get(card_id) == "global"

    # ---- key + lookup ---------------------------------------------------

    def selection_key(self, card_id: str, dock_id: Optional[str]) -> SelectionKey:
        """Normalizes (card, dock) to the key that identifies a FilterSelection
        -- a Global card's dock is always folded to None since it shares one
        selection app-wide, so code comparing keys does not special-case scope."""
        return (card_id, None if self._is_global(card_id) else dock_id)

    def active_selection(self, card_id: str, dock_id: Optional[str]) -> FilterSelection:
        """The FilterSelection a (card, dock) combo resolves to, creating an
        empty one on first access -- a dock that has never touched this card
        just starts with nothing checked, no claiming needed."""
        if self._is_global(card_id):
            return self._global.setdefault(card_id, FilterSelection())
        return self._local.setdefault((card_id, dock_id), FilterSelection())

    def local_selections_for_dock(self, dock_id: Optional[str]) -> Dict[str, FilterSelection]:
        """Every Local card's own selection for `dock_id`, keyed by card id --
        what a dock's TabSpec carries across a save/reopen."""
        return {
            card_id: selection
            for (card_id, d_id), selection in self._local.items()
            if d_id == dock_id
        }

    # ---- §1.56 staleness bookkeeping ------------------------

    def offered_facets(self, card_id: str, dock_id: Optional[str]) -> Optional[OfferedFacets]:
        """What the (card, dock) was last offered for real, or None if it never
        has -- the None resolve_panel_render reads as "first real populate"."""
        return self._offered.get(self.selection_key(card_id, dock_id))

    def record_offering(self, card_id: str, dock_id: Optional[str], offering: OfferedFacets) -> None:
        """Remember this round's offering for the (card, dock) -- the mask needs
        it to tell "unchecked" from "never asked about" while another dock has
        focus (§1.56)."""
        self._offered[self.selection_key(card_id, dock_id)] = offering

    # ---- a reopened tab still landing ----------------------

    def hold_while_landing(self, dock_id: str) -> None:
        """A reopened tab has gone up and its curves are on the way: until
        release_landed, a round for it draws only part of what its restored
        selection was saved against."""
        self._landing.add(dock_id)

    def release_landed(self, dock_id: str) -> None:
        """The tab has landed everything it was given back (or closed): its
        next round decides again."""
        self._landing.discard(dock_id)

    def is_landing(self, card_id: str, dock_id: Optional[str]) -> bool:
        """Whether a round for (card, dock) is provisional because a reopened
        tab is still landing -- that tab's own for a Local card; any tab for a
        Global one, whose Calculated columns read every open tab (§1.36)."""
        if self._is_global(card_id):
            return bool(self._landing)
        return dock_id in self._landing

    def resolve_render(self, card_id: str, dock_id: Optional[str],
                       facets: ResolvedFacets) -> PanelRender:
        """One render round for a (card, dock): decide the round
        (resolve_panel_render, with this store's offering), record the
        offering unless the round is provisional -- a round
        while a reopened tab is still landing (§1.343) -- and lay the round's
        checks onto the live FilterSelection in place. The caller only draws
        the returned PanelRender."""
        selection = self.active_selection(card_id, dock_id)
        render = resolve_panel_render(
            facets, selection,
            previously_offered=self.offered_facets(card_id, dock_id),
            provisional=self.is_landing(card_id, dock_id),
        )
        if render.record_offering:
            self.record_offering(card_id, dock_id, render.offering)
        write_checks(selection, render)
        write_ranges(selection, render)
        return render

    def _migrate_offering(self, old_key: SelectionKey, new_key: SelectionKey) -> None:
        """Carry the offering for `old_key` over to `new_key` --
        the offering belongs with the checked state it was measured against, or
        a scope flip would keep a mask's picks while forgetting what was on
        offer (§1.56)."""
        if old_key in self._offered:
            self._offered[new_key] = self._offered.pop(old_key)

    # ---- mutation -----------------------------------------------------

    def migrate_scope(self, card_id: str, new_scope: str, dock_id: Optional[str]) -> None:
        """Flip a card's scope, carrying its current checked state -- and its
        offering -- over to the other store rather than starting it
        empty. Keyed by `dock_id` -- the dock in focus when the flip happened is
        the one whose Local state becomes (or came from) the one shared Global
        value."""
        if self._scope.get(card_id) == new_scope:
            return
        if new_scope == "global":
            self._global[card_id] = self._local.pop((card_id, dock_id), FilterSelection())
            old_key, new_key = (card_id, dock_id), (card_id, None)
        else:
            self._local[(card_id, dock_id)] = self._global.pop(card_id, FilterSelection())
            old_key, new_key = (card_id, None), (card_id, dock_id)
        self._scope[card_id] = new_scope
        self._migrate_offering(old_key, new_key)

    def copy_selections(self, src_id: str, dst_id: str) -> None:
        """Clone every FilterSelection `src_id` holds onto `dst_id`, under the
        same dock keys -- a Global card has one shared selection, a Local one a
        separate selection per dock it has ever been checked against. The panel
        registers `dst_id`'s scope (via set_scope) before calling this."""
        if self._scope.get(src_id) == "global":
            if src_id in self._global:
                self._global[dst_id] = copy.deepcopy(self._global[src_id])
        else:
            for (card_id, dock_id), selection in list(self._local.items()):
                if card_id == src_id:
                    self._local[(dst_id, dock_id)] = copy.deepcopy(selection)
        for (card_id, dock_id), offering in list(self._offered.items()):
            if card_id == src_id:
                self._offered[(dst_id, dock_id)] = replace(
                    offering,
                    identity_values=dict(offering.identity_values),
                    metadata_values=dict(offering.metadata_values),
                )

    def forget_profile(self, card_id: str) -> None:
        """Drop every trace of a card -- its shared Global selection, every
        per-dock Local one, its scope entry, and its offerings."""
        self._global.pop(card_id, None)
        for key in [k for k in self._local if k[0] == card_id]:
            del self._local[key]
        self._scope.pop(card_id, None)
        self._offered = {k: v for k, v in self._offered.items() if k[0] != card_id}

    def clear_selections(self) -> None:
        """Drop every checked state and offering but keep each
        card's scope -- the cards themselves outlive a project swap
        (FilterCards.reset_to_builtins), their picks do not."""
        self._global.clear()
        self._local.clear()
        self._offered.clear()
        self._landing.clear()

    # ---- serialization: a project's saved state round-trip ----
    #
    # import_* rejects an entry whose card is gone by testing `card_id in
    # self._scope` -- the panel syncs that map on every add/delete, so this
    # needs no Qt FilterProfile object.

    def export_global_selections(self) -> Dict[str, dict]:
        """Every Global card's one shared selection, JSON-safe, keyed by card id."""
        return {
            card_id: serialize_selection(self._global.get(card_id) or FilterSelection())
            for card_id, scope in self._scope.items()
            if scope == "global"
        }

    def import_global_selections(self, raw: Dict[str, dict]) -> None:
        """Inverse of export_global_selections() -- skips an entry for a card
        that no longer exists."""
        for card_id, data in raw.items():
            if card_id in self._scope:
                self._global[card_id] = deserialize_selection(data)
                self._forget_offering((card_id, None))

    def export_local_selections_for_dock(self, dock_id: Optional[str]) -> Dict[str, dict]:
        """`dock_id`'s own selection across every Local card it has been checked
        against, JSON-safe, keyed by card id -- what a dock's TabSpec carries."""
        return {
            card_id: serialize_selection(selection)
            for card_id, selection in self.local_selections_for_dock(dock_id).items()
        }

    def import_local_selections_for_dock(self, dock_id: Optional[str], raw: Dict[str, dict]) -> None:
        """Inverse of export_local_selections_for_dock() -- same skip-unknown-card
        rule as import_global_selections()."""
        for card_id, data in raw.items():
            if card_id in self._scope:
                self._local[(card_id, dock_id)] = deserialize_selection(data)
                self._forget_offering((card_id, dock_id))

    def _forget_offering(self, key: SelectionKey) -> None:
        """An imported selection replaces the checked state the offering was
        measured against, so the offering goes with it: the next real
        round reads the import as a restored pick (§1.56), not as a pick that
        every value it lacks was deliberately unchecked from (§1.343)."""
        self._offered.pop(key, None)

    def snapshot_for(self, card_id: str, dock_id: Optional[str]) -> dict:
        """JSON-safe dict of the selection a (card, dock) resolves to -- the
        staleness key apply_active_filter_to_dock compares against."""
        return serialize_selection(self.active_selection(card_id, dock_id))

    # ---- undoing a preview (#1090) ---------------------------------------

    def save_point_for(self, card_id: str, dock_id: Optional[str]) -> SelectionSavePoint:
        """The (card, dock)'s state now, for return_to -- taken before a
        Configure Filters preview, whose render rounds write checks and
        offerings like any real round (a column the working card drops is
        forgotten, §1.175)."""
        key = self.selection_key(card_id, dock_id)
        return SelectionSavePoint(
            key=key,
            selection=copy.deepcopy(self.active_selection(card_id, dock_id)),
            offered=self._offered.get(key),
        )

    def return_to(self, point: SelectionSavePoint) -> None:
        """Put the (card, dock) back the way save_point_for found it. The
        checks are written into the live FilterSelection in place, since the
        grid's controls hold that object, not a copy."""
        live = self.active_selection(*point.key)
        restored = copy.deepcopy(point.selection)
        for name in vars(restored):
            setattr(live, name, getattr(restored, name))
        if point.offered is None:
            self._offered.pop(point.key, None)
        else:
            self._offered[point.key] = point.offered


class FilterCardProject(Protocol):
    """What FilterCards needs of the open project: a card's stored
    configuration, storing one, and the list of custom cards -- which also
    forgets the configuration of every card missing from it.
    session.project.ProjectSession is the one in the application."""

    def filter_card_by_id(self, card_id: str) -> Optional[FilterCardConfig]: ...

    def put_filter_card(self, card: FilterCardConfig) -> None: ...

    def set_filter_profiles(self, profiles: Sequence[Dict], *, is_change: bool = True) -> None: ...


@dataclass(frozen=True)
class CardChange:
    """What one FilterCards word did, for the panel to draw. `changed`: the
    card list itself changed. `active_changed`: the active card is another
    one, or now draws from the other universe -- the facets need a redraw."""
    changed: bool = False
    active_changed: bool = False


NO_CHANGE = CardChange()


class FilterCards:
    """Owns a Filter card's whole lifecycle across the three places a card
    lives (#1155): its identity (this list, which card is active app-wide,
    which dock has focus, the per-dock memory of a custom Local card's last
    active state -- ADR §1.37, ticket #66), its checked values (the
    FilterSelectionStore built here, ADR §1.39) and its configuration (the
    FilterCardConfig in the project, reached through FilterCardProject).

    Each user action is one word -- add, duplicate, remove, rename,
    set_scope, forget_graph, prune_orphans -- that moves all three in the
    right order and returns a CardChange. Before, the Filter panel called the
    steps itself and a handler wrote the configuration from a signal; a path
    that skipped a step left a deleted card's configuration behind (#1153).

    Qt-free by design. Rebuilding the tab bar, the checkboxes and the
    signals stay the panel's job; it draws whatever CardChange says.
    """

    def __init__(self, project: FilterCardProject) -> None:
        self._project = project
        # The checked values behind every card belong to the
        # cards: a card's add, flip and delete carry them along, so this
        # class builds the store rather than taking one from a widget.
        self._store = FilterSelectionStore()
        self._profiles: List[FilterProfile] = []
        self._active_profile_id: Optional[str] = None
        self._current_dock_id: Optional[str] = None
        # {dock_id: last active profile id while that dock had focus} --
        # never persisted: after a reopen each dock starts on the fallback.
        self._active_card_by_dock: Dict[str, str] = {}
        self.add_profile("Global", scope="global", builtin=True, profile_id=BUILTIN_GLOBAL_ID)
        self.add_profile("Local", scope="local", builtin=True, profile_id=BUILTIN_LOCAL_ID)
        self._active_profile_id = BUILTIN_LOCAL_ID

    @property
    def selection_store(self) -> FilterSelectionStore:
        """The checked values behind the cards. Callers read and
        export through it; a card's lifecycle moves them only from here."""
        return self._store

    # ---- read access ------------------------------------------------------

    @property
    def profiles(self) -> List[FilterProfile]:
        return self._profiles

    @property
    def active_profile_id(self) -> Optional[str]:
        return self._active_profile_id

    @property
    def current_dock_id(self) -> Optional[str]:
        return self._current_dock_id

    def profile_by_id(self, profile_id: Optional[str]) -> Optional[FilterProfile]:
        return next((p for p in self._profiles if p.id == profile_id), None)

    def active_profile(self) -> FilterProfile:
        for profile in self._profiles:
            if profile.id == self._active_profile_id:
                return profile
        # Guards against a corrupted active id rather than a state that
        # should ever occur -- add_profile/remove_profile keep it in sync.
        return self._profiles[0]

    def profile_is_dock_local(self, profile_id: str) -> bool:
        """True for a custom (non-builtin) Local card -- one whose tab shows
        only while its owner dock has focus, so it is the kind of card the
        per-dock active memory exists for."""
        profile = self.profile_by_id(profile_id)
        return profile is not None and not profile.builtin and profile.scope == "local"

    def visible_profiles(self) -> List[FilterProfile]:
        """The profiles whose tabs show for the focused dock, in tab order
        (§1.37): the two builtins, then every custom Global card, then only
        those custom Local cards owned by the focused dock. A custom Local
        card whose owner_dock_id is some other dock is simply absent from the
        bar until that dock has focus again."""
        builtins = [p for p in self._profiles if p.builtin]
        custom_global = [p for p in self._profiles if not p.builtin and p.scope == "global"]
        custom_local = [
            p for p in self._profiles
            if not p.builtin and p.scope == "local" and p.owner_dock_id == self._current_dock_id
        ]
        return builtins + custom_global + custom_local

    # ---- mutation ----------------------------------------------------------

    def add_profile(self, name: str, scope: str = "local", builtin: bool = False,
                     profile_id: Optional[str] = None,
                     owner_dock_id: Any = OWNER_FROM_FOCUS) -> FilterProfile:
        """Appends a new profile and registers its scope with the selection
        store. Does not activate it and does not tell the project -- the
        building block of add, duplicate and a restore."""
        # A custom "local" card is owned by the dock in focus when it is
        # created (§1.37) -- only for tab visibility, the checked state stays
        # keyed by (profile, dock). A builtin or a "global" card has no
        # owner; a restore passes owner_dock_id explicitly (including None
        # for a pre-§1.37 save).
        if owner_dock_id is OWNER_FROM_FOCUS:
            owner_dock_id = self._current_dock_id if (not builtin and scope == "local") else None
        kwargs: Dict[str, Any] = dict(name=name, scope=scope, builtin=builtin, owner_dock_id=owner_dock_id)
        if profile_id is not None:
            kwargs["id"] = profile_id
        profile = FilterProfile(**kwargs)
        self._profiles.append(profile)
        self._store.set_scope(profile.id, profile.scope)
        return profile

    def set_active_profile_id(self, profile_id: str) -> bool:
        """Points the active pointer at `profile_id`; no-op (returns False)
        if it names no known profile. Pure pointer update -- FilterPanel's
        _activate_profile wraps this with the Qt-side effects (checkbox
        state, the active_profile_focus_changed signal)."""
        if self.profile_by_id(profile_id) is None:
            return False
        self._active_profile_id = profile_id
        return True

    def set_current_dock_id(self, dock_id: Optional[str]) -> Optional[str]:
        """Records the dock that just gained focus, remembering the
        previously-focused dock's active profile before moving on. Returns
        the dock that was left (or None if `dock_id` was already current, or
        there was no dock in focus before) -- the caller does not need it,
        it is only there so a test can observe the memory write happened."""
        if dock_id == self._current_dock_id:
            return None
        leaving = self._current_dock_id
        if leaving is not None and self._active_profile_id is not None:
            self._active_card_by_dock[leaving] = self._active_profile_id
        self._current_dock_id = dock_id
        return leaving

    def resolve_active_for_focused_dock(self) -> Optional[str]:
        """Picks the active card for the dock that just gained focus (ADR
        §1.37, ticket #66): a remembered custom Local card owned by this dock
        wins -- that is the click the user should not have to redo.
        Otherwise the app-wide active card stays if it is visible here; if it
        is not (a custom Local card owned by the dock just left, or one that
        has since been deleted), fall back to the "Local" builtin. Returns
        the profile id FilterPanel should activate, or None if the current
        active profile should simply stay active."""
        visible_ids = {p.id for p in self.visible_profiles()}
        remembered = (self._active_card_by_dock.get(self._current_dock_id)
                      if self._current_dock_id is not None else None)
        if (remembered is not None and remembered in visible_ids
                and self.profile_is_dock_local(remembered)):
            target = remembered
        elif self._active_profile_id in visible_ids:
            return None
        else:
            target = BUILTIN_LOCAL_ID
        return target if target != self._active_profile_id else None

    def prune_active_card_memory(self) -> None:
        """Drops dict entries pointing at a card that no longer exists --
        called after a profile or a dock's cards are removed."""
        self._active_card_by_dock = {
            dock_id: profile_id
            for dock_id, profile_id in self._active_card_by_dock.items()
            if self.profile_by_id(profile_id) is not None
        }

    def _drop_card(self, card_id: str) -> bool:
        """Takes one custom card out of the list, its checked values and
        offerings with it. Returns whether it was the active card -- the
        caller then falls back to the "Local" builtin."""
        was_active = self._active_profile_id == card_id
        self._profiles = [p for p in self._profiles if p.id != card_id]
        self._store.forget_profile(card_id)
        self.prune_active_card_memory()
        if was_active:
            self._active_profile_id = BUILTIN_LOCAL_ID
        return was_active

    def _drop_owned_local_cards(self, is_orphan: Callable[[Optional[str]], bool]) -> CardChange:
        """Drops every custom Local card whose owner_dock_id satisfies
        `is_orphan` -- the shared step of forget_graph and prune_orphans,
        which differ only in that predicate. Does not tell the project."""
        doomed = [
            p.id for p in self._profiles
            if not p.builtin and p.scope == "local" and is_orphan(p.owner_dock_id)
        ]
        fell_back = False
        for card_id in doomed:
            fell_back = self._drop_card(card_id) or fell_back
        return CardChange(changed=bool(doomed), active_changed=fell_back)

    def _tell_project(self, *, is_change: bool = True) -> None:
        """Hands the custom cards to the project, which records them and
        forgets the configuration of every card no longer among them (#1153,
        ADR filter-card §1.369). Every word that changes the list ends here."""
        self._project.set_filter_profiles(self.serialize_profile_identities(), is_change=is_change)

    # ---- a card's lifecycle: one word per user action ---------------------

    def add(self, name: str) -> CardChange:
        """A new custom Local card owned by the focused graph, made active --
        the "+" button. Refused while no graph has focus: there is no graph
        to own it (§1.37)."""
        if self._current_dock_id is None:
            return NO_CHANGE
        card = self.add_profile(name, scope="local")
        self._active_profile_id = card.id
        self._tell_project()
        return CardChange(changed=True, active_changed=True)

    def duplicate(self, card_id: str) -> CardChange:
        """A copy of `card_id` -- its scope, checked values and configuration
        -- made active; the tab bar's "Duplicate" (ticket #47). The copy is
        never builtin, even when the source is.

        The configuration is in the project before the copy turns active:
        the redraw an activation triggers must read the copied card, not
        derive a default one. A never-configured source has nothing stored;
        the copy derives the same default from its scope and graph."""
        source = self.profile_by_id(card_id)
        if source is None:
            return NO_CHANGE
        card = self.add_profile(f"{source.name} copy", scope=source.scope)
        self._store.copy_selections(card_id, card.id)
        stored = self._project.filter_card_by_id(card_id)
        if stored is not None:
            self._project.put_filter_card(duplicate_card_config(stored, new_id=card.id))
        self._tell_project()
        self._active_profile_id = card.id
        return CardChange(changed=True, active_changed=True)

    def remove(self, card_id: str) -> CardChange:
        """Deletes a custom card with its checked values and configuration.
        Refuses either builtin -- "Global" and "Local" always exist. Removing
        the active card falls back to the "Local" builtin specifically, not
        just "whatever is first": it is always there to land on."""
        card = self.profile_by_id(card_id)
        if card is None or card.builtin:
            return NO_CHANGE
        was_active = self._drop_card(card_id)
        self._tell_project()
        return CardChange(changed=True, active_changed=was_active)

    def rename(self, card_id: str, name: str) -> CardChange:
        """Renames a card; a blank name is refused."""
        name = name.strip()
        card = self.profile_by_id(card_id)
        if card is None or not name:
            return NO_CHANGE
        card.name = name
        self._tell_project()
        return CardChange(changed=True)

    def set_scope(self, card_id: str, scope: str) -> CardChange:
        """Flips a custom card's scope -- "Make Global"/"Make Local". Its
        checked values move to the new storage, keyed by the focused graph,
        rather than starting over empty, so a flip never looks like it
        discarded a pick. Refused for an unknown card, a builtin, a scope
        that already matches, or "Make Local" with no graph in focus (no
        graph to own it, §1.37).

        `active_changed` is set when the flipped card is the active one: its
        facets now come from the other universe (Global vs Local), so the
        focused graph needs the redraw a tab click gets."""
        card = self.profile_by_id(card_id)
        if card is None or card.builtin or card.scope == scope:
            return NO_CHANGE
        if scope == "local" and self._current_dock_id is None:
            return NO_CHANGE
        # migrate_scope carries the checked state and the offering together
        # -- the flipped card must not keep a mask's checked
        # values while forgetting which of them were ever on offer (§1.56).
        self._store.migrate_scope(card_id, scope, self._current_dock_id)
        card.scope = scope
        # "Make Global" -> visible everywhere; "Make Local" re-homes the card
        # under whichever dock is focused now, with no memory of a prior
        # owner (§1.37).
        card.owner_dock_id = self._current_dock_id if scope == "local" else None
        self._tell_project()
        return CardChange(changed=True, active_changed=card_id == self._active_profile_id)

    def forget_graph(self, dock_id: str, *, is_change: bool) -> CardChange:
        """The graph `dock_id` closed: its custom Local cards go with it
        (§1.37), and so does its active-card memory. A user's close
        (`is_change`) tells the project like a delete does, so the project
        forgets the cards and their configuration too (#1153). A project
        swap's close does not touch the project at all: those cards belong
        to the outgoing project (#640)."""
        change = self._drop_owned_local_cards(lambda owner: owner == dock_id)
        self._active_card_by_dock.pop(dock_id, None)
        if change.changed and is_change:
            self._tell_project()
        return change

    def prune_orphans(self, open_dock_ids: Set[str]) -> CardChange:
        """Drops custom Local cards whose owner graph is not among
        `open_dock_ids` -- once, after a project's workspace is restored. A
        restored graph takes back its saved id (§1.94) -- one whose channels
        are all missing too (dock §1.413 b.4) --, so only a card whose graph
        was not saved or whose record is corrupt is discarded (§1.37). The project then
        forgets every configuration no card owns, which also tidies an older
        project (#1153) -- no edit of the user's, so it stays clean."""
        open_ids = set(open_dock_ids)
        change = self._drop_owned_local_cards(lambda owner: owner not in open_ids)
        self._tell_project(is_change=False)
        return change

    # ---- persisting/restoring profiles (T5) --------------------------------

    def reset_to_builtins(self) -> None:
        """Back to the state __init__ leaves: only the two builtins,
        nothing checked, the Local builtin active, no per-dock memory. Run on
        every project swap before a saved state is restored (issue #372) --
        the cards and picks belong to the outgoing project, so a project with
        nothing saved must not inherit them. Leaves which dock has focus alone:
        that is the workspace's, not the project's."""
        for profile in self._profiles:
            if not profile.builtin:
                self._store.forget_profile(profile.id)
        self._profiles = [p for p in self._profiles if p.builtin]
        self._store.clear_selections()
        self._active_card_by_dock = {}
        self._active_profile_id = BUILTIN_LOCAL_ID

    def serialize_profile_identities(self) -> List[dict]:
        """Custom profiles' identity only, JSON-safe -- the two builtins are
        recreated fresh by __init__ every time rather than
        round-tripped, since their identity (id, name, scope) never changes.
        No selection here: a Global profile's content comes from
        FilterSelectionStore.export_global_selections(), a Local one's from
        whichever TabSpec holds it."""
        return [
            {"id": p.id, "name": p.name, "scope": p.scope, "owner_dock_id": p.owner_dock_id}
            for p in self._profiles if not p.builtin
        ]

    def restore_profile_identities(self, raw_profiles: List[dict]) -> None:
        """Adds back the custom profiles (identity only) from a saved list
        (gui.handlers.filter_routing.restore_filter_state, called once
        right after a project opens -- never on an ordinary refresh)
        alongside the two builtins __init__ always creates. No-op
        if nothing was saved. Call before
        FilterSelectionStore.import_global_selections() /
        import_local_selections_for_dock(): both need the profile to already
        exist to key into."""
        for raw in raw_profiles:
            self.add_profile(raw["name"], scope=raw.get("scope", "local"),
                             profile_id=raw.get("id"), owner_dock_id=raw.get("owner_dock_id"))

    def resolve_restore_target(self, profile_id: Optional[str]) -> str:
        """Which profile id to activate for a restored `profile_id` --
        falling back to the Local builtin when it names no known profile (an
        older save's differently-shaped pointer, or simply nothing saved).
        Call after restore_profile_identities() so custom profiles are
        already registered."""
        if profile_id is None or self.profile_by_id(profile_id) is None:
            return BUILTIN_LOCAL_ID
        return profile_id


@dataclass(frozen=True)
class FilterStateSnapshot:
    """The Filter panel's Global content and switches, as read back from a
    project's view_state (ticket #178) -- the card list itself is Work and
    saved apart, in NVHProject.filter_profiles. What
    gui.handlers.filter_routing.restore_filter_state hands to the
    panel's own restore calls, and what its two checkbox writes (Data Pool
    filtering, Show all) read directly rather than through this class, since
    writing a checkbox without emitting is Qt glue that stays in gui/."""
    global_selections: Dict[str, dict]
    active_profile_id: Optional[str]
    filter_data_pool: bool
    show_all: bool


def build_filter_state_snapshot(*, filter_data_pool: bool, show_all: bool,
                                 global_selections: Dict[str, dict],
                                 active_profile_id: Optional[str]) -> dict:
    """The JSON-safe dict gui.handlers.filter_routing._persist_filter_state
    hands to ProjectSession.set_filter_state (ticket #178) --
    the panel's Local content is not in here at all, it travels on each
    dock's own TabSpec instead (see FilterStateSnapshot)."""
    return {
        "filter_data_pool": filter_data_pool,
        "show_all": show_all,
        "global_selections": global_selections,
        "active_profile_id": active_profile_id,
    }


def read_filter_state_snapshot(saved: dict) -> FilterStateSnapshot:
    """Inverse of build_filter_state_snapshot() -- a missing key restores as
    empty/False, so a partial save still loads onto clean builtins instead of
    crashing (ticket #178)."""
    return FilterStateSnapshot(
        global_selections=saved.get("global_selections", {}),
        active_profile_id=saved.get("active_profile_id"),
        filter_data_pool=bool(saved.get("filter_data_pool", False)),
        show_all=bool(saved.get("show_all", False)),
    )
