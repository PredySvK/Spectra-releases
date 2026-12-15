"""`OpenTabChannels`: the open tabs' channels, for what reaches all of them at once."""

from typing import Callable, Iterable, Optional

from orchestration.tab_cache import TabCacheFiles
from orchestration.tab_channels._tab_channels import TabChannels
from view_models.plot import MovedRuns


class OpenTabChannels:
    """
    The `TabChannels` of every open tab, with the `TabCacheFiles` that names
    their Tab cache files.

    Ports: `open_tabs()` gives the `TabChannels` of the tabs open now -- the
    workspace reads them off its tab widget, so a tab is in here exactly
    while it is open. `bring_back(paths)` computes again what the open tabs
    hold but miss of those files (dock §1.413 b.4).
    """

    def __init__(self, *, open_tabs: Callable[[], Iterable[TabChannels]],
                 tab_cache_files: TabCacheFiles,
                 bring_back: Optional[Callable[[Iterable[str]], None]] = None):
        self._open_tabs = open_tabs
        self._tab_cache_files = tab_cache_files
        self._bring_back = bring_back

    def files_returned(self, paths: Iterable[str]) -> None:
        """Files of the Data Pool are readable again -- Locate, a scan, a
        Missing measurement found on disk again: the open tabs' missing
        channels of them are computed again, by themselves (dock §1.413 b.4).
        A missing result set is not: its h5 is the project's, not the Data
        Pool's (dock §1.413, "Ako to nakoniec dopadlo")."""
        paths = [path for path in paths if path]
        if paths and self._bring_back is not None:
            self._bring_back(paths)

    def apply_moved_runs(self, moved: MovedRuns) -> None:
        """
        Files of the project that moved -- Locate, a rename the index pass
        followed (`IntegrateResult.moved_runs`): every open tab's channels of
        such a file name the run where it sits now, and so do their Tab cache
        files, so a Refresh recomputes them from it and a Save keeps them
       . Nothing is recomputed.
        """
        if not moved:
            return
        for tab in self._open_tabs():
            tab.apply_moved_runs(moved)
        self._tab_cache_files.apply_moved_runs(moved)
