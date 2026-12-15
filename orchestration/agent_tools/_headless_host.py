"""
The headless host's Qt-free part: one open project and its Data Pool, no
window (mcp-server §1.351 b.9, mcp-project §1.356 b.4), and its write rules
(mcp-project §1.355): no lock of its own, the project file re-read before a
call when it changed on disk, saved after every write, and a write dropped
when it cannot be saved.

The router of mcp-gui-host §1.360 in v1: a project whose claim a Spectra
window holds is read from its file and not written (b.5 b); otherwise the
headless host is its writer (b.6).
"""

from typing import Callable, Optional

from core.project_model import NVHProject
from io_modules.measurement_files import file_stamp
from io_modules.project_claim import is_project_claimed
from io_modules.project_store import is_path_taken
from io_modules.running_window import (
    WINDOW_RELOAD_DSP_PARAMETERS,
    run_spectra_window,
    send_window_command,
)
from orchestration.data_pool import (
    IngestAskers,
    IngestOutcome,
    IngestRequest,
    MissingMeasurementCheck,
    PoolIngestUseCase,
)
from orchestration.dsp_parameters import CurrentDspParameters
from orchestration.job_owner import JobOwner, ProjectJobOwner
from orchestration.jobs import JobRunner, SynchronousJobRunner
from orchestration.project_swap import run_project_swap
from session.data_pool import DataPool
from session.project import ProjectSession
from session.settings import SettingsStore

from ._agent_host import PngRenderer, ProjectAccess, ProjectOpening, RunningWindows, WriteKeeping
from ._agent_jobs import After


class LocalRunningWindows:
    """
    The `RunningWindows` of the headless host: the Spectra windows running on
    this machine, reached through a project's claim file (mcp-server §1.364
    b.2), the window command and starting the app on a project.
    """

    def holds_project(self, path: str) -> bool:
        return is_project_claimed(path)

    def start(self, path: str) -> None:
        run_spectra_window(path)

    def send_dsp_parameters_reload(self) -> int:
        return send_window_command(WINDOW_RELOAD_DSP_PARAMETERS)


