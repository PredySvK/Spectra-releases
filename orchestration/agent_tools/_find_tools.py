"""
find_measurements: the Data Pool's measurements whose text columns hold the
values the Agent named and whose number and date columns fall in the ranges
it named, page by page (mcp-tools §1.352, §1.353 b.5).

Matched by the rule a query Measurement selection uses (`resolve`), so what
the Agent finds is what a selection with the same columns would hold; the
rule is read as save_selection reads it (`resolve_selection_rule`).
"""

from typing import Any, Dict

from core.measurement_selection import MODE_QUERY, MeasurementSelection
from selection.measurement_selection import resolve
from view_models.agent_tools import MeasurementRow, build_measurement_list

from ._agent_host import AgentHost
from ._pool_columns import (
    resolve_column_values,
    resolve_pool_schema,
    resolve_pool_sources,
    resolve_shown_value,
)
from ._selection_rule import resolve_selection_rule
from ._tool_call import ToolCall
from ._tool_paging import resolve_page_window
from ._tool_path import resolve_project


def run_find_measurements(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """find_measurements(where=..., ranges=..., page=..., page_size=..., total=...) over the open project."""
    written = arguments["project"]
    resolve_project(host, written)
    schema = resolve_pool_schema(host)
    where, ranges = resolve_selection_rule(arguments, schema, written)
    sources = resolve_pool_sources(host)
    if where or ranges:
        selection = MeasurementSelection(mode=MODE_QUERY, column_values=where, ranges=ranges)
        sources = resolve(selection, sources, schema).sources
    rows = [MeasurementRow(source.id, source.relpath, source.setup_label,
                           {key: resolve_shown_value(resolve_column_values(source, key, schema))
                            for key in [*where, *ranges]})
            for source in sources]
    window = resolve_page_window(arguments, len(rows), project=written)
    call.succeed(build_measurement_list(written, rows, window, searched=bool(where or ranges)))
