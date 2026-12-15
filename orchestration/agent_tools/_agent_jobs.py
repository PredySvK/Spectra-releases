"""
The Agent jobs (mcp-server §1.359): a tool whose work Spectra runs as a job
waits for it a while and then answers with its `job_id`; the `job` tool asks
how it goes, waits for it again or cancels it.

`AgentJob` is the job's own call: its work answers through it as a tool
answers its caller, and every callback the work hands on (`guarded`) is a
step that runs only while the job goes on -- a job cancelled meanwhile ends
`cancelled` there instead, so nothing is written after a `job cancel`
(mcp-server §1.359 b.5, §1.359). What a job wrote before it ended without
success is taken back (`take_back`) before anyone hears its answer.

`AgentJobs` is the register: id -> job, in the memory of the process that
serves MCP, for as long as it lives (b.7). Jobs run one at a time, a later
one queued (b.4). A finished job keeps its answer, which `job status` and
`job wait` then give (mcp-tools §1.354 b.8).

Nothing here waits: a wait is a callback the host's clock (`after`) calls
back on the owning thread, whichever comes first -- the job's end or the
wait's limit. The limits are the host bridge's, not tool parameters (b.3).

`run_as_job` runs a tool's work as a job; `run_job_steps` hands a job's
reading or computing to the host's job runner -- a background thread
headless, the window's QtJobRunner in a GUI host -- and goes on on the
owning thread with what the steps returned (mcp-server §1.359 b.8).

Every piece of a job's runner work runs under a Job owner the job opens
below the project as opened when the job began (`open_owner`,
background-work §1.412): a project swap meanwhile stops it, nothing of it
lands, and the job ends `cancelled` with the reason. The owner lives only
while its work runs, so a swap the job makes itself -- the re-read after a
failed save, a take-back -- never cancels it.
"""

import secrets
import string
import traceback
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from core.jobs import STOPPED_STATES
from orchestration.job_owner import JobOwner, JobOwnerLevel, WorkKind
from orchestration.jobs import JobRunner
from view_models.agent_tools import (
    JOB_QUEUED,
    JOB_RUNNING,
    build_job_cancelled,
    build_job_progress,
    build_job_running,
)

from ._tool_call import ToolCall

# How long a tool's first call waits for its job (b.3): a short job answers at once.
FIRST_WAIT_S = 20.0
# How long each job(action="wait") waits: below Codex's 60 s (b.3).
JOB_WAIT_S = 45.0
# How often a waiting call looks whether the job moved, for a progress notification (b.6).
PROGRESS_EVERY_S = 1.0

# after(seconds, callback): calls `callback` on the owning thread once `seconds` passed.
After = Callable[[float, Callable[[], None]], None]
# start(job): begins a job's work; it answers through the job.
JobStart = Callable[["AgentJob"], None]
# work(job): a tool's work as a job -- its runner work below `job.open_owner`, answering through `job`.
JobWork = Callable[["AgentJob"], None]
# take_back(then): undoes what a job wrote and calls `then()` once through.
TakeBack = Callable[[Callable[[], None]], None]
# steps_done(results, errors): each step's return value (None for one that
# failed) in step order, and step index -> why it failed.
StepsDone = Callable[[List[Any], Dict[int, str]], None]

# Why an owner a job opened ends once its work landed: nothing waits on it.
_WORK_LANDED = "work landed"
# Why an owner a job opened ends when the Agent cancels the job.
_JOB_CANCELLED = "job cancelled"

# A job's reads and computations on the runner: each adds, none replaces
# another, and none is the user's to be asked about before a project swap.
AGENT_STEPS = WorkKind("Agent job steps", replaces=False)
# A job's Calculate & Save run: its `on_done` lets go of the Result set drafts
# even once its owner ended.
AGENT_COMPUTATION = WorkKind("Agent job computation", replaces=False, settles=True)

# How a job's runner work ends when it did not run to its end.
_STOPPED = STOPPED_STATES

_ID_LETTERS = string.ascii_lowercase
_ID_CHARACTERS = string.ascii_lowercase + string.digits


def build_job_id() -> str:
    """
    A short random id that a restart does not repeat and no one takes for a
    count: eight characters, the first a letter.
    """
    return secrets.choice(_ID_LETTERS) + "".join(secrets.choice(_ID_CHARACTERS) for _ in range(7))


