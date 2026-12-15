# =====================================================================
# FILE: gui/settings_storage.py
# =====================================================================
"""
The Settings store's storage: the shared QSettings group.

Its own small module so that a process without the window -- main.py before
the window exists, the headless MCP host -- builds the Settings store without
importing app_context (mcp-server §1.351).
"""

from PySide6.QtCore import QSettings

from core.app_metadata import SETTINGS_ORGANIZATION, SETTINGS_ROOT, SETTINGS_SHARED
from orchestration.dsp_parameters import CurrentDspParameters
from session.settings import SettingsStore


class QSettingsStorage:
    """The Settings store's storage: the shared QSettings group."""

    def __init__(self, settings: QSettings):
        self._settings = settings

    def read(self, key: str):
        return self._settings.value(key)

    def write(self, key: str, value) -> None:
        self._settings.setValue(key, value)

    def remove(self, key: str) -> None:
        self._settings.remove(key)

    def sync(self) -> None:
        self._settings.sync()


def build_settings_store() -> SettingsStore:
    """A Settings store over the shared QSettings group, for a process that has no window (yet)."""
    return SettingsStore(QSettingsStorage(QSettings(SETTINGS_ORGANIZATION, SETTINGS_SHARED)))


def build_dsp_parameters(log=lambda _line: None) -> CurrentDspParameters:
    """
    The Current DSP parameters over the window's own QSettings (the Root group
    and the Settings store), for a process that has no window (mcp-project §1.358).
    """
    return CurrentDspParameters(QSettingsStorage(QSettings(SETTINGS_ORGANIZATION, SETTINGS_ROOT)),
                                build_settings_store(), log=log)
