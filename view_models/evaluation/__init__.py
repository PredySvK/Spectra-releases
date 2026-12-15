"""
view_models.evaluation -- Evaluation table presentation and data shaping.

Architecture:
- View-model floor (Floor 3): How should an evaluation table be shown, without Qt?
- Table shaping: build_table_view gives one EvaluationTableView -- screen headers
  and RowCells plus export headers and rows -- so the screen, Copy and Export XLSX
  cannot disagree; its resolved_range_note says from which rpm the table's order
  cuts were evaluated. active_metadata_columns, COLUMNS. DEFAULT_SPECTRUM_FORMAT and
  DEFAULT_AMPLITUDE_MODE are what the card shows before the user switches;
  NO_VALUE_CELL is the cell of a Single value with no value. resolve_single_value is one
  Single value as the table shows it -- its curve's shown values, never in dB;
  resolve_shown_value reads an export row's value and X back as ShownValue;
  resolve_shown_cells gives its cells with Value and X rounded as shown.
- Export: to_clipboard_string, build_xlsx_bytes write an EvaluationTableView in the
  row order the screen shows.
- Curve collection: curve_identities_for_items turns already-selected graph
  items -- drawn traces, a spectrogram's ItemHeader -- into the (block, identity)
  pairs Evaluation runs over, without a dock, through the one identity of a
  graph item (view_models.trace_filter.identity_for_item). resolve_evaluation_curves
  picks those items from a graph's content: its visible curves and its Shown
  spectrogram.
- Card state: EvaluationCardState decides what the Evaluation card shows -- the
  focused dock's EvaluationConfig, staleness, the table or a message -- and
  when an EvaluationRun must start.

What does NOT belong here: Qt widgets or drawing calls (gui/), deciding what
runs (orchestration/), what project is currently open (session/), which
curves are relevant (selection/), or signal processing computation (signal_processing/).
"""

from ._evaluation_card_state import (
    NO_DOCK_MESSAGE,
    EvaluationCardState,
    EvaluationRun,
)
from ._evaluation_adapter import curve_identities_for_items, resolve_evaluation_curves
from ._evaluation_table_view import (
    COLUMNS,
    DEFAULT_AMPLITUDE_MODE,
    DEFAULT_SPECTRUM_FORMAT,
    NO_VALUE_CELL,
    EvaluationTableView,
    RowCells,
    ShownValue,
    active_metadata_columns,
    build_table_view,
    build_xlsx_bytes,
    format_single_channel_name,
    resolve_shown_cells,
    resolve_shown_value,
    resolve_single_value,
    to_clipboard_string,
)

__all__ = [
    "COLUMNS",
    "DEFAULT_AMPLITUDE_MODE",
    "DEFAULT_SPECTRUM_FORMAT",
    "EvaluationCardState",
    "EvaluationRun",
    "NO_DOCK_MESSAGE",
    "NO_VALUE_CELL",
    "EvaluationTableView",
    "RowCells",
    "ShownValue",
    "active_metadata_columns",
    "curve_identities_for_items",
    "resolve_evaluation_curves",
    "build_table_view",
    "build_xlsx_bytes",
    "format_single_channel_name",
    "resolve_shown_cells",
    "resolve_shown_value",
    "resolve_single_value",
    "to_clipboard_string",
]
