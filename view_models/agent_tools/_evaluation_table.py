"""
evaluate's answer: one page of the Evaluation table the Agent asked for, its
rows the card's Export XLSX columns with the numbers as the card shows them
(mcp-tools §1.353 b.4, b.5, b.7).

Every row is one Single value of one Evaluation, in the table's own order and
Evaluation after Evaluation; the core shaped the cells (one EvaluationTableView
per Evaluation), so this module only words the page around them -- and says a
column with one value on the whole page once, in `same`, not in every row.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Sequence, Tuple

from ._page import PageWindow, build_next_page_step, build_page_fields, build_page_warnings
from ._argument_schemas import DSP_DEFAULTS
from ._compute_tool import COMPUTE, COMPUTE_SPECTROGRAM
from ._evaluate_tool import EVALUATE, EVALUATION_TYPED_ORDERS
from ._tool_result import build_tool_result

# The column evaluate puts before the card's own: which Evaluation gave the row.
EVALUATION_COLUMN = "Evaluation"
# A selection's rows merge its measurements; comparing runs needs a row per
# measurement, which a computed spectrogram Result set gives (#1243).
_PER_MEASUREMENT_STEP = (
    "Each order's highest level over all measurements. Per measurement (to compare runs): "
    f'{COMPUTE}(kind="{COMPUTE_SPECTROGRAM}", selection=..., dsp="{DSP_DEFAULTS}") once, '
    f"then {EVALUATE} its Result set."
)


@dataclass(frozen=True)
class EvaluationFacts:
    """One Evaluation that ran: its key and label, the parameters it ran with and how many rows it gave."""

    evaluation: str
    label: str
    parameters: Mapping[str, Any]
    rows: int


@dataclass(frozen=True)
class EvaluatedTable:
    """
    Every row of what evaluate ran: `columns` are the card's export columns,
    after EVALUATION_COLUMN when more than one Evaluation ran, `rows` their
    values (numbers in the user's Display unit and prefix, rounded as the card
    shows them, None where the curve has no value). `skipped` names each Evaluation that did not run and
    why; `warnings` what could not be read. `over_selection` says the rows
    come from a Measurement selection, whose table narrows by channel.
    """

    sources: Sequence[str]
    spectrum_format: str
    evaluations: Sequence[EvaluationFacts]
    columns: Sequence[str]
    rows: Sequence[Sequence[Any]]
    skipped: Sequence[str] = ()
    warnings: Sequence[str] = field(default_factory=list)
    over_selection: bool = False


def build_evaluation_table(project: str, table: EvaluatedTable, window: PageWindow) -> Dict[str, Any]:
    """One page of `table`'s rows, `window` picking the page."""
    names = ", ".join(facts.label for facts in table.evaluations)
    whole = window.last_page == 1 and not window.total_changed
    if not window.total:
        message = f"{names} over {_quoted(table.sources)} gave no Single value."
    elif whole:
        message = f"{names} over {_quoted(table.sources)}: {window.total} Single value(s)."
    else:
        message = (f"{names} over {_quoted(table.sources)}: {window.total} Single value(s); "
                   f"this page shows {window.start + 1}-{window.stop}.")
    columns, same, rows = _split_same(table.columns, window.resolve_rows(table.rows))
    return build_tool_result(
        message,
        project=project,
        format=table.spectrum_format,
        evaluations=[{"evaluation": facts.evaluation, "parameters": dict(facts.parameters), "rows": facts.rows}
                     for facts in table.evaluations],
        **build_page_fields(window),
        **({"same": same} if same else {}),
        columns=columns,
        rows=rows,
        warnings=[*build_page_warnings(window), *table.skipped, *table.warnings],
        next_step=build_next_page_step(window, f"{EVALUATE} with the same arguments",
                                       _resolve_otherwise(table, whole)),
    )


def _split_same(columns: Sequence[str], rows: Sequence[Sequence[Any]]
                ) -> Tuple[List[str], Dict[str, Any], List[List[Any]]]:
    """
    (columns, same, rows): a column holding one value in every row of a page
    of two or more rows goes to `same` once, out of `columns` and each row.
    """
    if len(rows) < 2:
        return list(columns), {}, [list(row) for row in rows]
    constant = [all(row[index] == rows[0][index] for row in rows) for index in range(len(columns))]
    kept = [index for index, is_constant in enumerate(constant) if not is_constant]
    same = {columns[index]: rows[0][index] for index, is_constant in enumerate(constant) if is_constant}
    return [columns[index] for index in kept], same, [[row[index] for index in kept] for row in rows]


def _resolve_otherwise(table: EvaluatedTable, whole: bool) -> str:
    """
    `next` once the Agent has every page: over a Measurement selection how to
    get rows per measurement (#1243), the Evaluation it may want instead,
    and, for a table of more than one page, how to narrow it -- "" when there
    is nothing to add.
    """
    steps = []
    if table.over_selection:
        steps.append(_PER_MEASUREMENT_STEP)
    if any(EVALUATION_TYPED_ORDERS in reason for reason in table.skipped):
        steps.append(f'For the levels of chosen orders call {EVALUATE} with '
                     f'evaluation="{EVALUATION_TYPED_ORDERS}" and parameters={{"orders": [2, 4]}}.')
    if not whole:
        steps.append("Narrow the table with fewer channels in `curves`." if table.over_selection
                     else "Narrow the table with fewer result_sets or measurements.")
    return " ".join(steps)


def _quoted(names: Sequence[str]) -> str:
    shown: List[str] = [f"'{name}'" for name in names[:3]]
    if len(names) > 3:
        shown.append(f"{len(names) - 3} more")
    return ", ".join(shown)
