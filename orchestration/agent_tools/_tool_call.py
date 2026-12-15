"""
One tool call and its one answer; no exception gets past it (mcp-tools §1.354
b.1), and every answer leaves one line in the server log (mcp-gui-host §1.361 b.7).
"""

import time
import traceback
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

from view_models.agent_tools import INVALID_ARGUMENT, build_call_entry, build_internal_error, build_tool_error

from ._agent_host import AgentHost

if TYPE_CHECKING:
    from ._agent_jobs import AgentJobs
    from ._confirmations import AgentConfirmations
    from ._tool_dispatch import AgentToolCore

# reply(result, is_error): how a tool call answers its caller.
ToolReply = Callable[[Dict[str, Any], bool], None]
# progress(done, total, message): how far the work a call waits for is, for
# the Client to show while it waits (mcp-server §1.359 b.6).
ToolProgress = Callable[[float, Optional[float], str], None]


class ToolError(Exception):
    """A refusal a tool raises anywhere below its entry: `result` is the error dict to answer with."""

    def __init__(self, result: Dict[str, Any]):
        super().__init__(result.get("message", ""))
        self.result = result


def build_invalid_argument(written: Optional[str], message: str, next_step: str, **extra: Any) -> ToolError:
    """
    The invalid_argument refusal of a call over the project `written` (None
    before one is known), saying why and what to call next; the one way a tool
    refuses an argument (mcp-server §1.351 b.1).
    """
    return ToolError(build_tool_error(INVALID_ARGUMENT, message, project=written, next_step=next_step, **extra))


class ToolCall:
    """
    The answer of one call, sent at most once. A tool answers through
    `succeed` or `fail`, now or later from a host's callback; every callback a
    tool hands on is wrapped in `guarded`, so a `ToolError` becomes its error
    and any other exception an `internal` one, with the traceback in the log.

    `name` and `arguments` are the call as it came, for its line in the log,
    which also says how long the call took until it answered. `warn` adds a
    reservation that holds for the whole call -- the project read from its
    file while a window holds it -- to the `warnings` of its success.

    `core` is the host's `AgentToolCore` the call came through: its
    registers are the call's `jobs` and `confirmations`, its host the one
    the call logs to.

    An Agent job is a call of its own, with `job_id`: its reply keeps the
    result in the job, and its log line tells the job's end (mcp-server §1.359). `report_progress` tells the Client how far the work
    is that the call waits for; a broken channel never breaks the call.
    """

    def __init__(self, core: "AgentToolCore", reply: ToolReply, name: str, arguments: Any, *,
                 progress: Optional[ToolProgress] = None, job_id: str = ""):
        self.core = core
        self._host: AgentHost = core.host
        self._reply = reply
        self._progress = progress
        self.name = name
        self.arguments = arguments
        self.job_id = job_id
        self._started = time.perf_counter()
        self._answered = False
        self._warnings: List[str] = []

    @property
    def jobs(self) -> "AgentJobs":
        """The register of the Agent's jobs of the host the call came to (mcp-server §1.359 b.7)."""
        return self.core.jobs

    @property
    def confirmations(self) -> "AgentConfirmations":
        """The register of confirm tokens of the host the call came to (mcp-project §1.355 b.4)."""
        return self.core.confirmations

    @property
    def answered(self) -> bool:
        return self._answered

    @property
    def warnings(self) -> Tuple[str, ...]:
        """The reservations `warn` added so far."""
        return tuple(self._warnings)

    def restart_clock(self) -> None:
        """Counts the call's time in the log from now -- a queued job's from its start."""
        self._started = time.perf_counter()

    def warn(self, sentence: str) -> None:
        self._warnings.append(sentence)

    def succeed(self, result: Dict[str, Any]) -> None:
        if self._warnings:
            step = {"next": result["next"]} if "next" in result else {}
            result = {key: value for key, value in result.items() if key != "next"} | {
                "warnings": [*result.get("warnings", ()), *self._warnings], **step}
        self._send(result, is_error=False)

    def fail(self, result: Dict[str, Any]) -> None:
        self._send(result, is_error=True)

    def deliver(self, result: Dict[str, Any], is_error: bool) -> None:
        """An answer made elsewhere -- a job's -- sent as it is."""
        self._send(result, is_error=is_error)

    def report_progress(self, done: float, total: Optional[float], message: str) -> None:
        if self._progress is None or self._answered:
            return
        try:
            self._progress(done, total, message)
        except Exception:                   # noqa: BLE001 -- progress is a courtesy, the answer is not
            self._log("A progress notification could not be sent:\n" + traceback.format_exc().rstrip())

    def fail_unexpected(self, error: Exception) -> None:
        try:
            log_path = self._host.log_path
        except Exception:                   # noqa: BLE001 -- the answer matters more than the path
            log_path = "(unknown)"
        result, entry = build_internal_error(error, log_path=log_path)
        self._log(entry)
        self.fail(result)

    def log(self, line: str) -> None:
        """A line in the host's log; a broken log never breaks the call."""
        self._log(line)

    def guarded(self, callback: Callable[..., None]) -> Callable[..., None]:
        """`callback`, answering for it whatever it raises."""
        def run(*args, **kwargs) -> None:
            try:
                callback(*args, **kwargs)
            except ToolError as refusal:
                self.fail(refusal.result)
            except Exception as error:      # noqa: BLE001 -- nothing reaches the SDK (§1.354 b.1)
                self.fail_unexpected(error)
        return run

    def _send(self, result: Dict[str, Any], *, is_error: bool) -> None:
        if self._answered:
            return
        self._answered = True
        self._log(build_call_entry(self.name, self.arguments, result, is_error,
                                   time.perf_counter() - self._started, self.job_id))
        try:
            self._reply(result, is_error)
        except Exception:                   # noqa: BLE001 -- the caller is gone; only the log can tell
            self._log("A tool answer could not be delivered:\n" + traceback.format_exc().rstrip())

    def _log(self, line: str) -> None:
        try:
            self._host.log(line)
        except Exception:                   # noqa: BLE001, S110 -- a broken log must not break the answer
            pass
