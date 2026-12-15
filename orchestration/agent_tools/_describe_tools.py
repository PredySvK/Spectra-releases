"""
describe(what=...) over the open project (mcp-tools §1.352): the project, one
measurement by Source ID, one Measurement selection or Result set by name, or
one column's values page by page.

Read only, and every fact comes from where the window reads it: a selection's
counts from the scope a computation would run over, a measurement's speed
range from the one tacho read a computation uses.

describe(what=measurement) is a job (mcp-server §1.359): its speed range
reads one tacho channel of one file on the host's job runner, so a GUI
host's window never waits for the file; it answers within the call unless
the read takes longer than the first wait. Every other `what` answers at once.
"""

import math
import os
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np

from core.jobs import job_step
from core.measurement_selection import MODE_EXPLICIT, MeasurementSelection
from core.models import READING_WAVEFORM, ChannelMetadata, resolve_channel_reading
from io_modules.project_store import project_folder
from orchestration.batch import resolve_selection_scope
from orchestration.tacho import read_tacho
from session.trace_resolution import DeadLink
from selection.channel_identity import format_channel_name
from selection.measurement_selection import resolve_unknown_columns
from view_models.agent_tools import (
    COLUMN_BUILT_IN,
    DESCRIBE,
    DESCRIBE_FIELD,
    DESCRIBE_MEASUREMENT,
    DESCRIBE_PROJECT,
    DESCRIBE_RESULT_SET,
    DESCRIBE_SELECTION,
    ChannelFacts,
    FieldFacts,
    MeasurementFacts,
    MetadataValue,
    ResultSetFacts,
    SelectionFacts,
    SpeedRange,
    build_field_values,
    build_measurement_description,
    build_project_summary,
    build_result_set_description,
    build_selection_description,
)

from ._agent_host import AgentHost
from ._agent_jobs import AgentJob, run_as_job, run_job_steps
from ._pool_columns import (
    resolve_column_values,
    resolve_pool_columns,
    resolve_pool_schema,
    resolve_pool_sources,
    resolve_shown_value,
    resolve_value_counts,
)
from ._project_lookup import rank_likely_names, resolve_result_set, resolve_selection, resolve_source
from ._project_tools import build_project_facts
from ._tool_call import ToolCall, build_invalid_argument
from ._tool_paging import resolve_page_window
from ._tool_path import resolve_project


