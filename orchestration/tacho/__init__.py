"""
Tacho reading for the orchestration floor.

Orchestration floor: in what order things run. Tacho reads the one tacho a
computation tracks against -- the named one, else the file's own by the rule in
selection/tacho -- so a live compute, a batch and the benchmark
read it alike: a tacho that does not read fails the read, never quietly
handing over the next one.

What does not belong here: which channel is the tacho (selection/tacho), the
tacho a view already holds and the per-file tracking scratch (their callers),
the file formats (io_modules/), Qt.
"""

from ._tacho import read_tacho

__all__ = ["read_tacho"]
