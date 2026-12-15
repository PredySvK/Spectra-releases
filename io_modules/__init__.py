"""
I/O floor: how data gets from and to disk or a device, and in what format.

Measurement readers (`reader_*`, `measurement_files`, `metadata_parser`), the
project file (`project_store`), the Result cache (`result_cache/`), channel
data access (`data_accessor`), atomic writes, and the wire formats of the
running-window marker, project claim and MCP binding. A package component here
is entered through its facade `__init__.py`; a single-module component is its
own facade.

What does not belong here: what project is currently open (session/), which
curves are relevant (selection/), the maths (signal_processing/), or Qt.
"""