def run_describe(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """describe(what=...); `what` is one of DESCRIBE_WHAT, the schema checked it."""
    written = arguments["project"]
    resolve_project(host, written)
    what = arguments["what"]
    if what == DESCRIBE_PROJECT:
        call.succeed(build_project_summary(written, build_project_facts(host)))
        return
    # The common argument check saw to `name` and to arguments this `what` does not take (mcp-tools §1.352).
    name = arguments["name"]
    if what == DESCRIBE_MEASUREMENT:
        _run_describe_measurement(call, host, written, name)
        return
    call.succeed(_DESCRIBES[what](host, written, name, arguments))


def _run_describe_measurement(call: ToolCall, host: AgentHost, written: str, source_id: str) -> None:
    """describe(what=measurement) as a job: the facts on the owning thread, the tacho on the job's runner."""
    session = host.session
    entry = resolve_source(host, written, source_id, DESCRIBE)

    def work(job: AgentJob) -> None:
        path = session.source_location.path_for_entry(entry.id)
        run = host.pool.run_lookup(path) if path else None
        if isinstance(run, DeadLink):
            run = None
        schema = resolve_pool_schema(host)
        file = run.file_path if run is not None else entry.relpath
        # A Missing measurement keeps its run in the pool; its file is not there to read.
        if run is not None and host.pool.is_missing(run.file_path):
            run = None

        def described(results, errors) -> None:
            speed, speed_problem = results[0] if results else (None, "")
            if errors:
                speed, speed_problem = None, errors[0]
            job.succeed(build_measurement_description(written, MeasurementFacts(
                source_id=entry.id,
                file=file,
                test_setup=entry.setup_label,
                loaded=run is not None,
                channels=[_channel_facts(label, facts) for label, facts in entry.channels.items()],
                metadata=[MetadataValue(column.key, column.label,
                                        resolve_shown_value(resolve_column_values(entry, column.key, schema)))
                          for column in resolve_pool_columns(schema) if column.source != COLUMN_BUILT_IN],
                speed=speed,
                speed_problem=speed_problem,
                lost_parts=[part.describe() for part in (run.lost_parts if run is not None else ())],
            )))

        steps = [job_step(f"Tacho of '{entry.id}'", _read_speed_range, run)] if run is not None else []
        run_job_steps(job, "read the tacho", steps, described)

    run_as_job(call, written, work)


def _channel_facts(label: str, facts: Dict[str, Any]) -> ChannelFacts:
    channel = ChannelMetadata.from_dict(facts)
    rate = float(channel.sampling_rate or 0.0)
    points = int(channel.num_pts or 0)
    reading = resolve_channel_reading(channel)
    return ChannelFacts(
        name=format_channel_name(channel.name or label), type=channel.type, unit=channel.unit,
        sampling_rate=rate, duration=points / rate if rate > 0 and points > 0 else 0.0,
        reading="" if reading == READING_WAVEFORM else reading)


def _read_speed_range(run) -> Tuple[Optional[SpeedRange], str]:
    """
    The run's speed range off its tacho as recorded -- before Tacho cleaning
    -- read the way a computation reads it; no tacho is no range, a tacho
    that fails to read is the reason.
    """
    try:
        block = read_tacho(run)
    except Exception as error:      # noqa: BLE001 -- a broken file is a fact to report, not a failure
        return None, f"{type(error).__name__}: {error}"
    if block is None:
        return None, ""
    values = np.asarray(block.values, dtype=float)
    values = values[np.isfinite(values)]
    if not values.size:
        return None, "the tacho has no values."
    low, high = float(values.min()), float(values.max())
    if not (math.isfinite(low) and math.isfinite(high)):
        return None, "the tacho has no finite values."
    return SpeedRange(block.name, low, high, block.value_unit), ""


def _describe_selection(host: AgentHost, written: str, name: str, _arguments) -> Dict[str, Any]:
    selection = resolve_selection(host, written, name, DESCRIBE)
    return build_selection_description(written, resolve_selection_facts(host, selection))


def resolve_selection_facts(host: AgentHost, selection: MeasurementSelection) -> SelectionFacts:
    """
    A Measurement selection's rule and what a computation over it runs over
    in today's Data Pool: the scope a computation itself resolves, so the
    counts describe and save_selection give are the run's.
    """
    schema = resolve_pool_schema(host)
    scope = resolve_selection_scope(selection, host.pool.loaded_runs,
                                    host.session.source_location.entries_by_path, schema)
    return SelectionFacts(
        name=selection.name, mode=selection.mode, explicit=selection.mode == MODE_EXPLICIT,
        column_values=selection.column_values, ranges=selection.ranges,
        source_ids=selection.source_ids,
        measurements=scope.measurement_count, channels=scope.channel_count,
        channel_types=sorted(scope.covered_channel_types),
        computation_types=sorted(scope.channel_types),
        unknown_columns=resolve_unknown_columns(selection, schema))


def _describe_result_set(host: AgentHost, written: str, name: str, _arguments) -> Dict[str, Any]:
    session = host.session
    result_set = resolve_result_set(host, written, name, DESCRIBE)
    return build_result_set_description(written, ResultSetFacts(
        name=result_set.label, kind=result_set.kind, status=result_set.status,
        created_utc=result_set.created_utc, source_ids=list(result_set.source_ids),
        all_channels=result_set.all_channels, parameters=result_set.params,
        folder=os.path.join(project_folder(session.path or written), result_set.file)))


def _describe_field(host: AgentHost, written: str, key: str, arguments) -> Dict[str, Any]:
    schema = resolve_pool_schema(host)
    columns = {column.key: column for column in resolve_pool_columns(schema)}
    column = columns.get(key)
    if column is None:
        raise build_invalid_argument(
            written, f"The Data Pool has no column with the key '{key}'.",
            f'Use a key from describe(what="{DESCRIBE_PROJECT}") or a built-in identity.* key.',
            valid=rank_likely_names(key, list(columns)))
    values = resolve_value_counts(resolve_pool_sources(host), key, schema)
    window = resolve_page_window(arguments, len(values), project=written)
    return build_field_values(written, FieldFacts(column.key, column.label, column.kind, column.source,
                                                  values), window)


_DESCRIBES: Dict[str, Callable[[AgentHost, str, str, Dict[str, Any]], Dict[str, Any]]] = {
    DESCRIBE_SELECTION: _describe_selection,
    DESCRIBE_RESULT_SET: _describe_result_set,
    DESCRIBE_FIELD: _describe_field,
}
