"""What the Agent tools ask of a host, and nothing more (mcp-server §1.351 b.7)."""

from dataclasses import dataclass
from typing import Callable, Optional, Protocol

from core.units import UnitPreferences
from orchestration.data_pool import IngestOutcome, IngestRequest
from orchestration.dsp_parameters import CurrentDspParameters
from orchestration.job_owner import JobOwner
from orchestration.jobs import JobRunner
from session.data_pool import DataPool
from session.project import ProjectSession
from session.settings import SettingsStore
from view_models.plot import GraphContent, ReportGraphLook

@dataclass(frozen=True)
class ProjectOpening:
    """
    How a host's open_project or create_project ended. A host refuses as
    data, never with a dialog (§1.351 b.8): `refused` is its reason as a
    sentence. `unreadable` is what reading -- or, creating, writing -- the
    project file raised. `exists`: there is a file where a project was to be
    created, which is never written over (mcp-project §1.355 b.3). None set:
    the project is open.
    """

    refused: str = ""
    unreadable: Optional[Exception] = None
    exists: bool = False

    @property
    def opened(self) -> bool:
        return not self.refused and self.unreadable is None and not self.exists


@dataclass(frozen=True)
class ProjectAccess:
    """
    What a host found before a call over its open project (mcp-project §1.355
    b.5, b.6). `window_holds`: a Spectra window holds the project's claim, so
    the call reads the project file and may not write (mcp-gui-host §1.360
    b.5 b). `reopened`: how re-reading the project ended when its file had
    changed on disk since the host read or wrote it; None when it had not.
    """

    window_holds: bool = False
    reopened: Optional[ProjectOpening] = None


@dataclass(frozen=True)
class WriteKeeping:
    """
    How a host kept a write the tools made to its open project (§1.355 b.7,
    mcp-tools §1.354 b.9). `unsaved`: what saving the project raised; the
    host then dropped the write by re-reading the project, `reopened` saying
    how that ended. Neither set: the write is kept.
    """

    unsaved: Optional[Exception] = None
    reopened: Optional[ProjectOpening] = None


class PngRenderer(Protocol):
    """
    The host's PNG renderer (§1.351 b.7 (4)): the app's own graph drawing
    (`gui.workspace.graph_render`) off screen, into PNG bytes. It runs on
    the host's owning thread, which owns the `QApplication` -- the headless
    host starts one at the first PNG, in its Graph theme (mcp-tools §1.353
    b.6); the window host draws in its own. With `look` (a Report's graphs)
    it draws in that Report graph look instead.
    """

    def render_graph(self, content: GraphContent, prefs: UnitPreferences, *,
                     width: int, height: int, look: Optional[ReportGraphLook] = None) -> bytes: ...


class RunningWindows(Protocol):
    """
    The running Spectra windows, as a host reaches them (mcp-gui-host §1.360):
    whether one holds a project's claim, starting one on a project, and the
    message to all of them. The headless host reaches them through the claim
    file and the window command; the window host is itself the window.
    """

    def holds_project(self, path: str) -> bool:
        """
        Whether a Spectra window holds the claim of the project at `path`
        right now -- asked again right before a computation commits (§1.355
        b.5); the window host itself always answers False.
        """
        ...

    def start(self, path: str) -> None:
        """
        Starts a Spectra window on the project at `path` (mcp-gui-host §1.360
        b.7) and returns without waiting for it; raises OSError when it cannot.
        Whether the window took the project shows in `holds_project`.
        """
        ...

    def send_dsp_parameters_reload(self) -> int:
        """
        After the Agent changed the Current DSP parameters: tells every running
        Spectra window, Untitled included, to reload them and show them in its
        ribbon (mcp-project §1.358 b.3, mcp-gui-host §1.360 b.5 d); returns how
        many windows it told. Never waits for a window.
        """
        ...