class AgentJob(ToolCall):
    """
    One Agent job and its own call: which tool started it over which project
    (as the Agent wrote it), whether it is queued, running or ended, and once
    ended its answer. It answers as a tool call does (`succeed`, `fail`);
    the first answer counts.

    `guarded(callback)` is a step of the job: it runs only while the job goes
    on. A step of a job cancelled meanwhile does not run -- the job ends
    `cancelled` -- and a step of a job that answered already does nothing.

    `open_owner(...)` is a Job owner of a piece of the job's work on `runner`,
    below the project as opened when the job began (`project_owner()` then):
    when it ends before its work landed, the job ends `cancelled` with its
    reason -- never silently (background-work §1.412).
    """

    def __init__(self, call: ToolCall, job_id: str, project: Optional[str],
                 start: JobStart, runner: JobRunner, project_owner: Callable[[], JobOwner],
                 ended: Callable[["AgentJob"], None],
                 ahead: Callable[["AgentJob"], int], after: After, claim: str = ""):
        super().__init__(call.core, self._answered_with, call.name, call.arguments, job_id=job_id)
        for sentence in call.warnings:
            # The call's reservations (a window holds the project) hold for its job's answer.
            self.warn(sentence)
        self.project = project
        # The name the job will write under (a Result set's), taken while it lives.
        self.claim = claim
        self.cancel_requested = False
        self.result: Optional[Tuple[Dict, bool]] = None
        self._start = start
        self._ended = ended
        self._ahead = ahead
        self._runner = runner
        self._project_owner = project_owner
        self._parent: Optional[JobOwner] = None   # the project as opened when the job began
        self._latest: Optional[JobOwner] = None   # the owner of its newest runner work: its progress
        self._stopped_by = ""                     # why an owner of its work ended before it landed
        self._running = False
        self._cancelled = False
        self._take_backs: List[TakeBack] = []
        self._after = after
        self._owners: List[JobOwner] = []         # opened by the job, not yet let go

    @property
    def tool(self) -> str:
        return self.name

    @property
    def ended(self) -> bool:
        return self.result is not None

    @property
    def state(self) -> str:
        return JOB_RUNNING if self._running else JOB_QUEUED

    def start(self) -> None:
        """Begins the job's work -- the register's to call, when the job is next."""
        self._running = True
        self._parent = self._project_owner()
        self.restart_clock()
        self._start(self)

    def cancel(self) -> None:
        """
        Stops the job: a queued one ends cancelled now, a running one at its
        next step -- its runner work is stopped and the job answers once that
        work has stopped, so nothing of it still runs beside a take-back or
        the next job.
        """
        if self.answered:
            return
        self.cancel_requested = True
        if not self._running:
            self.settle_cancelled()
            return
        for owner in list(self._owners):
            owner.cancel_all()

    def settle_cancelled(self, reason: str = "") -> None:
        """
        The job ends cancelled -- by `job cancel`, its runner work stopped
        in a Jobs dock, or the owner of its work ended (`reason`) -- with
        nothing written.
        """
        if self.answered:
            return
        self._cancelled = True
        # The Agent's own cancel needs no reason; a project swap at once does not hide it.
        # A stopped run heard before its owner's end was heard still says why.
        reason = "" if self.cancel_requested else (reason or self._stopped_by)
        self.deliver(build_job_cancelled(self.tool, self.job_id, self.project, reason), False)

    def open_owner(self, label: str,
                   landed: Callable[[Any], None]) -> Tuple[JobOwner, Callable[[Any], None]]:
        """
        A request owner of a piece of this job's runner work, below the
        project as opened when the job began, and `landed` wrapped to let the
        owner go before it runs: hand the wrapper to the owner's work as its
        end. Ended before its work landed -- its project replaced -- the job
        ends `cancelled` with the reason, on the host's next turn, so the swap
        that ended it finishes first. A job cancelled meanwhile gets an owner
        born ended.
        """
        assert self._parent is not None, "a job opens owners once it has started"
        owner = self._parent.open(JobOwnerLevel.REQUEST, label, runner=self._runner)
        self._latest = owner
        self._owners.append(owner)
        if self.cancel_requested:
            owner.end(_JOB_CANCELLED)

        def ended(reason: str) -> None:
            """The owner ended: cancels the job unless its work landed."""
            if owner not in self._owners:
                return
            self._owners.remove(owner)
            if self.cancel_requested:
                # Born ended after the Agent's cancel: nothing ran, no swap to let finish first.
                self.settle_cancelled()
                return
            self._after(0.0, lambda: self.settle_cancelled(reason))
        owner.watch_end(ended)

        def released(result: Any) -> None:
            """The owner's work landed: its end no longer cancels the job."""
            if owner.is_ended and owner.end_reason != _WORK_LANDED:
                # A run that settles after its owner ended: why it was stopped.
                self._stopped_by = owner.end_reason or ""
            self._release(owner)
            landed(result)
        return owner, released

    def _release(self, owner: JobOwner) -> None:
        if owner in self._owners:
            self._owners.remove(owner)
            owner.end(_WORK_LANDED)

    def take_back(self, take_back: TakeBack) -> None:
        """
        `take_back(then)` runs once if the job ends without success --
        cancelled or failed -- and before anyone hears its answer; it calls
        `then()` once it is through. A job that writes in several steps
        takes back there what it wrote (report #1213, open_project create #1187).
        Later ones run first.
        """
        self._take_backs.append(take_back)

    def guarded(self, callback: Callable[..., None]) -> Callable[..., None]:
        run = super().guarded(callback)

        def step(*args, **kwargs) -> None:
            if self.answered:
                return
            if self.cancel_requested:
                self.settle_cancelled()
                return
            run(*args, **kwargs)
        return step

    def outcome_step(self, finished: Callable[[Any], None],
                     log_lines: Callable[[Any], Iterable[str]]) -> Callable[[Any], None]:
        """
        The callback a run handed to the runner ends in (a `BatchOutcome`,
        an `IngestOutcome`): its `log_lines` go to the server log whatever
        happened, then -- as a step of the job -- a run stopped in a Jobs
        dock ends the job `cancelled`, any other outcome goes to `finished`.
        """
        def landed(outcome: Any) -> None:
            """The outcome on the owning thread, the job going on."""
            if outcome.state in _STOPPED:
                self.settle_cancelled()
                return
            finished(outcome)
        step = self.guarded(landed)

        def logged(outcome: Any) -> None:
            for line in log_lines(outcome):
                self.log(line)
            step(outcome)
        return logged

    def progress(self) -> Tuple[int, int, str]:
        """(done, total, the line) of how far the job is, as every answer and notification says it."""
        if not self._running:
            return 0, 0, build_job_progress(JOB_QUEUED, ahead=self._ahead(self))
        record = self._latest.latest_record() if self._latest is not None else None
        if record is None:
            return 0, 0, build_job_progress(JOB_RUNNING)
        return record.done, record.total, build_job_progress(
            JOB_RUNNING, record.done, record.total, record.step_label)

    def _answered_with(self, result: Dict, is_error: bool) -> None:
        # Let the owners go first: a take-back that reads the project again
        # swaps it, and that swap is the job's own, not a reason to cancel.
        for owner in list(self._owners):
            self._release(owner)
        take_backs = self._take_backs if is_error or self._cancelled else []
        self._take_backs = []
        self._run_take_backs(take_backs, lambda: self._end(result, is_error))

    def _run_take_backs(self, take_backs: List[TakeBack], then: Callable[[], None]) -> None:
        if not take_backs:
            then()
            return
        *earlier, last = take_backs
        through = _once(lambda: self._run_take_backs(earlier, then))
        try:
            last(through)
        except Exception:                   # noqa: BLE001 -- the answer must still go out
            self.log(f"{self.tool}: taking back what job {self.job_id} wrote failed:\n"
                     + traceback.format_exc().rstrip())
            through()

    def _end(self, result: Dict, is_error: bool) -> None:
        self.result = (result, is_error)
        self._ended(self)


