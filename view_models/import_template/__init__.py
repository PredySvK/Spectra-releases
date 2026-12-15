"""
view_models.import_template -- the import wizard's state and preview, without Qt.

- build_template_edit_summary: the consequences of replacing a project's copy
  of a template by the edited one -- the fields that disappear or are renamed,
  and the Filter cards and evaluations that use them (`TemplateEditSummary`).
- WizardEnding: how the wizard ends (library, misfit or project) -- the actions it
  offers (`resolve_actions`), why one cannot be used yet (`resolve_problem`), the
  template it opens on (`resolve_opening_template`: a built-in one under a copy's
  name) and how a finished one saved (`resolve_saved_as`).
- resolve_library_save_problem: why a template cannot go into the library
  under a name (a built-in's). resolve_amplitude_unit_options: the units step 2
  offers for the amplitude.
- build_duplicate_groups: the wizard's optional duplicate check on the first
  sample (same channel, same order, equal values after conversion to RMS,
  whatever the other metadata). `TemplateWizard.keep_duplicates` writes the
  user's choice (keep one copy per group) into the template as the sheets and
  channels it reads. It never runs at scan.
- TemplateWizard: the wizard's state (#1028) -- several samples from the
  start, the step 1 answers the files cannot give (`SampleAnswers`), the step 2
  table set by clicking a row (`TableChoices`), the suggested name and file
  pattern (`resolve_name_suggestion`), the template they make, and why
  Next or Save is off (`resolve_step_problem`). build_sample_preview: its
  preview of every sample, pure for a worker (`SamplePreview`: a tab per file
  and sheet, every channel, the skipped sheets and what the headings state).
- RoleSlots (`TemplateWizard.slots`, #1031-#1033, #1040): all of step 3 -- the
  roles the chips take (`SampleRoles`, guessed first from how each chip of
  `SamplePreview.chips` changes across the samples, CHIP_*), the chips' own
  cuts, the selected channel. The GUI names a chip as it is shown (`ShownChip`)
  or by its place in a slot; RoleSlots counts it from the start or the end and
  matches it in that channel's text. What step 3 draws is `resolve_view()`
  (`RolesView`), `resolve_sheet_texts` and `resolve_text` (`TextView`); the field
  and cut dialogs get `FieldAsk` (`FieldOffer`, `build_metadata_field`) and
  `CutAsk` (`CutOffer`). Its listener is told ROLES_*.
- build_filled_template (#1178): an Import template from a draft dict and
  samples without the window, through TemplateWizard -- the left-out fields
  filled by the wizard's guesses and said (`FilledTemplate.filled`), step 4's
  Channel preview and every problem; the samples are read with
  `build_draft_text_format`. resolve_listed_sheets: the sheets a "listed"
  rule starts with (the ones the preview reads), for step 2 and the draft.
- ChannelPreview: the table of steps 3 and 4, one row per channel with what the
  template makes of it (`RolesView.channel_preview`, `build_read_channel_preview`
  for step 4: what the reader read, with the skipped sheets and misfit files).

What does NOT belong here: Qt widgets and colours (gui/), reading the sample
or writing the template file (io_modules/import_template).
"""