class HeadlessHost:
    """
    The `AgentHost` of spectra_mcp.py: a `ProjectSession` and a `DataPool`
    that no window shows, opened the way the window opens one.

    `dsp_parameters` are the user's Current DSP parameters, over the same
    QSettings as the window. `runner` is where the Data Pool's work runs: by
    default a `SynchronousJobRunner` on the calling thread, which is the
    host's owning thread, so open_project and the re-read of a changed
    project end within their call. `job_runner` is where every computation
    runs, as a job of its core's register (mcp-server §1.359): spectra_mcp.py
    gives a `BackgroundJobRunner`, so the owning thread stays free to answer
    `job`; by default `runner`. `after` is the host's clock the jobs wait by
    and confirm tokens lapse by (mcp-project §1.355 b.4).
    `log` writes a line of the server log at `log_path`.
    `read_folder` replaces the folder scan for a test, and `windows` the
    running Spectra windows (`LocalRunningWindows`, mcp-server §1.364 b.2).
    `png_renderer` draws export's PNGs; spectra_mcp.py gives one that starts
    Qt off screen at the first PNG, without one export refuses PNG.
    """

    def __init__(self, dsp_parameters: CurrentDspParameters, *, log: Callable[[str], None],
                 log_path: str, after: After, runner: Optional[JobRunner] = None,
                 job_runner: Optional[JobRunner] = None, read_folder=None,
                 windows: Optional[RunningWindows] = None,
                 png_renderer: Optional[PngRenderer] = None):
        self._dsp_parameters = dsp_parameters
        self._log = log
        self._log_path = log_path
        self._after = after
        self._read_folder = read_folder
        self._windows = windows if windows is not None else LocalRunningWindows()
        self._png_renderer = png_renderer
        # The project file as this host last read or wrote it (mtime and size):
        # another stamp on disk means someone else wrote it since.
        self._stamp: Optional[dict] = None
        self._session = ProjectSession()
        self._pool = DataPool(self._session)
        self._runner = runner if runner is not None else SynchronousJobRunner()
        self._job_runner = job_runner if job_runner is not None else self._runner
        # The Job owner of the project as opened: each swap replaces it, and
        # the Data Pool's ingest and Missing check are built for the new one.
        self._project_jobs = ProjectJobOwner(JobOwner.for_application(self._runner))
        self._build_project_work()

    def _build_project_work(self) -> None:
        """The ingest and the Missing measurement check of the project open now."""
        owner = self._project_jobs.current
        self._missing_check = MissingMeasurementCheck(self._pool, owner)
        self._ingest = PoolIngestUseCase(self._pool, self._session, owner,
                                         missing_check=self._missing_check, read_folder=self._read_folder)

    @property
    def session(self) -> ProjectSession:
        return self._session

    @property
    def pool(self) -> DataPool:
        return self._pool

    @property
    def settings(self) -> SettingsStore:
        return self._dsp_parameters.settings_store

    @property
    def dsp_parameters(self) -> CurrentDspParameters:
        return self._dsp_parameters

    @property
    def job_runner(self) -> JobRunner:
        return self._job_runner

    @property
    def png_renderer(self) -> Optional[PngRenderer]:
        return self._png_renderer

    @property
    def windows(self) -> RunningWindows:
        return self._windows

    def after(self, seconds: float, callback: Callable[[], None]) -> None:
        self._after(seconds, callback)

    def log(self, line: str) -> None:
        self._log(line)

    @property
    def log_path(self) -> str:
        return self._log_path

    def open_project(self, path: str, on_opened: Callable[[ProjectOpening], None]) -> None:
        """
        Replaces the open project with the one at `path` by the window's
        order of a project swap; `on_opened` hears once that swap and the
        Refresh of the project's data folders both finished.
        """
        def opened(opening: ProjectOpening) -> None:
            if opening.opened:
                self._stamp = swap.stamp
            on_opened(opening)

        swap = self._build_swap(opened)
        run_project_swap(swap, path)

    def create_project(self, path: str, on_opened: Callable[[ProjectOpening], None]) -> None:
        """
        Saves a new, empty project at `path` by the window's Save As of an
        Untitled project -- its name the file's, refused in a folder that holds
        another project -- then opens it as open_project does. Nothing is
        written where any file is already (mcp-project §1.355 b.3).
        """
        if is_path_taken(path):
            on_opened(ProjectOpening(exists=True))
            return
        # A session of its own: the open project stays as it is until the swap.
        creating = ProjectSession()
        creating.new_project()
        try:
            creating.save_as(path)
        except ValueError as error:         # one folder holds one project
            on_opened(ProjectOpening(refused=" ".join(str(error).split())))
            return
        except OSError as error:
            on_opened(ProjectOpening(unreadable=error))
            return
        self.open_project(path, on_opened)

    def close_project(self) -> None:
        """The project swap of the window's New: an Untitled project, no path, nothing to read."""
        self._stamp = None
        run_project_swap(self._build_swap(lambda _opening: None))

    def _build_swap(self, on_opened: Callable[[ProjectOpening], None]) -> "_HeadlessSwap":
        return _HeadlessSwap(self, self._session, self._pool, self._windows, on_opened)

    @property
    def project_owner(self) -> JobOwner:
        """The Job owner of the project as opened now; a project swap ends it."""
        return self._project_jobs.current

    def start_ingest(self, request: IngestRequest, owner: JobOwner,
                     on_finished: Callable[[IngestOutcome], None]) -> None:
        """
        The window's Add or Refresh over this host's Data Pool as `owner`'s
        work, with no one to ask: a file that fits several Import templates
        is a misfit, as one the user did not answer for.
        """
        ingest = PoolIngestUseCase(self._pool, self._session, owner,
                                   missing_check=self._missing_check, read_folder=self._read_folder)
        ingest.start(request, askers=IngestAskers(), on_finished=on_finished)

    def prepare_project_call(self, on_ready: Callable[[ProjectAccess], None]) -> None:
        """
        Asks whether a window holds the open project's claim -- before every
        call, never once for good, as the user opens and closes projects in
        the window at any time (§1.355 b.5) -- and re-reads the project when
        its file changed on disk since this host read or wrote it (b.6): the
        window saved it, the user replaced it, another Agent session wrote it.
        """
        path = self._session.path
        if path is None:
            raise ValueError("no project is open")
        window_holds = self._windows.holds_project(path)
        if self._stamp is not None and file_stamp(path) == self._stamp:
            on_ready(ProjectAccess(window_holds=window_holds))
            return
        self.open_project(path, lambda opening: on_ready(
            ProjectAccess(window_holds=window_holds, reopened=opening)))

    def keep_write(self, on_kept: Callable[[WriteKeeping], None]) -> None:
        """
        Saves the project after a write (§1.355 b.7): no user here would save
        it, and a Client ends the server without warning. When the save fails
        the write is dropped by re-reading the project from disk, so what the
        Agent sees and the disk never part (mcp-tools §1.354 b.9).
        """
        path = self._session.path
        if path is None:
            raise ValueError("no project is open")
        try:
            self._session.save()
        except Exception as error:          # noqa: BLE001 -- any failed save drops the write
            unsaved = error                 # `error` is gone once the except block ends
            # Until a re-read succeeds the write is in memory only: no stamp,
            # so the next call re-reads the project before anything else.
            self._stamp = None
            self.open_project(path, lambda opening: on_kept(
                WriteKeeping(unsaved=unsaved, reopened=opening)))
            return
        self._stamp = file_stamp(path)
        on_kept(WriteKeeping())


