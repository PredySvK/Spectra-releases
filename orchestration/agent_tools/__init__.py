"""
Agent tools: what a tool call runs, against which host (mcp-server §1.351).

`AgentToolCore(host)` is the tools' side of one host -- one core per host, so
a window host and a headless host in one process share nothing: it keeps the
register of the Agent's jobs and of confirm tokens, and its
`call(name, arguments, reply)` runs one call on the host's owning thread: it
checks the arguments against the tool's schema, checks every path once
(absolute, or relative inside the Project folder) and `project` against the
open project by project identity, and answers through
`reply(result, is_error)` exactly once -- now or from a host's callback. It
never waits and lets no exception out: an unexpected one is an `internal`
error with an id and the path of the host's log, its traceback in that log
(§1.354). Every answer leaves one line in the log: tool, arguments in short,
duration and how it ended (mcp-gui-host §1.361 b.7).

A host gives the tools what `AgentHost` names; opening a project ends in a
`ProjectOpening`, a refusal being data; the running Spectra windows are one
port, `RunningWindows` (`LocalRunningWindows` for the headless host). `HeadlessHost` is the Qt-free part of
the headless host spectra_mcp.py runs: a `ProjectSession` and a `DataPool`,
opened through the window's project swap; its `PngRenderer` comes from
spectra_mcp.py, which starts Qt only at the first PNG.

Every call over the open project goes through the write rules
(mcp-project §1.355, `_write_rules`): the host prepares it (`ProjectAccess`:
does a window hold the project, was it re-read from disk) -- a read beside a
window gets a note, a write is refused -- and keeps every write
(`WriteKeeping`: headless saves, or drops the write when it cannot); every
write leaves its own line in the log.

Tools so far: open_project (also `create` -- a new project saved by the
window's Save As, never over a file -- with its `data_folders`, and
`show_in_spectra` -- a Spectra window started on it, answered once the
window holds its claim, `_spectra_window`), update_data_pool (a Refresh,
then an Add with existing Import templates, `_data_pool_tools`), describe (project, measurement, selection,
result_set, field, dsp_parameters -- the last needs no project),
find_measurements, save_selection, compute (a Result set by the Calculate &
Save path, with the Current DSP parameters and `overrides`), evaluate
(the Evaluation card's rows over Result sets and Imported results), export
(values CSV, the card's XLSX or PNGs into a new folder, the graph put
together by Load Result Sets' plan, every file written atomically, only the
paths answered), delete (a Measurement selection or a Result set, by the
click's own session functions), job and save_project.

A deletion, and a save_selection or compute that would replace what an
existing name holds, changes nothing until the call carries a confirm token
Spectra issued for exactly that change (mcp-project §1.355, `_confirmations`):
`AgentConfirmations` is the core's register of tokens on the host's clock, each
random, good once and for CONFIRM_TTL_S, bound to tool, action, target,
project, the target's state and the call's other arguments; without one the
call answers `needs_confirmation`, which the MCP binding asks through
Elicitation where the Client has it. The question comes once every other
check of the call passed, and before a job starts.

compute, evaluate, export and describe(what=measurement) run as jobs
(mcp-server §1.359): their reads and computations go to the host's job
runner (`run_job_steps`, `_curve_reads`, `run_computation`), a PNG and the
files stay on the owning thread. So do update_data_pool and the data folders
of open_project(create): the Data Pool's ingest on the job runner
(`AgentHost.start_ingest`). Each piece of a job's runner work is the work
of the project as opened when the job began (`AgentJob.open_owner`): one
cancelled, whose project was read again or a window took meanwhile, keeps
nothing -- an update reads the project again from its file -- and a job
whose owner ended answers `cancelled` with the reason. `AgentJobs` is the core's
register of jobs over the host's job runner and its clock (`After`); jobs run one
at a time, a call waits for its job up to 20 s and then answers with the
`job_id`, which job(status | wait | cancel) follows. open_project is
refused while a job runs. A paged tool pages through
`resolve_page_window`; the Data Pool's measurements, columns and values come
in one order from one reader (`_pool_columns`).

What does NOT belong here: the tool list and the wording of results
(view_models/agent_tools), the MCP SDK (io_modules/mcp_binding), threads, Qt
and the process (spectra_mcp.py), or the GUI host (gui/).
"""

from ._agent_host import AgentHost, PngRenderer, ProjectAccess, ProjectOpening, RunningWindows, WriteKeeping
from ._agent_jobs import After, AgentJobs
from ._confirmations import AgentConfirmations
from ._headless_host import HeadlessHost, LocalRunningWindows
from ._tool_call import ToolProgress, ToolReply
from ._tool_dispatch import AgentToolCore

__all__ = [
    "After",
    "AgentConfirmations",
    "AgentHost",
    "AgentJobs",
    "AgentToolCore",
    "HeadlessHost",
    "LocalRunningWindows",
    "PngRenderer",
    "ProjectAccess",
    "ProjectOpening",
    "RunningWindows",
    "ToolProgress",
    "ToolReply",
    "WriteKeeping",
]
