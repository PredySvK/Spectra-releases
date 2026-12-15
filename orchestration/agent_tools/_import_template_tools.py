"""
describe(what=import_template) and save_import_template (mcp-tools §1.362):
the Agent writes a new Import template as JSON of format 2 and Spectra checks
it on sample files the way the Import wizard does -- through the one entry
without Qt, `build_filled_template` -- then saves it into the user's library
as the wizard's Save does. Never over a template that exists: a taken name is
refused with a free one.

Reading the samples grows with them, so the check is a job on the host's job
runner (the wizard reads them on a worker too); the name check and writing the
one small template file afterwards run on the owning thread (§1.137). The
library is the user's, not a project's: neither tool needs a project
(mcp-project §1.356 b.1), and `project` only adds its copies to the templates
describe knows.
"""

import dataclasses
import os
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.import_template import ImportTemplate
from core.jobs import job_step
from io_modules.import_template import (
    is_library_name_taken,
    read_builtin_templates,
    read_offered_templates,
    read_samples,
    resolve_free_library_name,
    write_library_template,
)
from view_models.agent_tools import (
    FAILED,
    NOT_FOUND,
    SAVE_IMPORT_TEMPLATE,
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
    build_tool_error,
    build_unknown_templates_error,
)
from view_models.import_template import (
    build_draft_text_format,
    build_duplicate_groups,
    build_filled_template,
    resolve_library_save_problem,
)

from ._agent_host import AgentHost
from ._agent_jobs import AgentJob, run_as_job, run_job_steps
from ._tool_call import ToolCall, ToolError, build_invalid_argument
from ._tool_path import resolve_open_project_folder, resolve_project, resolve_tool_path

# A template known by name: where it comes from, and the template.
KnownTemplate = Tuple[str, ImportTemplate]
# finish(job, check): the check's end on the owning thread.
CheckFinish = Callable[[ToolCall, TemplateCheck], None]


def resolve_known_templates(host: AgentHost, *, with_project: bool) -> Dict[str, KnownTemplate]:
    """
    The Import templates the Agent can name, by name: those "Add with
    template" offers (`read_offered_templates`: built-in, then the library's) and, `with_project`, the open
    project's copies, which win -- the project reads with them. A handful of
    small files, read once per call (§1.137).
    """
    builtin_names = {template.name for template in read_builtin_templates()}
    known: Dict[str, KnownTemplate] = {
        template.name: (TEMPLATE_BUILT_IN if template.name in builtin_names else TEMPLATE_LIBRARY, template)
        for template in read_offered_templates()}
    if with_project:
        known.update({name: (TEMPLATE_PROJECT, template)
                      for name, template in host.session.resolve_import_templates().items()})
    return known


