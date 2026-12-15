"""What describe(what=project) tells the Agent about the open project (mcp-tools §1.353)."""

from dataclasses import dataclass
from typing import Any, Dict, List, Sequence, Tuple

from ._describe_tool import DESCRIBE, DESCRIBE_FIELD, DESCRIBE_MEASUREMENT
from ._tool_result import build_tool_result

# Every list in the summary names at most this many items; the rest is only
# counted, so a project with a thousand broken files or metadata fields does
# not flood the Agent's context (§1.353 b.1).
MAX_LISTED_ITEMS = 20

# Where a column of the Data Pool comes from, as the Agent reads it.
COLUMN_BUILT_IN = "built-in"
COLUMN_FROM_FILE = "measurement file"
COLUMN_FROM_EXCEL = "Excel"

_METADATA_FIELDS = "metadata_fields"


@dataclass(frozen=True)
class ProjectFacts:
    """
    The open project as plain values, gathered by orchestration; this module
    only words them. Every sequence is already in the order the Agent sees.
    """

    name: str
    measurements: int
    test_setups: Sequence[Tuple[str, int]] = ()          # (Test setup, measurements)
    raw_fields: Sequence[Tuple[str, str]] = ()           # (key, label)
    excel_fields: Sequence[Tuple[str, str]] = ()         # (key, label)
    selections: Sequence[str] = ()                       # Measurement selection names
    result_sets: Sequence[Tuple[str, str]] = ()          # (name, kind)
    missing_measurements: int = 0
    unreadable_files: Sequence[str] = ()                 # "<path>: <why>"
    partially_read: Sequence[str] = ()                   # "<path>: lost <what>"


def build_project_summary(project: str, facts: ProjectFacts) -> Dict[str, Any]:
    """
    The describe(what=project) result; `project` is the path as the Agent
    wrote it. Every list is `{"count": n, "items": [...]}` with at most
    MAX_LISTED_ITEMS items.
    """
    problems = len(facts.unreadable_files) + len(facts.partially_read)
    lists = {
        "test_setups": [{"name": str(label), "measurements": count}
                        for label, count in facts.test_setups],
        _METADATA_FIELDS: ([_field(key, label, COLUMN_FROM_FILE) for key, label in facts.raw_fields]
                            + [_field(key, label, COLUMN_FROM_EXCEL) for key, label in facts.excel_fields]),
        "measurement_selections": list(facts.selections),
        "result_sets": [{"name": name, "kind": kind} for name, kind in facts.result_sets],
        "unreadable_files": list(facts.unreadable_files),
        "partially_read": list(facts.partially_read),
    }
    listed = {name: build_listed(items) for name, items in lists.items()}
    return build_tool_result(
        _sentence(facts, problems),
        project=project,
        name=facts.name,
        measurements=facts.measurements,
        test_setups=listed["test_setups"],
        metadata_fields=listed[_METADATA_FIELDS],
        measurement_selections=listed["measurement_selections"],
        result_sets=listed["result_sets"],
        missing_measurements=facts.missing_measurements,
        read_problems={
            "unreadable_files": listed["unreadable_files"],
            "partially_read": listed["partially_read"],
        },
        next_step=_next_step(facts, problems,
                             [name for name, items in lists.items() if len(items) > MAX_LISTED_ITEMS]),
    )


def _sentence(facts: ProjectFacts, problems: int) -> str:
    setups = len(facts.test_setups)
    sentence = (f"Project '{facts.name}' has {_count(facts.measurements, 'measurement')} "
                f"in {_count(setups, 'Test setup')}")
    trouble = []
    if facts.missing_measurements:
        trouble.append(_count(facts.missing_measurements, "Missing measurement"))
    if problems:
        trouble.append(_count(problems, "Read problem"))
    return sentence + (f"; {', '.join(trouble)}." if trouble else ".")


def _next_step(facts: ProjectFacts, problems: int, cut: List[str]) -> str:
    step = ("Tell the user about the Missing measurements and Read problems; they are "
            "fixed in the Spectra window." if facts.missing_measurements or problems else
            "Use these Test setup, metadata field and Measurement selection names when "
            "you talk to the user about this project.")
    if cut:
        step += f" Only the first {MAX_LISTED_ITEMS} of {', '.join(cut)} are listed."
    if _METADATA_FIELDS in cut:
        step += (f' {DESCRIBE}(what="{DESCRIBE_MEASUREMENT}", name=<Source ID>) lists every metadata '
                 f'field of a measurement with its key; {DESCRIBE}(what="{DESCRIBE_FIELD}", name=<key>) '
                 f"gives one field's values.")
    if set(cut) - {_METADATA_FIELDS}:
        step += " The user sees the other lists whole in the Spectra window."
    return step


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _field(key: str, label: str, source: str) -> Dict[str, str]:
    return {"key": key, "label": label, "source": source}


def build_listed(items: Sequence[Any], limit: int = MAX_LISTED_ITEMS) -> Dict[str, Any]:
    """A list as every Agent result carries one: its count, and at most `limit` of its items."""
    return {"count": len(items), "items": list(items[:limit])}
