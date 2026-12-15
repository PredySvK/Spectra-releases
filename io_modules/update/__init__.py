"""Public release reading and Update offer decisions.

`is_server_running` tells whether a spectra-mcp.exe runs, so the Update offer
can say that installing interrupts the Agent's connection (mcp-gui-host §1.361 b.8).
"""

from ._update_offer import UpdateOffer, resolve_update_offer
from ._release import read_latest_release
from ._installer import (write_empty_installer, is_installed_windows_app, write_installer,
                         remove_installer, run_installer)
from ._running_server import is_server_running

__all__ = ["UpdateOffer", "resolve_update_offer", "read_latest_release",
           "write_empty_installer", "is_installed_windows_app", "write_installer", "remove_installer", "run_installer",
           "is_server_running"]
