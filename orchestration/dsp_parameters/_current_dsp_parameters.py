"""The Current DSP parameters store -- see the component facade."""

import dataclasses
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from core.dsp_configs import allows_format
from core.settings import SETTING_DEFINITIONS
from core.tacho_cleaning import TACHO_CLEANING_PARAMS, TachoCleaning, resolve_tacho_cleaning
from session.settings import SettingsStorage, SettingsStore
from view_models.analysis_kinds import (
    ANALYSIS_ORDERS,
    ANALYSIS_OVERALL_LEVEL,
    ANALYSIS_SPECTROGRAM,
    ANALYSIS_SPECTRUM,
    F_STOP_GAP,
    FIELD_CHOICE,
    FIELD_NUMBER,
    TRACKING_RANGE_FIELDS,
    DspChoices,
    RibbonDspField,
    resolve_dsp_choices,
    resolve_ribbon_dsp_fields,
)
from view_models.number_text import parse_orders_text

# The Analysis kinds with a DSP ribbon tab, in ribbon order.
DSP_ANALYSIS_KINDS: Tuple[str, ...] = (
    ANALYSIS_SPECTRUM, ANALYSIS_SPECTROGRAM, ANALYSIS_ORDERS, ANALYSIS_OVERALL_LEVEL)

Subscriber = Callable[[Dict[str, Any]], None]


