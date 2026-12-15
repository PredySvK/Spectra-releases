"""
What describe(what=selection | result_set | field) tells the Agent (mcp-tools
§1.352, §1.353): a Measurement selection's rule and counts, a Result set's
recipe, and a page of one column's values with their measurement counts.
"""

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from ._page import PageWindow, build_next_page_step, build_page_fields, build_page_warnings
from ._project_summary import build_listed
from ._describe_tool import DESCRIBE, DESCRIBE_FIELD, DESCRIBE_MEASUREMENT
from ._find_measurements_tool import FIND_MEASUREMENTS
from ._tool_result import INVALID_ARGUMENT, build_tool_error, build_tool_result

# The kind of a Data Pool column as the Agent reads it: text is matched by
# value (find_measurements' `where`), number and date by a range (`ranges`).
KIND_TEXT = "text"
KIND_NUMBER = "number"
KIND_DATE = "date"


@dataclass(frozen=True)
class SelectionFacts:
    """
    One Measurement selection: its rule as stored, and what a computation
    over it would run over in today's Data Pool (`measurements`, `channels`,
    the types those channels have in `channel_types`); `computation_types`
    are the types a computation takes at all. `unknown_columns` are the
    columns it names that the project does not know, for which Spectra
    refuses to compute over it.
    """

    name: str
    mode: str                                      # the stored mode, as the Agent reads it
    explicit: bool                                 # a list of Source IDs rather than a rule
    column_values: Mapping[str, Sequence[str]]
    ranges: Mapping[str, Tuple[Any, Any]]
    source_ids: Sequence[str]
    measurements: int
    channels: int
    channel_types: Sequence[str]
    unknown_columns: Sequence[str] = ()
    computation_types: Sequence[str] = ()


def build_selection_description(project: str, facts: SelectionFacts) -> Dict[str, Any]:
    """The describe(what=selection) result; `project` is the path as the Agent wrote it."""
    return build_tool_result(
        f"Measurement selection '{facts.name}' covers {_covers(facts)}.",
        project=project,
        **_selection_fields(facts),
        next_step=_LIST_ITS_MEASUREMENTS,
    )


def build_saved_selection(project: str, facts: SelectionFacts, *, existed: bool,
                          replaced: bool = False) -> Dict[str, Any]:
    """
    The save_selection result: the selection as describe tells it, `existed`
    when the project already had it under this name with this rule and
    nothing was written, `replaced` when it took the place of one with
    another rule, after the user said yes (mcp-project §1.355 b.1).
    """
    covers = _covers(facts)
    if existed:
        message = (f"The project already has the Measurement selection '{facts.name}' with this "
                   f"rule; it covers {covers}.")
    elif replaced:
        message = f"Replaced the Measurement selection '{facts.name}'; it now covers {covers}."
    else:
        message = f"Saved the Measurement selection '{facts.name}'; it covers {covers}."
    return build_tool_result(message, project=project, saved=not existed,
                             **_selection_fields(facts), next_step=_LIST_ITS_MEASUREMENTS)


def _covers(facts: SelectionFacts) -> str:
    covers = (f"{facts.measurements} measurement(s) and {facts.channels} channel(s) that a "
              f"computation runs over")
    return f"{covers} ({', '.join(facts.channel_types)})" if facts.channel_types else covers


_LIST_ITS_MEASUREMENTS = (f"{FIND_MEASUREMENTS} with `where` set to this rule's columns lists its "
                          f"measurements by Source ID.")


def _selection_fields(facts: SelectionFacts) -> Dict[str, Any]:
    """What every answer about one Measurement selection says of it: its rule and its counts."""
    if facts.explicit:
        rule: Dict[str, Any] = {"mode": facts.mode, "source_ids": build_listed(facts.source_ids)}
    else:
        rule = {"mode": facts.mode,
                "columns": {key: list(values) for key, values in facts.column_values.items()},
                "ranges": {key: list(bounds) for key, bounds in facts.ranges.items()}}
    warnings = []
    if facts.unknown_columns:
        warnings.append(
            f"It names column(s) the project does not know ({', '.join(facts.unknown_columns)}); "
            f"Spectra refuses to compute over it until the user fixes it in the Selection editor.")
    return {"name": facts.name, "rule": rule, "measurements": facts.measurements,
            "channels": facts.channels, "channel_types": list(facts.channel_types),
            "warnings": warnings}


@dataclass(frozen=True)
class EmptyRuleFacts:
    """
    Why a rule save_selection was given matches nothing, the first reason
    found: a text column without the values asked for (`key`, `missing`,
    `values` -- the column's values, the likely ones first), a number or date
    column with nothing in its range (`key`, `span` -- the Data Pool's lowest
    and highest, None when no measurement has a value), measurements that fit but have no channel a computation runs
    over (`fitting`), or else columns that each match but never together.
    """

    key: str = ""
    missing: Sequence[str] = ()
    values: Sequence[Any] = ()
    span: Optional[Tuple[Any, Any]] = None
    fitting: int = 0
    channel_types: Sequence[str] = ()


