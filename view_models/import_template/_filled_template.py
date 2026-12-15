"""
An Import template from a draft and samples, without the wizard's window
(mcp-tools §1.362 point 8): the one way a template written outside the wizard
becomes the filled template, step 4's Channel preview and its problems.

The draft is a template dict of format 2 (the library file's shape) that may
leave fields out. It goes through the wizard's state (`TemplateWizard`), so
what is left out is the wizard's guess on the samples -- heading row, layout,
data kind, Source format, sheet rule (a "listed" rule without sheets lists the
ones the samples read), name and file pattern, and the roles from how the chips
change, the texts with them -- and each guess is said (`FilledTemplate.filled`).
Roles the draft gives keep the draft's texts as written: the wizard splits every
text by its own delimiters, which would move the chips they name. A text file's
encoding and separators left out stay detected from each file, as in the
wizard. Measured or simulated, the amplitude and a unit the headings do not
state alike stay without a default (import-template §1.308): they are problems
until the draft gives them. The problems are the wizard's own, every step's at
once, as its Save would see them -- all but the name's: whether the library
takes it (`resolve_library_save_problem`) is the caller's, who knows the library.

Pure: plain values in, plain values out, safe on a worker thread. The samples
are read by the caller with `build_draft_text_format(draft)`.
"""

import dataclasses
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from core.import_template import (
    AMPLITUDE_FROM_HEADER, DATA_KIND_SPECTRUM, FORMAT_VERSION, SHEETS_ALL, SHEETS_LISTED, ImportTemplate,
)
from core.source_amplitude import SOURCE_AMPLITUDE_RMS
from core.source_format import SOURCE_FORMAT_LINEAR, SOURCE_FORMAT_PSD
from io_modules.import_template import SampleRead, TextFormat
from view_models.import_template._channel_preview import ChannelPreview, build_read_channel_preview
from view_models.import_template._sample_preview import (
    SamplePreview, build_sample_preview, resolve_listed_sheets,
)
from view_models.import_template._wizard import STEP_SAMPLES, TemplateWizard

# The text format fields: left out, each file's own is detected.
_TEXT_FORMAT_FIELDS = (("encoding", "encoding"), ("delimiter", "delimiter"), ("decimal_separator", "decimal"))


@dataclass(frozen=True)
class FilledField:
    """
    A field the draft left out and Spectra filled: its key in the template
    dict, the value it got and, for a text format field kept blank (detected
    from each file), what the first sample was read with.
    """

    field: str
    value: Any
    note: str = ""


@dataclass(frozen=True)
class FilledTemplate:
    """
    The filled template (None when the draft is no template the format can
    read), the fields filled in by the wizard's guesses, step 4's Channel
    preview of every sample (no rows without a template) and the problems that
    keep it from being saved whatever its name, none when it can be.
    """

    template: Optional[ImportTemplate]
    filled: Tuple[FilledField, ...]
    channel_preview: ChannelPreview
    problems: Tuple[str, ...]


def build_draft_text_format(draft: Mapping[str, Any]) -> TextFormat:
    """How the samples of `draft` are read: its own text format, a field it leaves out detected from each file."""
    return TextFormat(*(str(draft.get(key) or "") for key, _field in _TEXT_FORMAT_FIELDS))


def build_filled_template(draft: Mapping[str, Any], reads: Sequence[SampleRead]) -> FilledTemplate:
    """
    The template `draft` makes on the samples `reads` (read with
    `build_draft_text_format(draft)`): its left-out fields filled by the
    wizard's guesses, the Channel preview and the problems. `draft` is not changed.
    """
    wizard = TemplateWizard(reads)
    if not wizard.samples:
        return FilledTemplate(None, (), _no_channels(), wizard.refusals or ("Add a sample file.",))
    data, filled = _fill_draft(draft, wizard)
    try:
        template = ImportTemplate.from_dict(data)
    except (ValueError, KeyError, TypeError) as error:
        problem = f"The template cannot be read: {error}"
        return FilledTemplate(None, tuple(filled), _no_channels(), wizard.refusals + (problem,))
    has_roles = "roles" in draft
    wizard.apply_template(template, with_roles=has_roles)
    wizard.answer(**{field: empty for field, empty in (("simulated", None), ("amplitude", ""))
                     if field not in draft})
    if wizard.resolve_text_format_to_read() is not None:
        raise ValueError("The samples were not read with the draft's text format (build_draft_text_format).")
    if template.sheet_rule == SHEETS_LISTED and not template.sheets:
        _list_read_sheets(wizard, filled)
    filled += _resolve_detected_text_format(draft, wizard)
    if has_roles:
        # The draft's own texts: the wizard splits every source by its own delimiters, which
        # would move the chips the draft's roles name.
        filled_template = dataclasses.replace(wizard.template, texts=template.texts)
    else:
        wizard.slots.show_chips(build_sample_preview(wizard.samples, wizard.template).chips)
        filled_template = wizard.template
        if wizard.roles is not None:
            guessed = filled_template.to_dict()
            filled += [FilledField(key, guessed[key]) for key in ("texts", "roles")]
    preview = build_sample_preview(wizard.samples, filled_template)
    return FilledTemplate(filled_template, tuple(filled), build_read_channel_preview(filled_template, preview),
                          _resolve_problems(wizard, preview))


