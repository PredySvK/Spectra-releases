"""
Agent tools, as the Agent sees them (mcp-server §1.351, mcp-tools §1.353, §1.354).

- The tool list: `TOOL_DEFINITIONS` holds every tool's `ToolDefinition`,
  one module per tool, with its project access (`PROJECT_NONE` /
  `PROJECT_READS` / `PROJECT_WRITES`, not sent to the Agent);
  `build_tool_list` gives every tool's name, description,
  input schema and annotations as MCP wire dicts; `SERVER_NAME` and
  `SERVER_INSTRUCTIONS` (the order of calls) go with it. The tool names and
  describe's kinds are constants here, so dispatch and list cannot drift.
  `TOOL_ACTIONS` declares which argument belongs to or is needed by which
  action (`ToolActions`), `TOOL_COMBINATIONS` which argument goes with which
  (`ArgumentCombination`, the four `COMBINATION_*` shapes); neither is sent to
  the Agent (mcp-tools §1.352, §1.411).
- The one shape of every answer: `build_tool_result` (`message`, the tool's
  data, `files`, `next`) and `build_tool_error` (the same plus `error` with one
  of the six codes and a required `next`); `build_internal_error` words an
  unexpected exception, with the path of the server log.
- `build_call_entry`: one tool call as one line of the server log, no data;
  `build_write_entry` one write, whether the project file took it.
- The write rules' words (mcp-project §1.355): `WINDOW_HOLDS_WARNING` on a
  read while a Spectra window holds the project, `build_window_holds_refusal`
  for a write then, `build_unsaved_write_error` when the project could not
  be saved after a write.
- `build_project_summary` words describe(what=project) from `ProjectFacts`;
  `build_listed` is the `{"count", "items"}` shape every list in them takes;
  `build_measurement_description`, `build_selection_description`,
  `build_saved_selection` (save_selection) with `build_empty_rule_error` for a
  rule that matches nothing,
  `build_result_set_description` and `build_field_values` word the other
  kinds of describe, `build_measurement_list` a page of find_measurements,
  each from facts orchestration gathered.
- compute: `build_computed_result_set` from `ComputationFacts` (curve counts,
  axis ranges, units, what was skipped -- never curve values),
  `build_computation_failure` when no curve came out;
  `build_computation_gap_lines` words the measurements a computation did not
  compute whole -- compute's, a Report's and the Dominant-order search's
  alike -- and `build_invalid_samples_warning` one with NaN gaps;
  `build_dsp_parameters_description` words describe(what=dsp_parameters).
- change_dsp_parameters: `build_dsp_parameters_change` answers with each
  value from -> to (`DSP_PARAMETER_KINDS`: the compute kinds and
  `DSP_TACHO_CLEANING`); `build_dsp_parameters_change_entry` is its line of
  the server log (mcp-project §1.358).
- evaluate: `build_evaluation_table` words one page of an `EvaluatedTable`
  -- the card's export rows (behind `EVALUATION_COLUMN` when several
  Evaluations ran), a column with one value on the page once in `same`, one
  `EvaluationFacts` per Evaluation that ran (§1.353 b.4, b.5, b.7).
- export: `build_exported_files` answers with the paths of the files
  written (`ExportedFile`), never their content; `build_values_csv` lays
  out the curves of a values export (`ValuesCurve`) as one long CSV;
  `build_files_not_written` refuses a folder that took no file (export and
  report); `build_channel_file_stem` and `build_unique_file_name` name a file of
  one channel;
  `build_export_entry` is an export's line of the server log
  (§1.353 b.1, b.6).
- report (spec #1206): `build_written_report` answers with the `.pptx`
  written and the Result sets kept (`ReportFacts`);
  `build_several_measurements_error` refuses a selection of more than one
  run, `build_fft_mismatch_error` Current DSP parameters whose FFTs differ;
  `build_window_took_report` a window that took the project mid-run,
  `build_no_dominant_orders_error` a spectrogram with nothing to cut,
  `build_report_name_error` a name that names no folder;
  a Measurement comparison (spec #1228) answers with counts
  (`build_written_comparison`, `ComparisonFacts`), refuses a bad
  dominant_count (`build_dominant_count_error`) and bad orders
  (`build_orders_error`), and `build_too_many_curves_warning` says which
  field to fix;
  `build_no_slide_master_warning` and
  `build_unused_slide_master_warning` (the built-in Slide master dresses it) are warnings, `build_kept_entry` and
  `build_take_back_failed_entry` lines of the server log.
- Import templates (mcp-tools §1.362): `build_template_check` answers a dry
  run from a `TemplateCheck` (the wizard's `FilledTemplate`, the name's
  problem, duplicate curves), `build_saved_template` a save
  and `build_template_refusal` a refused one, with the same fields;
  `build_template_reading` how a stored template reads samples,
  `build_stored_template` its JSON (TEMPLATE_BUILT_IN / _LIBRARY / _PROJECT)
  and `build_template_names` the names to start from;
  `build_unknown_templates_error` refuses Import templates nobody has, for
  describe and update_data_pool alike.
- Jobs (mcp-server §1.359): `build_job_running` answers for a job not yet
  ended, its progress in `build_job_progress`'s one spelling;
  `build_job_cancelled` is a cancelled job's `outcome`, `build_job_not_found`
  an unknown `job_id`, `build_job_refusal` open_project while a job runs.
- Spectra's own yes before a deletion or a replacement (mcp-project §1.355
  b.4): `build_needs_confirmation` holds the call with a question and a
  confirm token, which goes back in `CONFIRM_ARGUMENT`; `resolve_confirmation`
  is what the MCP binding reads of it to ask through Elicitation, and
  `build_declined` answers when the user says no (§1.354 b.4).
- Paging, the same in every paged tool (§1.353 b.5): `PAGE_ARGUMENTS` in the
  schema, `resolve_page_refusal` for a page that cannot be, `PageWindow` for
  one that can, and `build_page_fields` / `build_page_warnings` /
  `build_next_page_step` for its result.
- The project's life (mcp-project §1.355 b.3, mcp-gui-host §1.360 b.7):
  `build_data_pool_update` answers update_data_pool from a `DataPoolUpdate`
  (added, in the Data Pool, misfits, unread folders), `build_created_project`
  open_project(create) with the same facts; `build_project_exists_error`
  refuses to create over a file. `build_shown_in_spectra` once a window holds the
  project, `build_window_not_shown` when none took it in time,
  `build_window_not_started` when Spectra could not start.

Built from the standard library alone, so tools/list answers before any floor
of Spectra is imported (§1.361 b.3).

What does NOT belong here: the MCP SDK (io_modules/mcp_binding), dispatch,
argument checks and the host (orchestration/agent_tools), or gathering the
facts from the open project (orchestration/agent_tools).
"""

