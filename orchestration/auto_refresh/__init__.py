"""
Auto Refresh (#1054): the one app-wide switch that makes a change of an
analysis tab's ribbon parameter recompute the graph in front, as if the user
had pressed Refresh -- and the question, after an auto refresh that took
longer than `SLOW_AUTO_REFRESH_SECONDS`, whether to switch it off.

`AutoRefresh` decides; everything it touches is a port: the switch (a
setting), the graph in front, starting a Refresh, a graph's "don't ask again"
flag and the clock. The question comes back as data (`plan_question`), the
answer goes in through `apply_answer` -- gui/ asks the human.

What does not belong here: the checkbox and the dialog (gui/), how a Refresh
recomputes (live_compute), when a graph's background work has all landed
(dock_tasks).
"""

from orchestration.auto_refresh._auto_refresh import SLOW_AUTO_REFRESH_SECONDS, AutoRefresh, FrontDock

__all__ = ["AutoRefresh", "FrontDock", "SLOW_AUTO_REFRESH_SECONDS"]
