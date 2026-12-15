"""
What describe(what=import_template) and save_import_template tell the Agent
(mcp-tools §1.362): a stored template as a pattern, the names it can start
from, and the check of a template on samples -- the filled template, what
Spectra filled, the Channel preview, the problems and the duplicate curves --
the same for a dry run, a save and a refused save.

The check holds the Import template wizard's own values (`FilledTemplate`,
`DuplicateGroup`); they are named for the type checker only, so the tool list
still loads this package with the standard library alone (mcp-server, #1163).
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ._project_summary import MAX_LISTED_ITEMS, build_listed
from ._describe_tool import DESCRIBE, DESCRIBE_IMPORT_TEMPLATE
from ._save_import_template_tool import SAVE_IMPORT_TEMPLATE
from ._update_data_pool_tool import UPDATE_DATA_POOL
from ._tool_result import INVALID_ARGUMENT, build_tool_error, build_tool_result

if TYPE_CHECKING:
    from view_models.import_template import DuplicateGroup, FilledTemplate

# Where a stored template comes from.
TEMPLATE_BUILT_IN = "built_in"
TEMPLATE_LIBRARY = "library"
TEMPLATE_PROJECT = "project"
TEMPLATE_ORIGINS = (TEMPLATE_BUILT_IN, TEMPLATE_LIBRARY, TEMPLATE_PROJECT)

# Filled fields whose value is long and in `template` anyway.
_FILLED_IN_TEMPLATE = ("texts", "roles")


@dataclass(frozen=True)
class TemplateCheck:
    """
    A template checked on samples, as orchestration found it: `filled` the
    wizard's filled template, what it filled, its Channel preview and the
    problems of reading the samples; the `duplicates` of the first sample;
    `name_problem` why the library refuses the name, blank for a stored
    template read again, with `suggested_name` a free one when it is taken.
    """

    name: str
    filled: "FilledTemplate"
    duplicates: Tuple["DuplicateGroup", ...] = ()
    name_problem: str = ""
    suggested_name: str = ""

    @property
    def template(self) -> Optional[Dict[str, Any]]:
        """The filled template's dict, None when the draft is no template."""
        return self.filled.template.to_dict() if self.filled.template is not None else None

    @property
    def problems(self) -> Tuple[str, ...]:
        """What keeps it from being saved, none when it can be: the name's first, so a list cut short keeps it."""
        return ((self.name_problem,) if self.name_problem else ()) + self.filled.problems


def _check_fields(check: TemplateCheck, *, with_template: bool = True) -> Dict[str, Any]:
    """The fields a dry run, a save and a refused save share."""
    fields: Dict[str, Any] = {}
    if with_template and check.template is not None:
        fields["template"] = check.template
    if check.filled.filled:
        fields["filled"] = [_filled_entry(field.field, field.value, field.note) for field in check.filled.filled]
    fields["channel_preview"] = _channel_preview(check)
    fields["problems"] = _problems(check.problems)
    if check.duplicates:
        fields["duplicates"] = build_listed([
            {"channel": group.name, "order": group.order,
             "copies": [{"sheet": copy.sheet, "column": copy.column} for copy in group.copies]}
            for group in check.duplicates])
    if check.suggested_name:
        fields["suggested_name"] = check.suggested_name
    return fields


def _problems(problems: Sequence[str]) -> List[str]:
    """At most MAX_LISTED_ITEMS problems, then how many more: one per sample file would outgrow the answer."""
    shown = list(problems[:MAX_LISTED_ITEMS])
    if len(problems) > MAX_LISTED_ITEMS:
        shown.append(f"... and {len(problems) - MAX_LISTED_ITEMS} more problem(s).")
    return shown


def _filled_entry(field: str, value: Any, note: str) -> Dict[str, Any]:
    entry: Dict[str, Any] = {"field": field}
    if field in _FILLED_IN_TEMPLATE:
        entry["note"] = "guessed from how the texts change across the samples; see `template`"
        return entry
    entry["value"] = value
    if note:
        entry["note"] = note
    return entry


def _channel_preview(check: TemplateCheck) -> Dict[str, Any]:
    """The Channel preview: its columns and at most MAX_LISTED_ITEMS rows, those with a problem first."""
    preview = check.filled.channel_preview
    rows = sorted(preview.rows, key=lambda row: not row[1])
    return {"count": len(preview.rows), "with_problem": sum(1 for _cells, bad in preview.rows if bad),
            "columns": list(preview.labels), "rows": [list(cells) for cells, _bad in rows[:MAX_LISTED_ITEMS]]}