class CurrentDspParameters:
    """
    What a click computes with now: every DSP ribbon tab's saved values (in
    `storage`, keyed by the ribbon DSP field keys) and the Tacho cleaning of
    Settings (in `settings_store`).

    Values are in the form the ribbon shows and QSettings keeps them (a label,
    bool, float, str or "" for an auto Tracking range bound) and are read from
    the storage once, at the first read; `reload` reads them again. Every change
    is written and synced at once, so another process reads it straight away,
    and subscribers hear `{key: new value}` of what changed -- the ribbon field
    key, or the setting name for Tacho cleaning.
    """

    def __init__(self, storage: SettingsStorage, settings_store: SettingsStore,
                 log: Callable[[str], None] = lambda _line: None):
        self.storage = storage
        self.settings_store = settings_store
        self._log = log
        self._values: Optional[Dict[str, Any]] = None
        self._subscribers: List[Subscriber] = []

    # ---- reading -------------------------------------------------------------

    def value(self, analysis_kind: str, name: str) -> Any:
        """Ribbon field `name` of `analysis_kind`'s tab as its control shows it."""
        return self._loaded()[_field(analysis_kind, name).key]

    @property
    def tacho_cleaning(self) -> TachoCleaning:
        """The Tacho cleaning of Settings a tracked computation runs with."""
        return resolve_tacho_cleaning(
            {name: self.settings_store.value(name) for name in TACHO_CLEANING_PARAMS})

    def snapshot(self) -> "DspParametersSnapshot":
        """The values as they are now; a later write or `reload` does not reach the snapshot."""
        return DspParametersSnapshot(dict(self._loaded()), self.tacho_cleaning)

    def resolve_tracking_range(self, analysis_kind: str, tracking_mode: str
                               ) -> Tuple[Optional[float], Optional[float]]:
        """The saved Tracking range of `tracking_mode`, None for auto; a minimum at or
        above its maximum cannot be computed and reads as auto at both ends."""
        return self.snapshot().resolve_tracking_range(analysis_kind, tracking_mode)

    def resolve_tracking_mode(self, analysis_kind: str) -> str:
        """The tracking mode the tab shows; an analysis without Free Run tracks by rpm."""
        return self.snapshot().resolve_tracking_mode(analysis_kind)

    def build_config(self, analysis_kind: str, overrides: Optional[Mapping[str, Any]] = None, *,
                     from_defaults: bool = False) -> Any:
        """The DSP config `analysis_kind` computes with now: `DspParametersSnapshot.build_config`."""
        return self.snapshot().build_config(analysis_kind, overrides, from_defaults=from_defaults)

    def resolve_unused(self, analysis_kind: str, overrides: Mapping[str, Any], *,
                       from_defaults: bool = False) -> List[str]:
        """The names in `overrides` the config would not read now: `DspParametersSnapshot.resolve_unused`."""
        return self.snapshot().resolve_unused(analysis_kind, overrides, from_defaults=from_defaults)

    # ---- writing -------------------------------------------------------------

    def apply(self, analysis_kind: str, changes: Mapping[str, Any]) -> Dict[str, Any]:
        """
        Write ribbon fields `{name: value}` of `analysis_kind` (each one, so the last
        write wins) and return `{key: value}` of those that changed. An unknown name or a value its field cannot hold
        raises ValueError naming what is offered, and nothing is written.
        """
        shown = _resolve_shown(analysis_kind, changes)
        return self._write({_field(analysis_kind, name).key: value for name, value in shown.items()})

    def reset(self, analysis_kind: str) -> Dict[str, Any]:
        """Every ribbon field of `analysis_kind`, each tracking mode's included, back
        to its DSP Default; returns `{key: value}` of those that changed."""
        return self._write({field.key: field.default for field in resolve_ribbon_dsp_fields(analysis_kind)})

    def apply_tacho_cleaning(self, changes: Mapping[str, Any]) -> Dict[str, Any]:
        """Write Tacho cleaning values `{setting: value}` through the Settings store
        and return what changed; any other setting, or a value the setting cannot
        hold, raises ValueError and nothing is written."""
        unknown = sorted(set(changes) - set(TACHO_CLEANING_PARAMS))
        if unknown:
            raise ValueError(f"{', '.join(unknown)} is not Tacho cleaning; "
                             f"offered: {', '.join(TACHO_CLEANING_PARAMS)}")
        coerced: Dict[str, Any] = {}
        for name, value in changes.items():
            try:
                coerced[name] = SETTING_DEFINITIONS[name].coerce(value)
            except (ValueError, TypeError):
                raise ValueError(f"{name} cannot be {value!r}") from None
        changed = self.settings_store.apply(coerced)
        if changed:
            self.settings_store.storage.sync()
        self._notify(changed)
        return changed

    def reload(self) -> Dict[str, Any]:
        """Read every value again from the storages, which another process may have
        written; returns and reports `{key: value}` of what changed."""
        self.storage.sync()
        changed: Dict[str, Any] = {}
        if self._values is None:
            self._values = self._read_all()
        else:
            fresh = self._read_all()
            changed = {key: value for key, value in fresh.items() if value != self._values[key]}
            self._values.update(changed)
        changed.update(self.settings_store.reload(TACHO_CLEANING_PARAMS))
        self._notify(changed)
        return changed

    def subscribe(self, callback: Subscriber) -> None:
        """Call `callback` with `{key: new value}` after every change, written here or reloaded."""
        self._subscribers.append(callback)

    # ---- inside --------------------------------------------------------------

    def _loaded(self) -> Dict[str, Any]:
        if self._values is None:
            self._values = self._read_all()
        return self._values

    def _read_all(self) -> Dict[str, Any]:
        return {field.key: self._read(field) for field in _all_fields()}

    def _read(self, field: RibbonDspField) -> Any:
        """
        `field`'s saved value as its control shows it. The one rule for a saved
        value no control can show (a label the list no longer offers, an
        unreadable flag or number): it falls back to the default, is rewritten
        and a WARNING is logged. A number outside its limits is brought within
        them and rewritten.
        """
        saved = self.storage.read(field.key)
        if saved is None:
            return field.default
        shown = field.resolve_saved(saved)
        if shown is None:
            reason = "is no longer offered" if field.kind == FIELD_CHOICE else "is not a valid value"
            self._log(f"WARNING: saved ribbon setting {field.key} '{saved}' {reason}; "
                      f"using '{field.default}'.")
            self.storage.write(field.key, field.default)
            return field.default
        if field.kind == FIELD_NUMBER and shown != float(saved):
            self.storage.write(field.key, shown)
        return shown

    def _write(self, values: Mapping[str, Any]) -> Dict[str, Any]:
        current = self._loaded()
        changed = {key: value for key, value in values.items() if current[key] != value}
        # Every value is written, not only the changed ones: another process may
        # have saved something else under a key this store still holds as is.
        for key, value in values.items():
            self.storage.write(key, value)
        if values:
            self.storage.sync()
        current.update(changed)
        self._notify(changed)
        return changed

    def _notify(self, changed: Dict[str, Any]) -> None:
        if changed:
            for callback in list(self._subscribers):
                callback(dict(changed))