from view_models.import_template._duplicates import (
    DuplicateCopy,
    DuplicateGroup,
    build_duplicate_groups,
    resolve_kept_copies,
)
from view_models.import_template._edit_summary import (
    FieldConsequence,
    TemplateEditSummary,
    build_template_edit_summary,
)
from view_models.import_template._ending import (
    ACTION_APPLY,
    ACTION_SAVE,
    ACTION_SAVE_AS_NEW,
    ENDING_LIBRARY,
    ENDING_MISFIT,
    ENDING_PROJECT,
    SAVED_NEW,
    SAVED_APPLIED,
    WizardEnding,
)
from view_models.import_template._channel_preview import ChannelPreview, build_read_channel_preview
from view_models.import_template._chip_cuts import CutOffer
from view_models.import_template._filled_template import (
    FilledField,
    FilledTemplate,
    build_filled_template,
    build_draft_text_format,
)
from view_models.import_template._role_slots import (
    CHIP_ONE_VALUE,
    ROLES_CHANGED,
    ROLES_CUT,
    ROLES_REFUSED,
    ROLES_SELECTED,
    CutAsk,
    FieldAsk,
    RoleSlots,
    RolesView,
    ShownChip,
    TextView,
)
from view_models.import_template._sample_chips import (
    CHIP_BETWEEN_FILES,
    CHIP_BETWEEN_SHEETS,
    CHIP_IN_COLUMNS,
    CHIP_MISSING,
    CHIP_ROLE_KINDS,
    CHIP_SAME,
    FieldOffer,
    SampleChips,
    SampleRoles,
    build_metadata_field,
)
from view_models.import_template._sample_preview import (
    NOT_BY_SHEET_RULE,
    SampleChannel,
    SamplePreview,
    SampleSheet,
    SampleUnits,
    SkippedSampleSheet,
    build_sample_preview,
    resolve_listed_sheets,
    resolve_sample_label,
)
from view_models.import_template._wizard import (
    QUESTION_AMPLITUDE,
    QUESTION_CHANNEL_TYPE,
    QUESTION_SOURCE_FORMAT,
    QUESTION_DATA_KIND,
    QUESTION_ORIGIN,
    QUESTION_TIME,
    QUESTION_VALUES,
    STALE_PREVIEW,
    STEP_CHECK,
    STEP_ROLES,
    STEP_SAMPLES,
    STEP_TABLE,
    TIME_FIXED_RATE,
    TIME_FROM_COLUMN,
    TIME_RATE_FROM_TEXT,
    TIME_SOURCES,
    SampleAnswers,
    TemplateWizard,
    TableChoices,
    resolve_amplitude_unit_options,
    resolve_library_save_problem,
    resolve_name_suggestion,
)
__all__ = [
    "STALE_PREVIEW",
    "ChannelPreview",
    "build_read_channel_preview",
    "CHIP_BETWEEN_FILES",
    "CHIP_BETWEEN_SHEETS",
    "CHIP_IN_COLUMNS",
    "CHIP_MISSING",
    "CHIP_ROLE_KINDS",
    "CHIP_SAME",
    "CHIP_ONE_VALUE",
    "ROLES_CHANGED",
    "ROLES_CUT",
    "ROLES_REFUSED",
    "ROLES_SELECTED",
    "CutAsk",
    "CutOffer",
    "FieldAsk",
    "FieldOffer",
    "RoleSlots",
    "RolesView",
    "SampleChips",
    "SampleRoles",
    "ShownChip",
    "TextView",
    "build_metadata_field",
    "ACTION_APPLY",
    "ACTION_SAVE",
    "ACTION_SAVE_AS_NEW",
    "ENDING_LIBRARY",
    "ENDING_MISFIT",
    "ENDING_PROJECT",
    "DuplicateCopy",
    "DuplicateGroup",
    "FieldConsequence",
    "NOT_BY_SHEET_RULE",
    "QUESTION_AMPLITUDE",
    "QUESTION_CHANNEL_TYPE",
    "QUESTION_SOURCE_FORMAT",
    "QUESTION_DATA_KIND",
    "QUESTION_ORIGIN",
    "QUESTION_TIME",
    "QUESTION_VALUES",
    "SAVED_NEW",
    "SAVED_APPLIED",
    "STEP_CHECK",
    "STEP_ROLES",
    "STEP_SAMPLES",
    "STEP_TABLE",
    "SampleAnswers",
    "SampleChannel",
    "SamplePreview",
    "SampleSheet",
    "SampleUnits",
    "TemplateWizard",
    "SkippedSampleSheet",
    "TIME_FIXED_RATE",
    "TIME_FROM_COLUMN",
    "TIME_RATE_FROM_TEXT",
    "TIME_SOURCES",
    "TableChoices",
    "TemplateEditSummary",
    "WizardEnding",
    "build_sample_preview",
    "build_template_edit_summary",
    "build_duplicate_groups",
    "resolve_kept_copies",
    "resolve_amplitude_unit_options",
    "resolve_library_save_problem",
    "resolve_name_suggestion",
    "resolve_sample_label",
    "resolve_listed_sheets",
    "FilledField",
    "FilledTemplate",
    "build_filled_template",
    "build_draft_text_format",
]