def _once(callback: Callable[[], None]) -> Callable[[], None]:
    called = []

    def run() -> None:
        if not called:
            called.append(True)
            callback()
    return run


class AgentJobs:
    """
    The register of the Agent's jobs, on the host's owning thread. A job's
    work runs on `runner`, the host's job runner -- the window's QtJobRunner
    in the GUI host, so an Agent's job shows in the Jobs dock (b.11) --
    below `project_owner()`, the host's Job owner of the project open when
    the job began. `after` is the host's clock; `build_id` makes a job's id
    when none comes from outside.
    """

    def __init__(self, runner: JobRunner, project_owner: Callable[[], JobOwner], after: After,
                 build_id: Callable[[], str] = build_job_id):
        self._runner = runner
        self._project_owner = project_owner
        self._after = after
        self._build_id = build_id
        self._jobs: Dict[str, AgentJob] = {}
        self._order: List[AgentJob] = []    # not yet ended, oldest first
        self._waiting: Dict[str, List[ToolCall]] = {}

    @property
    def live(self) -> Optional[AgentJob]:
        """The job running or next to run; None when none is."""
        return self._order[0] if self._order else None

    def find(self, job_id: str) -> Optional[AgentJob]:
        return self._jobs.get(job_id)

    def find_claim(self, claim: str) -> Optional[AgentJob]:
        """The live job that will write under the name `claim`; None when none will."""
        return next((job for job in self._order if job.claim == claim), None)

    def submit(self, call: ToolCall, project: Optional[str], start: JobStart,
               job_id: Optional[str] = None, claim: str = "") -> AgentJob:
        """
        A new job of `call`'s tool; it starts now when no other job runs, else
        after the ones before it. `job_id` comes from outside (a Task's id,
        which FastMCP chooses itself) or is made here. `claim` is the name the
        job will write under, taken until it ends (`find_claim`).
        """
        job_id = job_id or self._build_id()
        if job_id in self._jobs:
            raise ValueError(f"a job '{job_id}' exists already")
        job = AgentJob(call, job_id, project, start, self._runner, self._project_owner, self._job_ended,
                       self._ahead_of, self._after, claim)
        self._jobs[job_id] = job
        self._order.append(job)
        self._start_next()
        return job

    def cancel(self, job: AgentJob) -> None:
        """Stops `job`: a queued one ends cancelled now, a running one once its run stopped."""
        job.cancel()

    def wait(self, job: AgentJob, seconds: float, call: ToolCall) -> None:
        """
        Answers `call` with the job's answer once it ends, or after `seconds`
        with how far it is; meanwhile tells the Client each move. A call whose
        Client stopped waiting is answered into the void: the job goes on (b.5).
        """
        if job.result is not None:
            call.deliver(*job.result)
            return
        self._waiting.setdefault(job.job_id, []).append(call)
        self._after(seconds, lambda: self._time_out(job, call))
        self._report_progress(job, call, None)

    def answer_running(self, job: AgentJob, call: ToolCall) -> None:
        """Answers `call` with how far the job is now."""
        call.succeed(self._running_result(job))

    def _is_waiting(self, job: AgentJob, call: ToolCall) -> bool:
        return call in self._waiting.get(job.job_id, ())

    def _time_out(self, job: AgentJob, call: ToolCall) -> None:
        if self._is_waiting(job, call):
            self._waiting[job.job_id].remove(call)
            self.answer_running(job, call)

    def _report_progress(self, job: AgentJob, call: ToolCall, last: Optional[Tuple]) -> None:
        if call.answered or not self._is_waiting(job, call):
            return
        now = job.progress()
        if now != last:
            done, total, line = now
            call.report_progress(done, total or None, line)
        self._after(PROGRESS_EVERY_S, lambda: self._report_progress(job, call, now))

    def _running_result(self, job: AgentJob) -> Dict:
        _done, _total, line = job.progress()
        return build_job_running(job.tool, job.job_id, job.state, line, job.project)

    def _ahead_of(self, job: AgentJob) -> int:
        return self._order.index(job) if job in self._order else 0

    def _job_ended(self, job: AgentJob) -> None:
        assert job.result is not None
        for call in self._waiting.pop(job.job_id, []):
            call.deliver(*job.result)
        self._start_next()

    def _start_next(self) -> None:
        self._order = [job for job in self._order if not job.ended]
        if self._order and self._order[0].state == JOB_QUEUED:
            # A start that answers at once (a synchronous runner) starts the next itself.
            self._order[0].start()


