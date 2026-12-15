"""
The owning thread of the Agent tools: one queue of work run in order, the
host's clock posting back to it and the lazy start of the tool core on the
first call (mcp-server §1.351 b.4, §1.359 b.3, mcp-gui-host §1.361 b.3).
"""

import queue
import threading
from typing import Any, Callable, Optional, Protocol

from view_models.agent_tools import build_internal_error

# reply(result, is_error) and progress(done, total, message), as the binding hands them.
Reply = Callable[[Any, bool], None]
Progress = Callable[[float, Optional[float], str], None]


class Clock(Protocol):
    """The host's clock: `callback` on the owning thread once `seconds` passed."""

    def after(self, seconds: float, callback: Callable[[], None]) -> None:
        """Runs `callback` on the owning thread once `seconds` passed."""


class ToolCore(Protocol):
    """What the loop runs a tool call through: `AgentToolCore` in the server."""

    def call(self, name: str, arguments: Any, reply: Reply, progress: Optional[Progress] = None) -> None:
        """Runs one tool call on the owning thread; `reply` is called exactly once."""


class _TimerClock:
    """The real clock: a daemon timer posts the callback to the loop."""

    def __init__(self, post: Callable[[Callable[[], None]], None]):
        self._post = post

    def after(self, seconds: float, callback: Callable[[], None]) -> None:
        timer = threading.Timer(seconds, self._post, (callback,))
        timer.daemon = True
        timer.start()


class AgentLoop:
    """
    Runs what is posted to it on the thread that runs it -- the owning
    thread -- one task at a time, in the order posted; None ends it.

    `start(loop)` builds the tool core on the first call, so nothing that
    computes, reads measurements or draws is loaded before it; it may use the
    loop's `post` and `after`. A start that raises answers that call with an
    `internal` error naming `log_path`, and the next call tries again.
    `clock` is the host's clock; without one, real timers post back here.
    """

    def __init__(self, start: Callable[["AgentLoop"], ToolCore], log: Callable[[str], None],
                 log_path: str, *, clock: Optional[Clock] = None):
        self._start = start
        self._log = log
        self._log_path = log_path
        self._work: "queue.Queue[Optional[Callable[[], None]]]" = queue.Queue()
        self._clock = clock if clock is not None else _TimerClock(self.post)
        self._core: Optional[ToolCore] = None

    def post(self, task: Optional[Callable[[], None]]) -> None:
        """Runs `task` on the owning thread after what was posted before; None ends the loop. Any thread."""
        self._work.put(task)

    def submit(self, name: str, arguments: Any, reply: Reply, progress: Optional[Progress] = None) -> None:
        """Hands one tool call to the owning thread, from any thread (the binding's `submit`)."""
        self.post(lambda: self.call(name, arguments, reply, progress))

    def call(self, name: str, arguments: Any, reply: Reply, progress: Optional[Progress] = None) -> None:
        """
        Runs one tool call, starting the tool core first if it has not. Only
        on the owning thread; any other thread hands the call over by `submit`.
        """
        if self._core is None:
            try:
                self._core = self._start(self)
            except Exception as error:      # noqa: BLE001 -- the Agent gets an answer, not silence
                result, entry = build_internal_error(error, log_path=self._log_path,
                                                     during="the headless host did not start")
                self._log(entry)
                reply(result, True)
                return
        self._core.call(name, arguments, reply, progress)

    def after(self, seconds: float, callback: Callable[[], None]) -> None:
        """The host's clock: `callback` on the owning thread once `seconds` passed."""
        self._clock.after(seconds, callback)

    def run(self) -> None:
        """Runs what is posted until None; the log gets its last line then (or when a task raises)."""
        try:
            while (task := self._work.get()) is not None:
                task()
        finally:
            # A Client that kills the server leaves no such line (mcp-gui-host §1.361 b.2).
            self._log("MCP server stopped")

    def run_until(self, condition: Callable[[], bool], *, timeout: float) -> None:
        """
        Runs what is posted until `condition` holds; TimeoutError when nothing
        comes within `timeout` seconds, RuntimeError when the loop was ended.
        """
        while not condition():
            try:
                task = self._work.get(timeout=timeout) if timeout > 0 else self._work.get_nowait()
            except queue.Empty:
                raise TimeoutError(f"nothing came back within {timeout} s") from None
            if task is None:
                raise RuntimeError("the loop was ended before the condition held")
            task()