from ._data_pool_update import (
    DataPoolUpdate,
    build_created_project,
    build_data_pool_update,
    build_data_pool_update_failed,
    build_project_exists_error,
)
from ._spectra_window import build_shown_in_spectra, build_window_not_shown, build_window_not_started
from ._agent_jobs import (
    JOB_QUEUED,
    JOB_RUNNING,
    OUTCOME_CANCELLED,
    build_job_cancelled,
    build_job_not_found,
    build_job_progress,
    build_job_refusal,
    build_job_running,
)
from ._confirmation import (
    CONFIRM_ARGUMENT,
    CONFIRM_SCHEMA,
    OUTCOME_DECLINED,
    OUTCOME_NEEDS_CONFIRMATION,
    build_declined,
    build_delete_question,
    build_deleted,
    build_needs_confirmation,
    build_replace_question,
    resolve_confirmation,
)
from ._call_entry import MAX_LOGGED_TEXT, build_call_entry
from ._evaluation_table import (
    EVALUATION_COLUMN,
    EvaluatedTable,
    EvaluationFacts,
    build_evaluation_table,
)
from ._export_files import (
    VALUES_COLUMNS,
    ExportedFile,
    ValuesCurve,
    build_channel_file_stem,
    build_export_entry,
    build_exported_files,
    build_files_not_written,
    build_unique_file_name,
    build_values_csv,
)
from ._measurement_description import (
    MAX_DESCRIBED_ITEMS,
    ChannelFacts,
    MeasurementFacts,
    MeasurementRow,
    MetadataValue,
    SpeedRange,
    build_measurement_description,
    build_measurement_list,
)
from ._page import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    PAGE_ARGUMENTS,
    PageWindow,
    build_next_page_step,
    build_page_fields,
    build_page_warnings,
    resolve_page_refusal,
)
from ._project_summary import (
    COLUMN_BUILT_IN,
    COLUMN_FROM_EXCEL,
    COLUMN_FROM_FILE,
    MAX_LISTED_ITEMS,
    ProjectFacts,
    build_listed,
    build_project_summary,
)
from ._dsp_parameters_change import build_dsp_parameters_change, build_dsp_parameters_change_entry
from ._result_set_computation import (
    AxisFacts,
    ComputationFacts,
    build_computation_failure,
    build_computation_gap_lines,
    build_computed_result_set,
    build_invalid_samples_warning,
    build_dsp_parameters_description,
)
from ._import_template_check import (
    TEMPLATE_BUILT_IN,
    TEMPLATE_LIBRARY,
    TEMPLATE_PROJECT,
    TemplateCheck,
    build_saved_template,
    build_stored_template,
    build_template_check,
    build_template_names,
    build_template_reading,
    build_template_refusal,
    build_unknown_templates_error,
)
from ._selection_description import (
    KIND_DATE,
    KIND_NUMBER,
    KIND_TEXT,
    FieldFacts,
    ResultSetFacts,
    EmptyRuleFacts,
    SelectionFacts,
    build_empty_rule_error,
    build_field_values,
    build_result_set_description,
    build_saved_selection,
    build_selection_description,
)
from ._report import (
    ComparisonFacts,
    ReportFacts,
    build_dominant_count_error,
    build_orders_error,
    build_too_many_curves_warning,
    build_written_comparison,
    build_fft_mismatch_error,
    build_kept_entry,
    build_no_dominant_orders_error,
    build_report_name_error,
    build_several_measurements_error,
    build_no_slide_master_warning,
    build_unused_slide_master_warning,
    build_take_back_failed_entry,
    build_window_took_report,
    build_written_report,
)
from ._argument_schemas import (
    CURVES_EXAMPLE,
    CURVES_OVERALL_LEVEL,
    DSP_SOURCES,
    DSP_CURRENT,
    DSP_DEFAULTS,
)
from ._change_dsp_parameters_tool import (
    CHANGE_DSP_PARAMETERS,
    DSP_PARAMETER_KINDS,
    DSP_TACHO_CLEANING,
)
from ._compute_tool import (
    COMPUTE,
    COMPUTE_KINDS,
    COMPUTE_ORDER_CUT,
    COMPUTE_OVERALL_LEVEL,
    COMPUTE_SPECTROGRAM,
)
from ._delete_tool import (
    DELETE,
    DELETE_RESULT_SET,
    DELETE_SELECTION,
    DELETE_WHAT,
)
from ._describe_tool import (
    DESCRIBE,
    DESCRIBE_DSP_PARAMETERS,
    DESCRIBE_FIELD,
    DESCRIBE_IMPORT_TEMPLATE,
    DESCRIBE_MEASUREMENT,
    DESCRIBE_PROJECT,
    DESCRIBE_RESULT_SET,
    DESCRIBE_SELECTION,
    DESCRIBE_WHAT,
    DESCRIBE_WITHOUT_PROJECT,
)
from ._evaluate_tool import (
    AMPLITUDE_MODES,
    EVALUATE,
    EVALUATION_DOMINANT_ORDERS,
    EVALUATION_MAX,
    EVALUATION_NAMES,
    EVALUATION_TOPN_MAXIMA,
    EVALUATION_TYPED_ORDERS,
    SPECTRUM_FORMATS,
)
from ._export_tool import (
    EXPORT,
    EXPORT_FORMATS,
    EXPORT_PNG,
    EXPORT_VALUES,
    EXPORT_XLSX,
    PNG_HEIGHT,
    PNG_MAX_SIZE,
    PNG_MIN_SIZE,
    PNG_WIDTH,
)
from ._find_measurements_tool import (
    FIND_MEASUREMENTS,
)
from ._job_tool import (
    JOB,
    JOB_ACTIONS,
    JOB_CANCEL,
    JOB_STATUS,
    JOB_WAIT,
)
from ._open_project_tool import (
    OPEN_PROJECT,
)
from ._report_tool import (
    REPORT,
    REPORT_DOMINANT_COUNT,
    REPORT_MEASUREMENT_COMPARISON,
    REPORT_ORDER_ANALYSIS,
    REPORT_ORDERS,
    REPORT_PER_MEASUREMENT,
    REPORT_TEMPLATES,
)
from ._save_import_template_tool import (
    SAVE_IMPORT_TEMPLATE,
)
from ._save_project_tool import (
    SAVE_PROJECT,
)
from ._save_selection_tool import (
    SAVE_SELECTION,
)
from ._tool_definition import (
    COMBINATION_AT_LEAST_ONE,
    COMBINATION_EXACTLY_ONE,
    COMBINATION_EXCLUDES,
    COMBINATION_REQUIRES,
    PROJECT_ACCESSES,
    PROJECT_NONE,
    PROJECT_READS,
    PROJECT_WRITES,
    ArgumentCombination,
    ToolActions,
    ToolDefinition,
)
from ._tool_list import (
    SERVER_INSTRUCTIONS,
    SERVER_NAME,
    TOOL_ACTIONS,
    TOOL_COMBINATIONS,
    TOOL_DEFINITIONS,
    build_tool_list,
)
from ._update_data_pool_tool import (
    UPDATE_DATA_POOL,
)
from ._tool_result import (
    ERROR_CODES,
    FAILED,
    INTERNAL,
    INVALID_ARGUMENT,
    MAX_VALID_VALUES,
    NO_PROJECT,
    NOT_FOUND,
    REFUSED,
    build_internal_error,
    build_tool_error,
    build_tool_result,
)
from ._write_rules import (
    WINDOW_HOLDS_WARNING,
    build_unsaved_write_error,
    build_window_holds_refusal,
    build_write_entry,
)