def build_empty_rule_error(project: str, name: str, facts: EmptyRuleFacts) -> Dict[str, Any]:
    """The invalid_argument of a rule that matches no measurement (mcp-tools §1.354 b.2)."""
    refused = f"The Measurement selection '{name}' was not saved: "
    if facts.missing:
        return build_tool_error(
            INVALID_ARGUMENT,
            refused + f"no measurement has {', '.join(repr(v) for v in facts.missing)} in the "
                      f"column '{facts.key}'.",
            project=project, valid=list(facts.values),
            next_step=f"Use values the column has (valid lists them, similar ones first); "
                      f'{DESCRIBE}(what="{DESCRIBE_FIELD}", name="{facts.key}") lists them all.')
    if facts.key and facts.span is None:
        return build_tool_error(
            INVALID_ARGUMENT,
            refused + f"no measurement in the Data Pool has a value in the column '{facts.key}'.",
            project=project,
            next_step=f"Leave '{facts.key}' out of the rule, or ask the user where its values are.")
    if facts.span is not None:
        low, high = facts.span
        return build_tool_error(
            INVALID_ARGUMENT,
            refused + f"no measurement has '{facts.key}' in the range given; the Data Pool's "
                      f"values run from {low} to {high}.",
            project=project, valid=[low, high],
            next_step=f"Send a range of '{facts.key}' that overlaps {low} to {high}.")
    if facts.fitting:
        return build_tool_error(
            INVALID_ARGUMENT,
            refused + f"{facts.fitting} measurement(s) fit the rule, but none has a channel of "
                      f"type {', '.join(facts.channel_types)} that a computation runs over.",
            project=project,
            next_step="Tell the user; pick measurements with such channels "
                      f"({FIND_MEASUREMENTS} and {DESCRIBE}(what=\"{DESCRIBE_MEASUREMENT}\") show them).")
    return build_tool_error(
        INVALID_ARGUMENT,
        refused + "each column of the rule matches some measurements, but no measurement "
                  "matches them all.",
        project=project,
        next_step=f"Call {FIND_MEASUREMENTS} with the columns one at a time to see which values "
                  f"go together, then save a rule that matches.")


@dataclass(frozen=True)
class ResultSetFacts:
    """One Result set as the project lists it; `kind` is its Block kind key (mcp-tools §1.352)."""

    name: str
    kind: str
    status: str                                    # complete | partial | failed
    created_utc: str
    source_ids: Sequence[str]
    all_channels: bool
    parameters: Mapping[str, Any]
    folder: str


def build_result_set_description(project: str, facts: ResultSetFacts) -> Dict[str, Any]:
    """The describe(what=result_set) result; `project` is the path as the Agent wrote it."""
    return build_tool_result(
        f"Result set '{facts.name}' ({facts.kind}, {facts.status}) holds results of "
        f"{len(facts.source_ids)} measurement(s).",
        project=project,
        name=facts.name,
        kind=facts.kind,
        status=facts.status,
        created_utc=facts.created_utc,
        measurements=build_listed(facts.source_ids),
        all_channels=facts.all_channels,
        parameters=dict(facts.parameters),
        folder=facts.folder,
        next_step=(f'Its measurements are named by Source ID; {DESCRIBE}(what="{DESCRIBE_MEASUREMENT}", '
                   f"name=<Source ID>) tells one in full."),
    )


@dataclass(frozen=True)
class FieldFacts:
    """
    One column of the Data Pool: `values` are every value it has, in the
    core's order, each with how many measurements carry it. `kind` is
    KIND_TEXT, KIND_NUMBER or KIND_DATE.
    """

    key: str
    label: str
    kind: str
    source: str                                    # COLUMN_BUILT_IN | _FROM_FILE | _FROM_EXCEL
    values: Sequence[Tuple[Any, int]]


def build_field_values(project: str, facts: FieldFacts, window: PageWindow) -> Dict[str, Any]:
    """One page of describe(what=field); `project` is the path as the Agent wrote it."""
    if facts.kind == KIND_TEXT:
        use = (f"Pass values from here to {FIND_MEASUREMENTS}(where={{\"{facts.key}\": [...]}}); "
               f'"(Empty)" matches measurements with no value.')
    else:
        bound = "number" if facts.kind == KIND_NUMBER else '"YYYY-MM-DD"'
        use = (f"Find measurements in a span of this column with {FIND_MEASUREMENTS}"
               f"(ranges={{\"{facts.key}\": [<low {bound}>, <high {bound}>]}}).")
    return build_tool_result(
        f"The column '{facts.label}' has {window.total} distinct value(s) in the Data Pool.",
        project=project,
        key=facts.key,
        label=facts.label,
        kind=facts.kind,
        source=facts.source,
        **build_page_fields(window),
        values=[{"value": value, "measurements": count}
                for value, count in window.resolve_rows(facts.values)],
        warnings=build_page_warnings(window),
        next_step=build_next_page_step(
            window, f'{DESCRIBE}(what="{DESCRIBE_FIELD}", name="{facts.key}")', use),
    )