def _fit_sentence(check: TemplateCheck) -> str:
    if check.problems:
        return f"has {len(check.problems)} problem(s) on the samples"
    return f"fits the samples: {len(check.filled.channel_preview.rows)} channel(s)"


def build_template_check(check: TemplateCheck) -> Dict[str, Any]:
    """describe(what=import_template, template, samples): the dry run, nothing saved."""
    if check.problems:
        next_step = ("Fix the template where `problems` say; ask the user for what the files do not "
                     "state (measured or simulated, amplitude, units). Then dry-run again.")
    else:
        next_step = (f"Show the user the Channel preview and what Spectra filled; when they agree, call "
                     f"{SAVE_IMPORT_TEMPLATE} with the same samples and template.")
    return build_tool_result(f"The Import template '{check.name}' {_fit_sentence(check)}; nothing was saved.",
                             saved=False, **_check_fields(check), next_step=next_step)


def build_template_reading(check: TemplateCheck) -> Dict[str, Any]:
    """describe(what=import_template, name, samples): how a stored template reads these files."""
    if check.problems:
        next_step = ("The files do not all fit this template: try another, or write a new one from it "
                     f'and dry-run it with {DESCRIBE}(what="{DESCRIBE_IMPORT_TEMPLATE}", template, samples).')
    else:
        next_step = f'Add the files with {UPDATE_DATA_POOL}(add, import_templates=["{check.name}"]).'
    return build_tool_result(f"The Import template '{check.name}' {_fit_sentence(check)}.",
                             **_check_fields(check, with_template=False), next_step=next_step)


def build_saved_template(check: TemplateCheck, file: str) -> Dict[str, Any]:
    """save_import_template's answer: the new template is in the user's library."""
    return build_tool_result(
        f"Saved the Import template '{check.name}' into the user's library.", saved=True, name=check.name,
        **_check_fields(check), files=[{"path": file, "kind": "import_template"}],
        next_step=(f"Tell the user what Spectra filled and what you chose. To read files with it, call "
                   f'{UPDATE_DATA_POOL}(add, import_templates=["{check.name}"]).'))


def build_template_refusal(check: TemplateCheck) -> Dict[str, Any]:
    """save_import_template refused: a sample or channel does not fit, or the name is taken; nothing saved."""
    if check.suggested_name and len(check.problems) == 1:
        next_step = f"Call again with another name, such as '{check.suggested_name}'; never replace a template."
    else:
        next_step = (f'Fix the template where `problems` say -- dry-run it with {DESCRIBE}(what='
                     f'"{DESCRIBE_IMPORT_TEMPLATE}", template, samples) -- and ask the user for what the '
                     f"files do not state.")
    return build_tool_error(
        INVALID_ARGUMENT, f"Nothing was saved: the Import template '{check.name}' {_fit_sentence(check)}.",
        **_check_fields(check), next_step=next_step)


def build_stored_template(name: str, origin: str, template: Mapping[str, Any]) -> Dict[str, Any]:
    """describe(what=import_template, name): a stored template's JSON, a pattern for a new one."""
    return build_tool_result(
        f"The Import template '{name}' ({origin.replace('_', '-')}).", name=name, origin=origin,
        template=dict(template),
        next_step=(f"To read other files, change what differs, give it a new name and dry-run it with "
                   f'{DESCRIBE}(what="{DESCRIBE_IMPORT_TEMPLATE}", template, samples).'))


def build_template_names(names: Mapping[str, Sequence[str]]) -> Dict[str, Any]:
    """describe(what=import_template) with no name: the stored templates' names by origin."""
    listed: Dict[str, Any] = {origin: build_listed(list(names.get(origin, ()))) for origin in TEMPLATE_ORIGINS
              if names.get(origin)}
    count = sum(len(names.get(origin, ())) for origin in TEMPLATE_ORIGINS)
    return build_tool_result(
        f"{count} Import template(s) can be read or used as a pattern.", **listed,
        next_step=(f'Call {DESCRIBE}(what="{DESCRIBE_IMPORT_TEMPLATE}", name) for one\'s JSON, or with '
                   f"name and samples to see how it reads files."))


def build_unknown_templates_error(code: str, unknown: Sequence[str], known: Sequence[str], *,
                                  project: Optional[str] = None) -> Dict[str, Any]:
    """
    Import templates nobody has -- built in, in the user's library or in the
    project -- named by describe(what=import_template, name) or by
    update_data_pool(import_templates), with the names that are.
    """
    names = ", ".join(f"'{name}'" for name in unknown)
    return build_tool_error(
        code, f"There is no Import template {names} built in, in the user's library or in the project.",
        project=project, valid=list(known),
        next_step="Use one of the valid names, or ask the user which Import template reads these files.")