def _fill_draft(draft: Mapping[str, Any], wizard: TemplateWizard) -> Tuple[Dict[str, Any], List[FilledField]]:
    """
    The draft with every left-out field the wizard guessed, as the format
    reads it, and the fields filled. Measured or simulated and the amplitude
    get a stand-in only for reading; the wizard asks for them again.
    """
    guessed = wizard.template.to_dict()
    data = dict(draft)
    filled: List[FilledField] = []

    def fill(key: str, value: Any) -> None:
        data[key] = value
        filled.append(FilledField(key, value))

    if "format_version" not in data:
        fill("format_version", FORMAT_VERSION)
    for key in ("name", "file_pattern"):
        if key not in data:
            fill(key, guessed[key])
    if "anchor_text" not in data and "heading_row" not in data:
        fill("anchor_text" if guessed["anchor_text"] else "heading_row",
             guessed["anchor_text"] or guessed["heading_row"])
    data.setdefault("anchor_text", "")
    for key in ("layout", "data_kind"):
        if key not in data:
            fill(key, guessed[key])
    if "source_format" not in data and data["data_kind"] == DATA_KIND_SPECTRUM:
        fill("source_format", wizard.answers.source_format)
    if "sheet_rule" not in data:
        fill("sheet_rule", SHEETS_ALL)
    if "roles" not in data:
        data["texts"], data["roles"] = guessed["texts"], guessed["roles"]   # a stand-in: guessed from the chips
    if "simulated" not in data:
        data["simulated"] = True
    if "amplitude" not in data:
        psd = data.get("source_format", SOURCE_FORMAT_LINEAR) == SOURCE_FORMAT_PSD
        data["amplitude"] = SOURCE_AMPLITUDE_RMS if psd else AMPLITUDE_FROM_HEADER
    return data, filled


def _resolve_detected_text_format(draft: Mapping[str, Any], wizard: TemplateWizard) -> List[FilledField]:
    """Each text format field the draft left out of a text sample: blank, detected from each file, and the first sample's."""
    detected = wizard.detected_text_format
    if detected is None:
        return []
    return [FilledField(key, "", f"detected from each file; the first sample reads as {getattr(detected, field)!r}")
            for key, field in _TEXT_FORMAT_FIELDS if key not in draft]


def _list_read_sheets(wizard: TemplateWizard, filled: List[FilledField]) -> None:
    """A "listed" rule without sheets lists the ones the samples read under "all" (as step 2 does)."""
    wizard.choose_table(sheet_rule=SHEETS_ALL)
    sheets = resolve_listed_sheets(build_sample_preview(wizard.samples, wizard.template))
    wizard.choose_table(sheet_rule=SHEETS_LISTED, sheets=sheets)
    filled.append(FilledField("sheets", list(sheets)))


def _resolve_problems(wizard: TemplateWizard, preview: SamplePreview) -> Tuple[str, ...]:
    """
    Every problem the wizard's Save would meet, each once: the samples that
    cannot be read, the answers without a default, both units, then the first
    problem of the steps in order, whatever the name.
    """
    problems = (*wizard.refusals, wizard.resolve_step_problem(STEP_SAMPLES, preview),
                *wizard.resolve_unit_problems(preview), wizard.resolve_fit_problem(preview))
    return tuple(dict.fromkeys(problem for problem in problems if problem))


def _no_channels() -> ChannelPreview:
    return ChannelPreview((), ())
