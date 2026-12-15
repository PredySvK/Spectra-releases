"""
UI floor: how to draw it and what to ask the human.

Qt widgets, dialogs, docks, the ribbon and the window shell. `main_window`
assembles the window; `handlers/` hold the window's commands; `workspace/` is
the central graph tabs; `file_explorer/`, `filter_panel/` and `bottom_panels/`
are the docks around it. Only gui/ imports Qt -- decisions that need no Qt live
a floor lower (orchestration/, view_models/, session/, selection/).

Most gui/ packages predate the facade convention and have no `__all__`:
import the module you need directly.
"""