__all__ = [
    "REPORT",
    "DSP_SOURCES",
    "DSP_CURRENT",
    "DSP_DEFAULTS",
    "REPORT_DOMINANT_COUNT",
    "REPORT_MEASUREMENT_COMPARISON",
    "REPORT_ORDER_ANALYSIS",
    "REPORT_ORDERS",
    "REPORT_PER_MEASUREMENT",
    "REPORT_TEMPLATES",
    "ComparisonFacts",
    "ReportFacts",
    "build_dominant_count_error",
    "build_orders_error",
    "build_too_many_curves_warning",
    "build_written_comparison",
    "build_fft_mismatch_error",
    "build_no_dominant_orders_error",
    "build_kept_entry",
    "build_report_name_error",
    "build_no_slide_master_warning",
    "build_unused_slide_master_warning",
    "build_take_back_failed_entry",
    "build_several_measurements_error",
    "build_window_took_report",
    "build_written_report",
    "DataPoolUpdate",
    "build_created_project",
    "build_data_pool_update",
    "build_data_pool_update_failed",
    "build_project_exists_error",
    "build_unknown_templates_error",
    "build_shown_in_spectra",
    "build_window_not_shown",
    "build_window_not_started",
    "CONFIRM_ARGUMENT",
    "CONFIRM_SCHEMA",
    "OUTCOME_DECLINED",
    "OUTCOME_NEEDS_CONFIRMATION",
    "build_declined",
    "build_delete_question",
    "build_deleted",
    "build_replace_question",
    "build_needs_confirmation",
    "resolve_confirmation",
    "DELETE",
    "DELETE_RESULT_SET",
    "DELETE_SELECTION",
    "DELETE_WHAT",
    "AMPLITUDE_MODES",
    "CURVES_EXAMPLE",
    "CURVES_OVERALL_LEVEL",
    "EVALUATE",
    "EXPORT",
    "EXPORT_FORMATS",
    "EXPORT_PNG",
    "EXPORT_VALUES",
    "EXPORT_XLSX",
    "PNG_HEIGHT",
    "PNG_MAX_SIZE",
    "PNG_MIN_SIZE",
    "PNG_WIDTH",
    "VALUES_COLUMNS",
    "ExportedFile",
    "ValuesCurve",
    "build_channel_file_stem",
    "build_export_entry",
    "build_exported_files",
    "build_files_not_written",
    "build_unique_file_name",
    "build_values_csv",
    "EVALUATION_COLUMN",
    "EVALUATION_DOMINANT_ORDERS",
    "EVALUATION_MAX",
    "EVALUATION_NAMES",
    "EVALUATION_TOPN_MAXIMA",
    "EVALUATION_TYPED_ORDERS",
    "EvaluatedTable",
    "EvaluationFacts",
    "SPECTRUM_FORMATS",
    "build_evaluation_table",
    "JOB",
    "JOB_ACTIONS",
    "JOB_CANCEL",
    "JOB_QUEUED",
    "JOB_RUNNING",
    "JOB_STATUS",
    "JOB_WAIT",
    "OUTCOME_CANCELLED",
    "build_job_cancelled",
    "build_job_not_found",
    "build_job_progress",
    "build_job_refusal",
    "build_job_running",
    "build_dsp_parameters_description",
    "build_dsp_parameters_change",
    "build_dsp_parameters_change_entry",
    "build_computed_result_set",
    "build_computation_failure",
    "build_computation_gap_lines",
    "build_invalid_samples_warning",
    "ComputationFacts",
    "AxisFacts",
    "DESCRIBE_WITHOUT_PROJECT",
    "DESCRIBE_DSP_PARAMETERS",
    "COMPUTE_KINDS",
    "COMPUTE_ORDER_CUT",
    "COMPUTE_OVERALL_LEVEL",
    "COMPUTE_SPECTROGRAM",
    "COMPUTE",
    "CHANGE_DSP_PARAMETERS",
    "DSP_PARAMETER_KINDS",
    "DSP_TACHO_CLEANING",
    "COLUMN_BUILT_IN",
    "COLUMN_FROM_EXCEL",
    "COLUMN_FROM_FILE",
    "DEFAULT_PAGE_SIZE",
    "DESCRIBE",
    "DESCRIBE_FIELD",
    "DESCRIBE_IMPORT_TEMPLATE",
    "DESCRIBE_MEASUREMENT",
    "DESCRIBE_PROJECT",
    "DESCRIBE_RESULT_SET",
    "DESCRIBE_SELECTION",
    "DESCRIBE_WHAT",
    "ERROR_CODES",
    "FAILED",
    "FIND_MEASUREMENTS",
    "INTERNAL",
    "INVALID_ARGUMENT",
    "KIND_DATE",
    "KIND_NUMBER",
    "KIND_TEXT",
    "MAX_DESCRIBED_ITEMS",
    "MAX_LISTED_ITEMS",
    "MAX_LOGGED_TEXT",
    "MAX_PAGE_SIZE",
    "MAX_VALID_VALUES",
    "NOT_FOUND",
    "NO_PROJECT",
    "OPEN_PROJECT",
    "UPDATE_DATA_POOL",
    "PAGE_ARGUMENTS",
    "ChannelFacts",
    "EmptyRuleFacts",
    "FieldFacts",
    "MeasurementFacts",
    "MeasurementRow",
    "MetadataValue",
    "PageWindow",
    "ProjectFacts",
    "REFUSED",
    "ResultSetFacts",
    "SAVE_PROJECT",
    "SAVE_IMPORT_TEMPLATE",
    "SAVE_SELECTION",
    "TOOL_ACTIONS",
    "TOOL_COMBINATIONS",
    "TOOL_DEFINITIONS",
    "ArgumentCombination",
    "COMBINATION_AT_LEAST_ONE",
    "COMBINATION_EXACTLY_ONE",
    "COMBINATION_EXCLUDES",
    "COMBINATION_REQUIRES",
    "PROJECT_ACCESSES",
    "PROJECT_NONE",
    "PROJECT_READS",
    "PROJECT_WRITES",
    "ToolDefinition",
    "ToolActions",
    "TEMPLATE_BUILT_IN",
    "TEMPLATE_LIBRARY",
    "TEMPLATE_PROJECT",
    "TemplateCheck",
    "build_saved_template",
    "build_stored_template",
    "build_template_check",
    "build_template_names",
    "build_template_reading",
    "build_template_refusal",
    "SERVER_INSTRUCTIONS",
    "SERVER_NAME",
    "SelectionFacts",
    "SpeedRange",
    "WINDOW_HOLDS_WARNING",
    "build_call_entry",
    "build_empty_rule_error",
    "build_field_values",
    "build_internal_error",
    "build_listed",
    "build_measurement_description",
    "build_measurement_list",
    "build_next_page_step",
    "build_page_fields",
    "build_page_warnings",
    "build_project_summary",
    "build_result_set_description",
    "build_saved_selection",
    "build_selection_description",
    "build_tool_error",
    "build_tool_list",
    "build_tool_result",
    "build_unsaved_write_error",
    "build_window_holds_refusal",
    "build_write_entry",
    "resolve_page_refusal",
]