class _HeadlessSwap:
    """`ProjectSwapSteps` with no window: nothing to close, ask or redraw."""

    def __init__(self, host: HeadlessHost, session: ProjectSession, pool: DataPool,
                 windows: RunningWindows, on_opened: Callable[[ProjectOpening], None]):
        self._host = host
        self._session = session
        self._windows = windows
        # The file's stamp as it was read: taken before reading, so a write
        # landing while it is read shows as a change at the next call.
        self.stamp: Optional[dict] = None
        self._pool = pool
        self._on_opened = on_opened
        self._swapped = False
        self._refreshed = False

    def read_project_file(self, project_path: str) -> NVHProject:
        self.stamp = file_stamp(project_path)
        return self._session.read_project_file(project_path)

    def report_unreadable(self, project_path: str, error: Exception) -> None:
        self._on_opened(ProjectOpening(unreadable=error))

    def end_project_jobs(self) -> None:
        # Whatever still runs belongs to the outgoing project.
        self._host._project_jobs.replace()
        self._host._build_project_work()

    def close_analysis_tabs(self) -> None:
        pass

    def empty_data_pool(self) -> None:
        self._pool.clear_pool()

    def install_project(self, project_path: Optional[str], project: Optional[NVHProject]) -> None:
        if project_path is None or project is None:
            # The New of close_project: no project open, none written.
            self._session.new_project()
            return
        # The writer is whoever holds the claim, else headless (mcp-gui-host
        # §1.360 b.6): beside a window that holds it, headless neither writes
        # the project nor tidies its Result set cache (results §1.370). The
        # Refresh in restore_data_pool writes the scan cache, as every scan does.
        self._session.install_project_file(project_path, project,
                                           may_write=not self._windows.holds_project(project_path))

    def restore_data_pool(self) -> None:
        # The window's load_project_pool without the tree: the stored snapshot
        # first, its Missing measurements, then a quiet Refresh of every data
        # folder that asks the Agent nothing. No project-open warning: nobody
        # here hears the check, the Agent reads the count from describe.
        self._pool.restore_pool_from_project()
        self._host._missing_check.start()
        directories = self._session.resolved_directories()
        if not directories:
            self._on_refreshed()
            return
        self._host._ingest.start(IngestRequest.refresh(directories, quiet=True),
                           askers=IngestAskers(), on_finished=self._on_refreshed)

    def restore_filter_state(self) -> None:
        pass

    def restore_open_tabs(self) -> None:
        pass

    def add_data_folder(self, folder: str) -> None:
        raise ValueError("the headless host does not start projects from a folder")

    def refresh_window(self, project_path: Optional[str]) -> None:
        self._swapped = True
        self._answer()

    def _on_refreshed(self, _outcome: Optional[IngestOutcome] = None) -> None:
        # A Refresh that failed still leaves the stored snapshot: the project is open.
        # With a synchronous runner it lands before the swap ends.
        self._refreshed = True
        self._answer()

    def _answer(self) -> None:
        if self._swapped and self._refreshed:
            self._on_opened(ProjectOpening())
