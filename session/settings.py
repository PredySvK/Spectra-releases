"""
settings -- the one Settings store: the application settings' only read and write path.

`SettingsStore` holds the value of every key in `core.settings`, writes a change
to the `SettingsStorage` it was given and tells its subscribers what actually
changed. Qt-free: the QSettings storage lives in app_context.py,
tests use an in-memory one.

What does not belong here: labels and pages (view_models/settings), what a
change sets off in the open window (gui/handlers/window_settings.py).
"""

import json
from typing import Any, Callable, Iterable, Protocol

from core.legend_config import LegendConfig
from core.settings import SETTING_DEFINITIONS, resolve_setting_value
from core.units import UnitPreferences

__all__ = [
    "LEGEND_DEFAULT_KEY", "SettingsStorage", "SettingsStore", "UNIT_PREFERENCE_KEYS",
    "build_unit_preferences", "resolve_legend_default", "write_legend_default",
]

# Where the Default legend (Legend Settings' Default column, plot §1.296) is kept in the
# Settings store's storage, as JSON: next to the settings, not one of them.
LEGEND_DEFAULT_KEY = "legend_default_config"

# The settings a UnitPreferences is made of, under the same names: the global
# units, the Display prefix and decimals per row, and the dB references.
UNIT_PREFERENCE_KEYS = tuple(
    f"{part}_{quantity}"
    for part, quantities in (
        ("global_unit", ("acceleration", "pressure", "voltage", "speed")),
        ("prefix", ("acceleration", "pressure", "voltage", "speed", "frequency", "time")),
        ("decimals", ("acceleration", "pressure", "voltage", "speed", "frequency", "time")),
        ("db_reference", ("acceleration", "pressure", "voltage")),
    )
    for quantity in quantities
)


class SettingsStorage(Protocol):
    """Where the values are kept; ``read`` gives None for an absent key."""

    def read(self, key: str) -> object | None: ...

    def write(self, key: str, value: object) -> None: ...

    def remove(self, key: str) -> None: ...

    def sync(self) -> None:
        """Write what is pending and read what another writer stored since."""
        ...


class SettingsStore:
    """Every application setting, coerced; read once from the storage, then kept in step with it."""

    def __init__(self, storage: SettingsStorage):
        self.storage = storage
        self._values = {key: resolve_setting_value(key, storage.read(key)) for key in SETTING_DEFINITIONS}
        self._subscribers: list[Callable[[dict[str, Any]], None]] = []

    def value(self, key: str) -> Any:
        return self._values[key]

    def apply(self, changes: dict[str, Any]) -> dict[str, Any]:
        """Write the values that differ after coercion and return them; an unknown key raises KeyError."""
        coerced = {key: resolve_setting_value(key, value) for key, value in changes.items()}
        changed = {key: value for key, value in coerced.items() if value != self._values[key]}
        for key, value in changed.items():
            self.storage.write(key, value)
        self._values.update(changed)
        self._notify(changed)
        return changed

    def reset(self) -> dict[str, Any]:
        """Remove every setting from the storage; all of them are reported, now at their defaults."""
        for key in SETTING_DEFINITIONS:
            self.storage.remove(key)
        self._values = {key: definition.default for key, definition in SETTING_DEFINITIONS.items()}
        changed = dict(self._values)
        self._notify(changed)
        return changed

    def reload(self, keys: Iterable[str] | None = None) -> dict[str, Any]:
        """Read ``keys`` (every setting by default) again from the storage, which another
        process may have written, and return and report the values that changed."""
        self.storage.sync()
        fresh = {key: resolve_setting_value(key, self.storage.read(key))
                 for key in (SETTING_DEFINITIONS if keys is None else keys)}
        changed = {key: value for key, value in fresh.items() if value != self._values[key]}
        self._values.update(changed)
        self._notify(changed)
        return changed

    def subscribe(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Call ``callback`` with the changed values after every apply or reset that changed any."""
        self._subscribers.append(callback)

    def _notify(self, changed: dict[str, Any]) -> None:
        if changed:
            for callback in self._subscribers:
                callback(changed)


def build_unit_preferences(store: SettingsStore, x_axis_unit: str) -> UnitPreferences:
    """
    The user's display units as one snapshot: the global units, Display
    prefix, decimals and dB references of ``store``, and ``x_axis_unit``,
    which is the open project's (issue #459). The one way a window and the
    Agent tools make it, so both show a curve in the same unit.
    """
    values = {key: store.value(key) for key in UNIT_PREFERENCE_KEYS}
    return UnitPreferences(
        **{key.removeprefix("global_unit_"): value for key, value in values.items()},
        x_axis_unit=x_axis_unit,
    )


def resolve_legend_default(store: SettingsStore) -> LegendConfig:
    """The Default legend every new graph starts with (plot §1.296), as stored in ``store``'s
    storage; the factory legend if absent or unreadable. The one way a window and a graph
    drawn without one read it."""
    try:
        return LegendConfig.from_dict(json.loads(str(store.storage.read(LEGEND_DEFAULT_KEY) or "")))
    except (ValueError, AttributeError, TypeError):
        return LegendConfig()


def write_legend_default(store: SettingsStore, config: LegendConfig) -> None:
    """Keep ``config`` as the Default legend in ``store``'s storage, for every later start."""
    store.storage.write(LEGEND_DEFAULT_KEY, json.dumps(config.to_dict()))