@dataclasses.dataclass(frozen=True)
class DspParametersSnapshot:
    """
    The Current DSP parameters as read at one moment: every ribbon field's
    shown value by its key (`values`) and the Tacho cleaning. What is written
    or reloaded later does not reach it, so one Agent call computes all its
    Result sets with the same parameters (mcp-tools §1.389).
    """

    values: Mapping[str, Any]
    tacho_cleaning: TachoCleaning

    def value(self, analysis_kind: str, name: str) -> Any:
        """Ribbon field `name` of `analysis_kind`'s tab as its control showed it."""
        return self.values[_field(analysis_kind, name).key]

    def resolve_tracking_range(self, analysis_kind: str, tracking_mode: str
                               ) -> Tuple[Optional[float], Optional[float]]:
        """The saved Tracking range of `tracking_mode`, None for auto; a minimum at or
        above its maximum cannot be computed and reads as auto at both ends."""
        return _resolve_tracking_range(self._reader(analysis_kind), tracking_mode)

    def resolve_tracking_mode(self, analysis_kind: str) -> str:
        """The tracking mode the tab shows; an analysis without Free Run tracks by rpm."""
        return _resolve_tracking_mode(analysis_kind, self._reader(analysis_kind))

    def build_config(self, analysis_kind: str, overrides: Optional[Mapping[str, Any]] = None, *,
                     from_defaults: bool = False) -> Any:
        """
        The DSP config `analysis_kind` computes with: the saved values the way its
        ribbon tab reads them, a tracked kind's with the shown tracking mode's step
        and Tracking range and with the Tacho cleaning of Settings.

        `overrides` -- ribbon fields `{name: value}` as `apply` takes them -- stand
        in for the saved values in this one config and are never written (an
        Agent's computation, mcp-project §1.358 point 1). An unknown name or a
        value its field cannot hold raises ValueError naming what is offered.

        `from_defaults`: the DSP Defaults stand in for every saved ribbon value
        (a Report, #1213); the Tacho cleaning of Settings, which is no ribbon
        field, still holds.
        """
        return self._compose(analysis_kind, overrides or {}, from_defaults)[0]

    def resolve_unused(self, analysis_kind: str, overrides: Mapping[str, Any], *,
                       from_defaults: bool = False) -> List[str]:
        """
        The names in `overrides` that `build_config(analysis_kind, overrides,
        from_defaults=from_defaults)` does not read, in their order -- the config
        would hold the same without them. An unknown name or a value its field
        cannot hold raises ValueError as `build_config` does.
        """
        read_names = self._compose(analysis_kind, overrides, from_defaults)[1]
        return [name for name in overrides if name not in read_names]

    def _compose(self, analysis_kind: str, overrides: Mapping[str, Any],
                 from_defaults: bool = False) -> Tuple[Any, Set[str]]:
        """`build_config`'s config and the names of the ribbon fields it was read from."""
        saved = self._reader(analysis_kind, _resolve_shown(analysis_kind, overrides), from_defaults)
        read_names: Set[str] = set()

        def read(name: str) -> Any:
            read_names.add(name)
            return saved(name)

        choices = resolve_dsp_choices(analysis_kind)
        dto_fields = {field.name for field in dataclasses.fields(choices.config_cls)}
        mode = _resolve_tracking_mode(analysis_kind, read) if choices.step_rules else None
        # The inactive mode's range stays the DTO's auto; Full Bandwidth has no F max.
        skipped = {name for other, names in TRACKING_RANGE_FIELDS.items() if other != mode
                   for name in names}
        if analysis_kind == ANALYSIS_OVERALL_LEVEL and read("full_bandwidth"):
            skipped.add("f_stop")
        values: Dict[str, Any] = {}
        for field in resolve_ribbon_dsp_fields(analysis_kind):
            if field.name in dto_fields and field.name not in skipped:
                values[field.name] = _resolve_dsp_value(choices, field, read)
        if analysis_kind == ANALYSIS_SPECTRUM and not allows_format(
                values["averaging_type"], values["spectrum_format"]):
            values["averaging_type"] = choices.parameter("averaging_type").default
        if analysis_kind == ANALYSIS_ORDERS:
            values["orders_to_extract"] = parse_orders_text(values["orders_to_extract"])
        if analysis_kind == ANALYSIS_OVERALL_LEVEL:
            values["f_stop"] = (None if "f_stop" in skipped
                                else max(values["f_stop"], values["f_start"] + F_STOP_GAP))
        if mode is not None:
            values["step"] = read(f"step_{mode}")
            values.update(zip(TRACKING_RANGE_FIELDS[mode],
                              _resolve_tracking_range(read, mode), strict=True))
            values.update(self.tacho_cleaning.params)
        return choices.config_cls(**values), read_names

    def _reader(self, analysis_kind: str, shown: Optional[Mapping[str, Any]] = None,
                from_defaults: bool = False) -> Callable[[str], Any]:
        """Reads `analysis_kind`'s field by name: `shown` first, then the saved value or its DSP Default."""
        overrides = dict(shown or {})
        if from_defaults:
            return lambda name: (overrides[name] if name in overrides
                                 else _field(analysis_kind, name).default)
        return lambda name: overrides[name] if name in overrides else self.value(analysis_kind, name)


