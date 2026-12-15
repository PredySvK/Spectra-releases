"""
save_selection: the Agent stores a Measurement selection -- a rule over the
Data Pool's columns -- and learns at once what a computation over it runs
on (mcp-tools §1.352 b.3).

Stored by the click's own function (`ProjectSession.save_selection`,
mcp-server §1.351 b.6). An existing name with the same rule returns that
selection and writes nothing; with another rule it is replaced only after
the user said yes (`confirm_change`, mcp-project §1.355 b.1). A rule that
matches nothing is refused with the values the Data Pool has -- before
anyone is asked.
"""

from typing import Any, Dict, Sequence, Tuple

from core.measurement_selection import MODE_QUERY, MeasurementSelection
from selection.measurement_selection import resolve
from selection.source_facets import EMPTY_FACET_VALUE
from view_models.agent_tools import (
    SAVE_SELECTION,
    EmptyRuleFacts,
    SelectionFacts,
    build_empty_rule_error,
    build_replace_question,
    build_saved_selection,
)

from ._agent_host import AgentHost
from ._confirmations import confirm_change, resolve_project_name
from ._describe_tools import resolve_selection_facts
from ._project_lookup import rank_likely_names
from ._pool_columns import resolve_pool_schema, resolve_pool_sources, resolve_value_counts
from ._selection_rule import resolve_selection_rule
from ._tool_call import ToolCall, ToolError, build_invalid_argument
from ._write_rules import run_write

_SELECTION = "Measurement selection"


def run_save_selection(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """save_selection(name=..., where=..., ranges=...) in the open project; the write rules ran before."""
    written = arguments["project"]
    name = arguments["name"].strip()
    if not name:
        raise build_invalid_argument(written, "A Measurement selection needs a name.", "Call again with a `name`.")
    schema = resolve_pool_schema(host)
    where, ranges = resolve_selection_rule(arguments, schema, written)
    selection = MeasurementSelection(name=name, mode=MODE_QUERY, column_values=where, ranges=ranges)
    existing = host.session.find_selection(name)
    if existing is not None and resolve_rule_key(existing) == resolve_rule_key(selection):
        call.succeed(build_saved_selection(written, resolve_selection_facts(host, existing),
                                           existed=True))
        return
    facts = resolve_selection_facts(host, selection)
    if facts.measurements == 0:
        raise ToolError(build_empty_rule_error(written, name,
                                                _resolve_empty_rule(host, selection, schema, facts)))
    if existing is not None:
        now = resolve_selection_facts(host, existing)
        question = build_replace_question(
            _SELECTION, name, resolve_project_name(host, written),
            detail=f"It covers {now.measurements} measurement(s) now; the new rule covers "
                   f"{facts.measurements}.")
        if not confirm_change(call, host, arguments, action="replace", target=(_SELECTION, name),
                              state=resolve_rule_key(existing), question=question):
            return
    try:
        host.session.save_selection(selection)
    except ValueError as error:     # the name the session refuses, the reserved one
        raise build_invalid_argument(written, str(error), "Call again with another `name`.") from error
    done = "replaced" if existing is not None else "saved"
    run_write(call, host, SAVE_SELECTION, written, f"{_SELECTION} '{name}' {done}",
              lambda: call.succeed(build_saved_selection(written, facts, existed=False,
                                                         replaced=existing is not None)))


def resolve_rule_key(selection: MeasurementSelection) -> Tuple[Any, ...]:
    """A selection's rule, the order of a column's values aside: what makes two the same."""
    return (selection.mode,
            {key: frozenset(values) for key, values in selection.column_values.items()},
            {key: tuple(bounds) for key, bounds in selection.ranges.items()},
            tuple(selection.source_ids), selection.channel_identities)


def _resolve_empty_rule(host: AgentHost, selection: MeasurementSelection,
                        schema: Dict[str, Dict[str, Any]], facts: SelectionFacts) -> EmptyRuleFacts:
    """
    Why `selection` covers no measurement, its first reason: a column that
    alone matches nothing, by the rule a selection itself resolves with;
    else measurements without a channel a computation runs over; else
    columns that never match together.
    """
    sources = resolve_pool_sources(host)

    def matches(**rule: Any) -> Sequence[Any]:
        return resolve(MeasurementSelection(mode=MODE_QUERY, **rule), sources, schema).sources

    for key, values in selection.column_values.items():
        if not matches(column_values={key: values}):
            names = [str(value) for value, _count in resolve_value_counts(sources, key, schema)]
            missing = [value for value in values if value not in names] or list(values)
            return EmptyRuleFacts(key=key, missing=missing, values=rank_likely_names(missing[0], names))
    for key, bounds in selection.ranges.items():
        if not matches(ranges={key: bounds}):
            values = [value for value, _count in resolve_value_counts(sources, key, schema)
                      if value != EMPTY_FACET_VALUE]
            return EmptyRuleFacts(key=key, span=(min(values), max(values)) if values else None)
    fitting = matches(column_values=selection.column_values, ranges=selection.ranges)
    if fitting:
        return EmptyRuleFacts(fitting=len(fitting), channel_types=facts.computation_types)
    return EmptyRuleFacts()