class AgentHost(Protocol):
    """
    The host the tools run in: the headless one now, the window later.

    Of the nine things a host gives the tools (§1.351 b.7) this has what the
    tools so far use -- the open project, the settings and Current DSP
    parameters, where work in the background runs (`job_runner`), opening a
    project, the write rules before a call and after a write
    (`prepare_project_call`, `keep_write`), creating a project
    (`create_project`) and adding to its Data Pool (`start_ingest`), the PNG
    renderer (`png_renderer`), the running Spectra windows (`windows`), the
    host's clock (`after`) and the log (`log(line)` and where it lies,
    `log_path`). The registers of jobs and of confirm tokens are not the
    host's: `AgentToolCore` builds them over its runner and its clock, one
    core per host (§1.359 b.7).

    Every call reaches the tools on the host's owning thread, one at a time;
    `open_project` answers through `on_opened` once the project is in place
    and its Data Pool re-read, which may be before it returns.
    """

    @property
    def session(self) -> ProjectSession: ...

    @property
    def pool(self) -> DataPool: ...

    @property
    def settings(self) -> SettingsStore: ...

    @property
    def dsp_parameters(self) -> CurrentDspParameters:
        """The user's Current DSP parameters, which compute re-reads before it plans (mcp-project §1.358 b.1)."""
        ...

    @property
    def job_runner(self) -> JobRunner:
        """
        Where a computation runs: the window's job runner, or the headless
        host's own; the core's register of jobs runs its jobs there.
        """
        ...

    @property
    def png_renderer(self) -> Optional[PngRenderer]:
        """How export draws a PNG; None for a host that draws none, so export refuses it."""
        ...

    @property
    def windows(self) -> RunningWindows:
        """The running Spectra windows: who holds a project, starting one, the message to all."""
        ...

    def open_project(self, path: str, on_opened: Callable[[ProjectOpening], None]) -> None: ...

    def create_project(self, path: str, on_opened: Callable[[ProjectOpening], None]) -> None:
        """
        A new, empty project at `path`, saved and then open as open_project
        opens one; never over an existing file (`exists`, mcp-project §1.355
        b.3). Answers through `on_opened`, which may be before it returns.
        """
        ...

    def close_project(self) -> None:
        """
        Closes the open project as the window's New does, without saving it:
        afterwards no project is open (`session.path` is None) and the Data
        Pool is empty. Takes back a project create_project made (#1187).
        """
        ...

    @property
    def project_owner(self) -> JobOwner:
        """
        The Job owner of the project as opened now (background-work §1.412):
        a project swap -- an open, a re-read of a changed file -- ends it with
        all its work. An Agent job's work over the project runs below it.
        """
        ...

    def start_ingest(self, request: IngestRequest, owner: JobOwner,
                     on_finished: Callable[[IngestOutcome], None]) -> None:
        """
        Runs `request` -- an Add or a Refresh of the open project's Data Pool
        -- as `owner`'s work, as the window's Data Pool runs it, asking the
        Agent nothing; `on_finished` hears how it ended, on the owning thread,
        while `owner` lives. Changes the project in memory only: keeping it
        is `keep_write`'s.
        """
        ...

    def after(self, seconds: float, callback: Callable[[], None]) -> None:
        """The host's clock: `callback` on the owning thread once `seconds` passed."""
        ...

    def prepare_project_call(self, on_ready: Callable[[ProjectAccess], None]) -> None:
        """
        Before every call over the open project: who holds it, and its file
        re-read when it changed on disk (§1.355 b.5, b.6). Answers through
        `on_ready`, which may be before it returns.
        """
        ...

    def keep_write(self, on_kept: Callable[[WriteKeeping], None]) -> None:
        """
        After a write the tools made to the open project in memory: the
        headless host saves the project, and drops the write when it cannot
        (§1.355 b.7); the window will leave it an unsaved change (b.8).
        Answers through `on_kept`, which may be before it returns.
        """
        ...

    def log(self, line: str) -> None: ...

    @property
    def log_path(self) -> str:
        """Where `log` writes; an `internal` error names it for the user."""
        ...


def window_holds_open_project(host: AgentHost) -> bool:
    """Whether a Spectra window holds the claim of `host`'s open project right now; no project, none."""
    path = host.session.path
    return path is not None and host.windows.holds_project(path)