def run_describe_import_template(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """describe(what=import_template, name?, template?, samples?, project?)."""
    written = arguments.get("project")
    if written is not None:
        resolve_project(host, written)
    name, draft, paths = arguments.get("name"), arguments.get("template"), arguments.get("samples")
    samples = _resolve_samples(host, paths, written) if paths is not None else []
    if draft:
        _start_check(call, host, written, dict(draft), samples,
                     lambda job, check: job.succeed(build_template_check(check)))
        return
    known = resolve_known_templates(host, with_project=written is not None)
    if name is None:
        names: Dict[str, List[str]] = {}
        for known_name, (origin, _template) in sorted(known.items(), key=lambda item: item[0].lower()):
            names.setdefault(origin, []).append(known_name)
        call.succeed(build_template_names(names))
        return
    if name not in known:
        raise ToolError(build_unknown_templates_error(NOT_FOUND, [name], sorted(known, key=str.lower)))
    origin, template = known[name]
    if paths is None:
        call.succeed(build_stored_template(name, origin, template.to_dict()))
        return
    _start_check(call, host, written, template.to_dict(), samples,
                 lambda job, check: job.succeed(build_template_reading(check)),
                 stored=True)


def run_save_import_template(call: ToolCall, host: AgentHost, arguments: Dict[str, Any]) -> None:
    """save_import_template(samples, template): a new template into the user's library, never over one."""
    samples = _resolve_samples(host, arguments["samples"], None)
    if not samples:
        raise build_invalid_argument(
            None, "`samples` names no file; the template is checked on them before it is saved.",
            "Call again with the absolute paths of the sample files in `samples`.")

    def save(job: ToolCall, check: TemplateCheck) -> None:
        template = check.filled.template
        if check.problems or template is None:
            raise ToolError(build_template_refusal(check))
        try:
            path = os.fspath(write_library_template(template))
        except OSError as error:
            job.log(f"write {SAVE_IMPORT_TEMPLATE}: '{template.name}' into the library -> NOT saved "
                    f"({type(error).__name__}: {error})")
            raise ToolError(build_tool_error(
                FAILED, f"The Import template '{template.name}' could not be saved: {error}.",
                next_step="Tell the user; nothing was saved.")) from error
        job.log(f"write {SAVE_IMPORT_TEMPLATE}: '{template.name}' into the library {path} -> saved")
        job.succeed(build_saved_template(check, path))

    _start_check(call, host, None, dict(arguments["template"]), samples, save)


def _resolve_samples(host: AgentHost, paths: Sequence[str], written: Optional[str]) -> List[str]:
    """The sample files, each through the one path check (mcp-project §1.357), each once."""
    folder = resolve_open_project_folder(host)
    return list(dict.fromkeys(resolve_tool_path(path, argument="samples", folder=folder, project=written)
                              for path in paths))


def _start_check(call: ToolCall, host: AgentHost, written: Optional[str], draft: Dict[str, Any],
                 samples: Sequence[str], finish: CheckFinish, *, stored: bool = False) -> None:
    """
    Checks `draft` on `samples` as a job -- the samples read and the template
    filled on the job's runner -- then, on the owning thread, the library's
    name rule and `finish`. `stored`: the draft is a stored template read
    again, whose own name is no problem: the rule is skipped.
    """
    def work(job: AgentJob) -> None:
        def checked(results, errors) -> None:
            if errors:
                raise build_invalid_argument(
                    written, f"The template cannot be checked on the samples: {errors[0]}",
                    f"Fix the template against its shape in {SAVE_IMPORT_TEMPLATE}'s description "
                    f"and try again.")
            check = results[0] if stored else _with_name_rule(results[0])
            finish(job, check)

        run_job_steps(job, "check the Import template",
                      [job_step("Read the samples", _read_template_check, draft, list(samples))], checked)

    run_as_job(call, written, work)


def _read_template_check(draft: Dict[str, Any], samples: Sequence[str]) -> TemplateCheck:
    """
    `draft` checked on the sample files, read with its text format: the
    wizard's filled template, Channel preview and problems, and the duplicate
    curves of the first sample it reads. Reads the files: run it on a worker.
    """
    reads = read_samples(samples, build_draft_text_format(draft))
    filled = build_filled_template(draft, reads)
    template = filled.template
    workbook = next((read.workbook for read in reads if read.workbook is not None), None)
    duplicates = build_duplicate_groups(workbook, template) if template is not None and workbook is not None else ()
    name = template.name if template is not None else str(draft.get("name") or "")
    return TemplateCheck(name=name, filled=filled, duplicates=duplicates)


def _with_name_rule(check: TemplateCheck) -> TemplateCheck:
    """
    The library's name rule on the check, as save meets it: a built-in's name
    or one the library keeps -- nothing is ever replaced -- is a problem with
    a free name like it. A blank name is already a problem of the filled
    template.
    """
    template = check.filled.template
    if template is None or not template.name.strip():
        return check
    builtin_names = [builtin.name for builtin in read_builtin_templates()]
    problem = resolve_library_save_problem(template.name, builtin_names,
                                           taken=is_library_name_taken(template.name))
    if not problem:
        return check
    return dataclasses.replace(check, name_problem=problem,
                               suggested_name=resolve_free_library_name(template.name, builtin_names))
