"""
The open project's channel_pairing.xlsx read, off the GUI thread (#513).

`run_channel_pairing_read` reads the workbook beside the open project on the
job runner and hands `(pairs, warnings)` back only while the same project is
still open. Two commands read it: opening a project and opening the Metadata
Schema Editor (§1.410).

What does not belong here: the workbook format and the read itself
(io_modules/channel_pairing), the pairs as project state (session/), what a
command does with them (gui/handlers).
"""

from ._channel_pairing_read import run_channel_pairing_read

__all__ = [
    "run_channel_pairing_read",
]