def _field(analysis_kind: str, name: str) -> RibbonDspField:
    fields = {field.name: field for field in resolve_ribbon_dsp_fields(analysis_kind)}
    try:
        return fields[name]
    except KeyError:
        raise ValueError(f"{analysis_kind!r} has no DSP parameter {name!r}; "
                         f"offered: {', '.join(fields)}") from None


def _resolve_shown(analysis_kind: str, changes: Mapping[str, Any]) -> Dict[str, Any]:
    """`{name: value}` of `analysis_kind`'s ribbon fields as their controls show
    them; an unknown name or a value a field cannot hold raises ValueError."""
    shown: Dict[str, Any] = {}
    for name, value in changes.items():
        field = _field(analysis_kind, name)
        resolved = field.resolve_saved(value)
        if resolved is None:
            offered = (f"; offered: {', '.join(field.choices.labels)}"
                       if field.kind == FIELD_CHOICE else "")
            raise ValueError(f"{name} cannot be {value!r}{offered}")
        shown[name] = resolved
    return shown


def _resolve_tracking_range(read: Callable[[str], Any], tracking_mode: str
                            ) -> Tuple[Optional[float], Optional[float]]:
    low, high = (read(name) for name in TRACKING_RANGE_FIELDS[tracking_mode])
    low = None if low == "" else low
    high = None if high == "" else high
    if low is not None and high is not None and low >= high:
        return None, None
    return low, high


def _resolve_tracking_mode(analysis_kind: str, read: Callable[[str], Any]) -> str:
    choices = resolve_dsp_choices(analysis_kind)
    modes = tuple(mode for mode, _ in choices.step_rules)
    if len(modes) < 2:
        return modes[0]
    return choices.parameter("tracking_mode").resolve_value(read("tracking_mode"))


def _resolve_dsp_value(choices: DspChoices, field: RibbonDspField, read: Callable[[str], Any]) -> Any:
    """The DTO value behind a field's shown value."""
    shown = read(field.name)
    if field.kind == FIELD_CHOICE:
        return field.choices.resolve_value(shown)
    rule = choices.number_rule(field.name) if field.kind == FIELD_NUMBER else None
    return rule.resolve_value(shown) if rule is not None else shown


def _all_fields() -> Iterable[RibbonDspField]:
    for analysis_kind in DSP_ANALYSIS_KINDS:
        yield from resolve_ribbon_dsp_fields(analysis_kind)
