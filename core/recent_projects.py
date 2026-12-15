# core/recent_projects.py
"""
The recent-projects list as data: one entry per project the user has opened.

Here in core/ because it is pure structure -- no filesystem, no clock, no Qt.
The list is stored in QSettings by the application shell (app_context), shown in
the Project ribbon and on the Welcome screen; all three go through this model so
a bare list of path strings never creeps back in.

`last_opened` is a UTC ISO-8601 string supplied by the caller (see ADR: clocks
live in the shell, not the data). `identity` is the project's identity
(`io_modules.project_store.project_identity`, #1144), also supplied by the
caller: worked out once while the project is open and stored with the row, so
de-duplicating never asks a network share that may be unreachable by now
(#412).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import List, Optional

# How many entries the list keeps.
RECENT_PROJECT_LIMIT = 10


@dataclass(frozen=True)
class RecentProject:
    path: str
    last_opened: str = ""  # UTC ISO-8601, or "" when unknown
    identity: str = ""  # project_identity of `path`, or "" for a row stored before #1144

    @property
    def display_name(self) -> str:
        """The project's name without folder or extension -- what a person calls it."""
        base = os.path.basename(self.path.rstrip("/\\"))
        stem, _ext = os.path.splitext(base)
        return stem or base or self.path

    @property
    def key(self) -> str:
        """What a duplicate is recognised by: the identity, or the spelled path for an old row."""
        return self.identity or os.path.normcase(os.path.abspath(self.path))

    def to_entry(self) -> dict:
        return {"path": self.path, "last_opened": self.last_opened, "identity": self.identity}

    @classmethod
    def from_entry(cls, entry) -> Optional["RecentProject"]:
        if isinstance(entry, dict) and entry.get("path"):
            return cls(path=str(entry["path"]), last_opened=str(entry.get("last_opened", "")),
                       identity=str(entry.get("identity", "")))
        return None


def parse_recent(raw) -> List[RecentProject]:
    """
    Reads the stored JSON string into a list of entries.

    Anything unparseable -- wrong type, broken JSON, not a list -- comes back
    empty rather than raising: a corrupt setting must not stop the app opening.
    """
    if not raw:
        return []
    try:
        stored = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(stored, list):
        return []

    out: List[RecentProject] = []
    for entry in stored:
        parsed = RecentProject.from_entry(entry)
        if parsed is not None:
            out.append(parsed)
    return out


def serialize_recent(entries: List[RecentProject]) -> str:
    return json.dumps([e.to_entry() for e in entries[:RECENT_PROJECT_LIMIT]])


def promote(entries: List[RecentProject], path: str, now: str, identity: str) -> List[RecentProject]:
    """
    Returns the list with `path` moved to the front, stamped `now`.

    De-duplicated by `identity` (the project's identity), so reopening a
    project the user already has -- in another case, or through a mapped drive
    rather than its UNC path -- does not leave a second row for it. The row
    keeps the path as the user opened it, the way they know it.
    """
    if not path:
        return list(entries)
    remaining = [e for e in entries if e.key != identity]
    return [RecentProject(path=os.path.abspath(path), last_opened=now, identity=identity)] + remaining