def run_as_job(call: ToolCall, project: Optional[str], work: JobWork,
               claim: str = "") -> None:
    """
    Runs `work` as a job of `call`'s tool: queued behind a job that runs,
    and `call` answered with the job's answer when it ends within
    FIRST_WAIT_S, else with its `job_id` and progress. `claim`: the name the
    job will write under, taken while it lives.
    """
    job = call.jobs.submit(call, project, lambda job: job.guarded(work)(job), claim=claim)
    call.jobs.wait(job, FIRST_WAIT_S, call)


def run_job_steps(job: AgentJob, label: str, steps: Sequence[tuple],
                  steps_done: StepsDone, *, consume: Optional[Callable[[Any, int], Any]] = None,
                  max_parallel: Optional[int] = None, cancel_token_keyword: Optional[str] = None) -> None:
    """
    Runs `steps` (`job_step` tuples, data in and out only) as one job on the
    runner under an owner `job` opens, then `steps_done` on the owning
    thread -- at once when there are none -- as a step of `job`. Steps
    stopped in a Jobs dock end `job` cancelled, and so does the project as
    opened when `job` began swapped meanwhile (with the reason).
    `consume` transforms each result on the owning thread before it is stored.
    `max_parallel=1` keeps large read/process steps strictly sequential.
    `cancel_token_keyword` names the steps' keyword the job's cancel token
    is passed in, for steps that stop inside themselves.
    Whatever `steps_done` raises is `job`'s answer.
    """
    if not steps:
        job.guarded(steps_done)([], {})
        return
    results: List[Any] = [None] * len(steps)
    errors: Dict[int, str] = {}

    def stored(payload: Any, index: int) -> None:
        try:
            results[index] = consume(payload, index) if consume else payload
        except Exception as error:
            errors[index] = f"{type(error).__name__}: {error}"

    def failed(message: str, index: int) -> None:
        errors[index] = message

    def done(record) -> None:
        if record.state in _STOPPED:
            job.settle_cancelled()
            return
        steps_done(results, errors)

    owner, landed = job.open_owner(label, job.guarded(done))
    owner.run(AGENT_STEPS, f"Agent: {job.tool} -- {label}", list(steps), max_parallel=max_parallel,
              cancel_token_keyword=cancel_token_keyword, on_step=stored, on_error=failed,
              on_done=landed)
